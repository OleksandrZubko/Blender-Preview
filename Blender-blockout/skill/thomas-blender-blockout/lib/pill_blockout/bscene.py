"""Blender side: build a blocked scene from a solved timeline and render from it.

Run headless:  Blender -b --factory-startup --python bscene.py -- job.json
A job is {"solved": path, "blend": path, "open": optional existing blend, "tasks": [...]}.
Tasks: {"type": "stills", "frames": [...], "dir", "width"}
       {"type": "video", "dir", "width", "cinematic": bool, "range": [f0, f1]}
       {"type": "lens", "dir", "width", "frame", "cams": [{"lens", "pos", "quat", "sensor_width"}]}
       {"type": "plate", "path", "width", "frame", "keep": [cast ids], "checker": bool}
       {"type": "video_frames", "mp4", "dir", "frames": [...], "size": [w, h]}   (no scene needed)
Written for Blender 5.2 (layered actions, no Action.fcurves).
"""
import bpy
import json
import math
import os
import sys
import time
from bpy_extras import anim_utils
from mathutils import Quaternion

SKY = (0.74, 0.76, 0.79)
HEAD_SPLIT = 0.84          # a pill with a turning head: body up to this fraction of its height, head above


def g_ang(a, b):
    """Shortest signed difference b - a in degrees."""
    return (b - a + 180.0) % 360.0 - 180.0
LINEAR, CONSTANT = 1, 0


# ------------------------------------------------------------------ small helpers
def material(name, rgb):
    m = bpy.data.materials.get(name)
    if m:
        return m
    m = bpy.data.materials.new(name)
    m.diffuse_color = (rgb[0], rgb[1], rgb[2], 1.0)
    m.roughness = 0.9
    if m.node_tree:                                   # for the cinematic export only
        bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf:
            bsdf.inputs["Base Color"].default_value = (rgb[0], rgb[1], rgb[2], 1.0)
            bsdf.inputs["Roughness"].default_value = 0.9
    return m


def grey(v):
    return material(f"grey_{int(round(v * 100)):02d}", (v, v, v))


def collection(name, parent=None):
    c = bpy.data.collections.new(name)
    (parent or bpy.context.scene.collection).children.link(c)
    return c


def unit_cube():
    me = bpy.data.meshes.get("bo_cube")
    if me:
        return me
    me = bpy.data.meshes.new("bo_cube")
    v = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]
    f = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    me.from_pydata(v, [], f)
    return me


def unit_cylinder(seg=24):
    me = bpy.data.meshes.get("bo_cyl")
    if me:
        return me
    me = bpy.data.meshes.new("bo_cyl")
    v, f = [], []
    for z in (-0.5, 0.5):
        v += [(0.5 * math.cos(6.28318 * i / seg), 0.5 * math.sin(6.28318 * i / seg), z) for i in range(seg)]
    f += [(i, (i + 1) % seg, seg + (i + 1) % seg, seg + i) for i in range(seg)]
    f += [tuple(reversed(range(seg))), tuple(range(seg, 2 * seg))]
    me.from_pydata(v, [], f)
    for p in me.polygons[:seg]:
        p.use_smooth = True
    return me


def uv_sphere(name, radius=0.5, seg=16, rings=8, scale=(1, 1, 1), offset=(0, 0, 0)):
    v = [(0, 0, -radius)]
    for j in range(1, rings):
        ph = -math.pi / 2 + math.pi * j / rings
        v += [(radius * math.cos(ph) * math.cos(6.28318 * i / seg), radius * math.cos(ph) * math.sin(6.28318 * i / seg),
               radius * math.sin(ph)) for i in range(seg)]
    v.append((0, 0, radius))
    f = [(0, 1 + (i + 1) % seg, 1 + i) for i in range(seg)]
    for j in range(rings - 2):
        a, b = 1 + j * seg, 1 + (j + 1) * seg
        f += [(a + i, a + (i + 1) % seg, b + (i + 1) % seg, b + i) for i in range(seg)]
    top, a = len(v) - 1, 1 + (rings - 2) * seg
    f += [(a + i, a + (i + 1) % seg, top) for i in range(seg)]
    v = [(x * scale[0] + offset[0], y * scale[1] + offset[1], z * scale[2] + offset[2]) for x, y, z in v]
    return v, f


def pill_mesh(name, H, r, pairs=3, per_stripe=6, slope_deg=38.0, dot=False, dot_z=None, eyes="dot", phase_z=0.0, shift_z=0.0):
    """Upright capsule, base at z = 0, front = +Y. The grid is twisted so each column of
    quads is one clean diagonal stripe. No eye dot by default (pills only); dot=True adds one."""
    N = pairs * 2 * per_stripe
    twist = math.tan(math.radians(slope_deg)) / r          # radians of turn per metre of height
    rings = []
    cap = 7
    for k in range(1, cap + 1):                            # bottom cap
        ph = -math.pi / 2 + (math.pi / 2) * k / cap
        rings.append((r + r * math.sin(ph), r * math.cos(ph)))
    body = max(2, int(math.ceil((H - 2 * r) / 0.06)))
    for k in range(1, body + 1):
        rings.append((r + (H - 2 * r) * k / body, r))
    for k in range(1, cap):                                # top cap
        ph = (math.pi / 2) * k / cap
        rings.append((H - r + r * math.sin(ph), r * math.cos(ph)))
    v = [(0.0, 0.0, 0.0)]
    for z, rad in rings:
        v += [(rad * math.cos(6.28318 * i / N + twist * (z + phase_z)), rad * math.sin(6.28318 * i / N + twist * (z + phase_z)), z) for i in range(N)]   # phase_z: where this piece starts on a longer pill, so stripes run on across pieces
    v.append((0.0, 0.0, H))
    f, mats = [], []
    stripe = lambda i: (i // per_stripe) % 2
    for i in range(N):
        f.append((0, 1 + (i + 1) % N, 1 + i)); mats.append(stripe(i))
    for j in range(len(rings) - 1):
        a, b = 1 + j * N, 1 + (j + 1) * N
        for i in range(N):
            f.append((a + i, a + (i + 1) % N, b + (i + 1) % N, b + i)); mats.append(stripe(i))
    top, a = len(v) - 1, 1 + (len(rings) - 1) * N
    for i in range(N):
        f.append((a + i, a + (i + 1) % N, top)); mats.append(stripe(i))
    # eye-line dot on the front
    if dot:
        ez = 0.93 * H if dot_z is None else dot_z
        er = r if ez <= H - r else math.sqrt(max(r * r - (ez - (H - r)) ** 2, 1e-4))
        if eyes == "two":                                  # two small eyes side by side instead of one look dot
            ex, rad = 0.40 * er, 0.21 * er
            blobs = [uv_sphere("eye", rad, 12, 8, scale=(1.0, 0.6, 1.0), offset=(sx * ex, math.sqrt(er * er - ex * ex), ez)) for sx in (-1, 1)]
        else:
            blobs = [uv_sphere("dot", 0.062, 14, 8, scale=(1.0, 0.55, 1.0), offset=(0.0, er, ez))]
        for dv, df in blobs:
            base = len(v)
            v += dv
            f += [tuple(base + i for i in face) for face in df]
            mats += [2] * len(df)
    if shift_z:
        v = [(p[0], p[1], p[2] + shift_z) for p in v]
    me = bpy.data.meshes.new(name)
    me.from_pydata(v, [], f)
    me.polygons.foreach_set("material_index", mats)
    me.polygons.foreach_set("use_smooth", [True] * len(f))
    me.update()
    return me


def leg_angles(lg, n, fps):
    """Per-frame hip and knee angles in degrees from legs.keys = [{t, hip, knee}], linear between keys."""
    keys = sorted(lg.get("keys") or [{"t": 0.0, "hip": 0.0, "knee": 0.0}], key=lambda k: float(k["t"]))
    hip, knee, j = [], [], 0
    for i in range(n):
        t = i / fps
        while j + 1 < len(keys) and float(keys[j + 1]["t"]) <= t:
            j += 1
        a = keys[j]
        b = keys[min(j + 1, len(keys) - 1)]
        ta, tb_ = float(a["t"]), float(b["t"])
        w = 0.0 if tb_ <= ta or t <= ta else min(1.0, (t - ta) / (tb_ - ta))
        hip.append(float(a.get("hip", 0.0)) + (float(b.get("hip", 0.0)) - float(a.get("hip", 0.0))) * w)
        knee.append(float(a.get("knee", 0.0)) + (float(b.get("knee", 0.0)) - float(a.get("knee", 0.0))) * w)
    return hip, knee


def write_curves(idb, id_type, curves, name):
    """curves = {(data_path, index): [(frame, value), ...]}. Linear keys, one per frame."""
    act = bpy.data.actions.new(name)
    ad = idb.animation_data_create()
    ad.action = act
    slot = act.slots.new(id_type=id_type, name=idb.name)
    ad.action_slot = slot
    bag = anim_utils.action_ensure_channelbag_for_slot(act, slot)
    for (path, idx), (pts, interp) in curves.items():
        fc = bag.fcurves.new(path, index=idx)
        fc.keyframe_points.add(len(pts))
        fc.keyframe_points.foreach_set("co", [x for p in pts for x in p])
        fc.keyframe_points.foreach_set("interpolation", [interp] * len(pts))
        fc.update()
    return act


def varies(vals, eps=1e-6):
    return any(abs(v - vals[0]) > eps for v in vals)


def ico_unit():
    """A unit icosahedron as numpy arrays: the smallest mesh that reads as round."""
    import numpy as np
    t = (1 + 5 ** 0.5) / 2
    v = np.array([(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t), (0, -1, -t), (0, 1, -t),
                  (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)], float)
    v /= np.linalg.norm(v[0])
    f = np.array([(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6),
                  (7, 1, 8), (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5), (2, 4, 11), (6, 2, 10),
                  (8, 6, 7), (9, 8, 1)], int)
    return v, f


def rock_mesh(name, seed, k=5):
    """A unit box worn into a rock: rounded corners, shifted strata, jittered facets. For set pieces tagged "rock"."""
    import numpy as np
    rng = np.random.default_rng(seed)
    idx, verts, faces = {}, [], []
    def vid(i, j, l):
        if (i, j, l) not in idx:
            idx[(i, j, l)] = len(verts); verts.append((i, j, l))
        return idx[(i, j, l)]
    for a in range(k):
        for b in range(k):
            for fixed, top in ((0, False), (k, True)):
                q = [vid(fixed, a, b), vid(fixed, a + 1, b), vid(fixed, a + 1, b + 1), vid(fixed, a, b + 1)]
                faces.append(q if top else q[::-1])
                q = [vid(a, fixed, b), vid(a + 1, fixed, b), vid(a + 1, fixed, b + 1), vid(a, fixed, b + 1)]
                faces.append(q[::-1] if top else q)
                q = [vid(a, b, fixed), vid(a + 1, b, fixed), vid(a + 1, b + 1, fixed), vid(a, b + 1, fixed)]
                faces.append(q if top else q[::-1])
    L = np.array(verts, float)
    v = L / k - 0.5
    lay = rng.normal(0, 0.035, (k + 1, 2))             # each layer of rock sits a little off the one below
    step = rng.uniform(0.82, 1.0, k + 1)               # and is a little narrower or wider
    li = L[:, 2].astype(int)
    r = np.linalg.norm(v, axis=1, keepdims=True)
    v = v * 0.8 + (v / r * 0.62) * 0.2                 # knock the corners off
    v[:, :2] = v[:, :2] * step[li][:, None] + lay[li]
    v += rng.normal(0, 0.022, v.shape)
    v[li == 0, 2] = -0.5                               # the foot stays flat on the ground
    me = bpy.data.meshes.new(name)
    me.from_pydata(v.tolist(), [], faces)
    me.materials.append(None)
    return me


def puff_shape(seed, sz):
    """A soft tuft in place of a box prop (shape = "puff"): a few round blobs and fine hairs, inside the same size."""
    import numpy as np
    rng = np.random.default_rng(seed)
    iv, if_ = ico_unit()
    nb = 5
    half = np.array([sz[0], sz[1], sz[2]], float) / 2
    cen = rng.uniform(-0.45, 0.45, (nb, 3)) * half
    cen[0] = 0
    rad = rng.uniform(0.42, 0.62, nb) * float(min(half[0], half[1], max(half[2], 0.6 * min(half[0], half[1]))))
    vv = (cen[:, None, :] + iv[None, :, :] * rad[:, None, None]).reshape(-1, 3)
    ff = ((np.arange(nb) * 12)[:, None] + if_.ravel()[None, :]).reshape(-1, 3)
    nsm = len(ff)
    nh = 9                                             # fine hairs, so it reads as a seed tuft and not a pebble
    d = rng.normal(0, 1, (nh, 3)); d /= np.linalg.norm(d, axis=1, keepdims=True)
    tip = d * half * 1.25
    side = np.cross(d, rng.normal(0, 1, (nh, 3))); side /= np.linalg.norm(side, axis=1, keepdims=True)
    w_ = 0.07 * float(min(half[0], half[1]))
    hv = np.stack([side * w_, -side * w_, tip], 1).reshape(-1, 3)
    hf = len(vv) + np.arange(nh * 3).reshape(nh, 3)
    v = np.concatenate([vv, hv]); v[:, 2] += half[2]   # the origin is the foot, like the box
    f = np.concatenate([ff, hf])
    return v.tolist(), f.tolist(), nsm


def grass_object(coll, idx, G):
    """Tall grass as one mesh of thin leaning blades in clumps. A texture, not a solid: cameras and checks ignore it.
    G: area [x0, y0, x1, y1], density (blades per m2), height [lo, hi], width [lo, hi], z, seed, clump, spread,
    tips (share of blades with a pale seed head), route + within / beyond (metres from a polyline), clear [[x, y, r]]."""
    import numpy as np
    rng = np.random.default_rng(int(G.get("seed", 1)) + idx)
    x0, y0, x1, y1 = [float(v) for v in G["area"]]
    n = min(int((x1 - x0) * (y1 - y0) * float(G.get("density", 4.0))), int(G.get("max", 600000)))
    per = max(1, int(G.get("clump", 5)))
    nc = max(1, n // per)
    cx, cy = rng.uniform(x0, x1, nc), rng.uniform(y0, y1, nc)
    keep = np.ones(nc, bool)
    route = G.get("route")
    if route:
        d = np.full(nc, 1e9)
        for (ax, ay), (bx, by) in zip(route, route[1:]):
            vx, vy = bx - ax, by - ay
            k = np.clip(((cx - ax) * vx + (cy - ay) * vy) / (vx * vx + vy * vy), 0.0, 1.0)
            d = np.minimum(d, np.hypot(cx - ax - k * vx, cy - ay - k * vy))
        if "within" in G: keep &= d <= float(G["within"])
        if "beyond" in G: keep &= d > float(G["beyond"])
    cx, cy = cx[keep], cy[keep]
    spread = float(G.get("spread", 0.12))
    ox, oy = rng.normal(0, spread, (per, len(cx))), rng.normal(0, spread, (per, len(cx)))
    px, py = (cx + ox).ravel(), (cy + oy).ravel()
    lx, ly = ox.ravel(), oy.ravel()                    # blades lean away from the middle of their clump
    keep = np.ones(len(px), bool)
    for qx, qy, qr in G.get("clear", []):
        keep &= np.hypot(px - qx, py - qy) > qr
    px, py, lx, ly = px[keep], py[keep], lx[keep], ly[keep]
    n = len(px)
    if n == 0:
        return None
    h = rng.uniform(*G.get("height", [0.4, 0.7]), n)
    wd = rng.uniform(*G.get("width", [0.02, 0.045]), n)
    yaw = rng.uniform(0, 6.2832, n)
    ln = np.hypot(lx, ly) + 1e-6
    lean = rng.uniform(0.08, 0.45, n) * h
    ux, uy = lx / ln, ly / ln
    tx = px + ux * lean + rng.normal(0, 0.03, n)
    ty = py + uy * lean + rng.normal(0, 0.03, n)
    z = float(G.get("z", 0.0))
    zc = np.full(n, z)
    bx, by = np.cos(yaw) * wd / 2, np.sin(yaw) * wd / 2
    if int(G.get("segments", 2)) >= 2:                 # a bent blade: wide at the foot, a knee, a point
        mx, my, mz = px + ux * lean * 0.3, py + uy * lean * 0.3, z + h * 0.58
        co = np.empty((n, 5, 3))
        co[:, 0] = np.stack([px - bx, py - by, zc], 1)
        co[:, 1] = np.stack([px + bx, py + by, zc], 1)
        co[:, 2] = np.stack([mx - 0.6 * bx, my - 0.6 * by, mz], 1)
        co[:, 3] = np.stack([mx + 0.6 * bx, my + 0.6 * by, mz], 1)
        co[:, 4] = np.stack([tx, ty, z + h], 1)
        verts = co.reshape(-1, 3)
        o = (np.arange(n) * 5)[:, None]
        faces = (o + np.array([[0, 1, 3], [0, 3, 2], [2, 3, 4]]).ravel()[None, :]).reshape(-1, 3)
        mats = np.repeat(rng.integers(0, 3, n), 3)
    else:
        co = np.empty((n, 3, 3))
        co[:, 0] = np.stack([px - bx, py - by, zc], 1)
        co[:, 1] = np.stack([px + bx, py + by, zc], 1)
        co[:, 2] = np.stack([tx, ty, z + h], 1)
        verts = co.reshape(-1, 3)
        faces = np.arange(n * 3).reshape(n, 3)
        mats = rng.integers(0, 3, n)
    share = float(G.get("tips", 0.0))
    smooth_from = None
    cluster = G.get("tip_style", "diamond") == "cluster"
    if share > 0:                                      # pale heads on the tips
        prob = np.full(n, share)
        patchy = float(G.get("patchy", 0.0))
        if patchy > 0:                                 # drifts: more heads in some places, fewer in others
            f_ = 0.5 + 0.25 * np.sin(tx * 0.35 + 1.3) * np.cos(ty * 0.27 + 0.4) + 0.25 * np.sin(tx * 0.11 + ty * 0.17 + 2.1)
            prob = np.clip(share * (1.0 - patchy + 2.0 * patchy * f_), 0.0, 1.0)
        pick = np.nonzero(rng.random(n) < prob)[0]
        m = len(pick)
        s_ = rng.uniform(*G.get("tip_size", [0.02, 0.035]), m)
        cx_, cy_, cz_ = tx[pick], ty[pick], z + h[pick]
    if share > 0 and cluster and m:                    # a flower head: a loose dome of small round florets
        nb = max(1, int(G.get("tip_blobs", 5)))
        iv, if_ = ico_unit()
        ang = rng.uniform(0, 6.2832, (m, nb))
        rad = np.sqrt(rng.random((m, nb))) * s_[:, None] * 1.3
        rad[:, 0] = 0.0
        bz_ = cz_[:, None] + rng.uniform(-0.3, 0.3, (m, nb)) * s_[:, None] - rad ** 2 / (s_[:, None] * 4.0)
        cen = np.stack([cx_[:, None] + np.cos(ang) * rad, cy_[:, None] + np.sin(ang) * rad, bz_], -1).reshape(-1, 1, 3)
        br_ = (rng.uniform(0.38, 0.62, (m, nb)) * s_[:, None]).reshape(-1, 1, 1)
        vv = cen + iv[None, :, :] * br_
        o = len(verts) + (np.arange(m * nb) * 12)[:, None]
        tf = (o + if_.ravel()[None, :]).reshape(-1, 3)
        smooth_from = len(faces)
        verts = np.concatenate([verts, vv.reshape(-1, 3)])
        faces = np.concatenate([faces, tf])
        mats = np.concatenate([mats, np.full(len(tf), 3)])
    elif share > 0:                                    # the old head: two crossed little diamonds
        tips = np.empty((m, 8, 3))
        for j, (ax_, ay_) in enumerate(((1.0, 0.0), (0.0, 1.0))):
            tips[:, 4 * j + 0] = np.stack([cx_ - ax_ * s_, cy_ - ay_ * s_, cz_], 1)
            tips[:, 4 * j + 1] = np.stack([cx_, cy_, cz_ - 1.5 * s_], 1)
            tips[:, 4 * j + 2] = np.stack([cx_ + ax_ * s_, cy_ + ay_ * s_, cz_], 1)
            tips[:, 4 * j + 3] = np.stack([cx_, cy_, cz_ + 1.8 * s_], 1)
        base = len(verts)
        o = base + (np.arange(m) * 8)[:, None]
        tf = (o + np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]]).ravel()[None, :]).reshape(-1, 3)
        verts = np.concatenate([verts, tips.reshape(-1, 3)])
        faces = np.concatenate([faces, tf])
        mats = np.concatenate([mats, np.full(m * 4, 3)])
    me = bpy.data.meshes.new(f"grass_{idx}")
    nf = len(faces)
    try:                                               # fast fill; falls back to from_pydata if this Blender refuses it
        me.vertices.add(len(verts)); me.vertices.foreach_set("co", verts.astype("float32").ravel())
        me.loops.add(nf * 3); me.loops.foreach_set("vertex_index", faces.astype("int32").ravel())
        me.polygons.add(nf); me.polygons.foreach_set("loop_start", np.arange(0, nf * 3, 3, dtype="int32"))
        try:
            me.polygons.foreach_set("loop_total", np.full(nf, 3, dtype="int32"))
        except Exception:
            pass
        me.update(calc_edges=True)
        if len(me.polygons) != nf or me.validate():
            raise RuntimeError("bad fast fill")
    except Exception:
        bpy.data.meshes.remove(me)
        me = bpy.data.meshes.new(f"grass_{idx}")
        me.from_pydata(verts.tolist(), [], faces.tolist())
    shades = G.get("shades", [0.42, 0.5, 0.58])
    for v_ in list(shades)[:3] + [float(G.get("tip_shade", 0.92))]:
        me.materials.append(grey(v_))
    me.polygons.foreach_set("material_index", mats.astype("int32"))
    if smooth_from is not None:
        sm = np.zeros(len(me.polygons), bool); sm[smooth_from:] = True
        me.polygons.foreach_set("use_smooth", sm)
    me.update()
    ob = bpy.data.objects.new(G.get("name", f"grass_{idx}"), me)
    coll.objects.link(ob)
    ob["bo_tags"] = "thin"
    ob.hide_select = True
    return ob


# ------------------------------------------------------------------ build
def build(S):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.name = S["name"]
    n, fps = S["frames"], S["fps"]
    scene.render.fps = fps
    scene.frame_start, scene.frame_end = 1, n
    scene.sync_mode = "FRAME_DROP"                    # viewport playback holds real time
    scene.render.resolution_x, scene.render.resolution_y = S["res"]
    scene.render.resolution_percentage = 100
    scene.unit_settings.system = "METRIC"
    setup_workbench(scene)
    world = bpy.data.worlds.new("sky")
    world.color = SKY
    scene.world = world

    c_set, c_cast, c_cam = collection("Set"), collection("Cast"), collection("Cameras")
    cube, cyl = unit_cube(), unit_cylinder()
    for me in (cube, cyl):                       # one empty slot so each object can carry its own grey
        if not me.materials:
            me.materials.append(None)
    for s in S["solids"]:
        if "rock" in s["tags"]:
            import zlib
            ob = bpy.data.objects.new(s["name"], rock_mesh(f"rock_{s['name']}", zlib.crc32(s["name"].encode())))
        else:
            ob = bpy.data.objects.new(s["name"], cyl if s["shape"] == "cyl" else cube)
        ob.location, ob.scale = s["c"], s["s"]
        ob.rotation_euler = (0, 0, math.radians(s.get("yaw", 0.0)))
        c_set.objects.link(ob)
        ob.material_slots[0].link = "OBJECT"
        ob.material_slots[0].material = grey(s["shade"])
        ob["bo_tags"] = ",".join(s["tags"])
        ob.hide_select = True

    for gi, gs in enumerate(S.get("grass") or []):
        grass_object(c_set, gi, gs)
    eyes = S.get("eyes", "dot")
    if S.get("checker"):
        checker_floor(c_set, S["checker"])
    white = material("white_dot", (0.97, 0.97, 0.97))
    frames = list(range(1, n + 1))
    heads = {}                                          # cast id -> (its head object, height of the head pivot)
    for c in S["cast"]:
        cols = c["colors"]
        head_me = None
        leg_me = None
        if c["kind"] == "pill":
            H, r = c["height"], c["radius"]
            lg = c.get("legs")
            if lg:                                           # a jointed body: torso, thigh and shin, three pieces of the one pill
                zh, zk = float(lg.get("hip_z", 0.5 * H)), float(lg.get("knee_z", 0.26 * H))
                leg_me = (pill_mesh(f"thigh_{c['id']}", (zh - zk) + 2 * r, r, phase_z=zk - r, shift_z=(zk - r) - zh),
                          pill_mesh(f"shin_{c['id']}", zk + r, r, shift_z=-zk))
            if c.get("head_yaw") and H * (1.07 - HEAD_SPLIT) >= 2 * r * 0.86 + 0.02 and lg:
                me = pill_mesh(f"pill_{c['id']}", HEAD_SPLIT * H - (zh - r), r, dot=False, phase_z=zh - r, shift_z=zh - r)
                hb = (HEAD_SPLIT - 0.07) * H
                head_me = pill_mesh(f"head_{c['id']}", H - hb, r * 0.86, dot=True, dot_z=0.93 * H - hb, eyes=eyes)
            elif lg:
                me = pill_mesh(f"pill_{c['id']}", H - (zh - r), r, dot=(eyes == "two"), dot_z=0.93 * H - (zh - r), eyes=eyes, phase_z=zh - r, shift_z=zh - r)
            elif c.get("head_yaw") and H * (1.07 - HEAD_SPLIT) >= 2 * r * 0.86 + 0.02:   # a head that turns on its own
                me = pill_mesh(f"pill_{c['id']}", HEAD_SPLIT * H, r, dot=False)
                hb = (HEAD_SPLIT - 0.07) * H
                head_me = pill_mesh(f"head_{c['id']}", H - hb, r * 0.86, dot=True, dot_z=0.93 * H - hb, eyes=eyes)   # turning heads keep the look dot
            else:
                me = pill_mesh(f"pill_{c['id']}", H, r, dot=(eyes == "two"), eyes=eyes)
            mats3 = (material(f"{c['id']}_a", cols[0]),
                     material(f"{c['id']}_b", cols[1] if len(cols) > 1 else (0.95, 0.95, 0.95)), white)
            for m_ in (me, head_me) + (leg_me or ()):
                if m_:
                    for mt in mats3:
                        m_.materials.append(mt)
            ob = bpy.data.objects.new(c["id"], me)
        else:
            sz = c.get("size") or [0.5, 0.5, 0.5]
            mat = material(f"{c['id']}_a", cols[0])
            if c["kind"] == "box" and c.get("shape") == "puff":
                import zlib
                v, f, nsm = puff_shape(zlib.crc32(c["id"].encode()), sz)
                me = bpy.data.meshes.new(f"prop_{c['id']}"); me.from_pydata(v, [], f)
                me.polygons.foreach_set("use_smooth", [i < nsm for i in range(len(f))])
            elif c["kind"] == "sphere":
                v, f = uv_sphere(c["id"], sz[0] / 2, 20, 10, offset=(0, 0, sz[0] / 2))
                me = bpy.data.meshes.new(f"prop_{c['id']}"); me.from_pydata(v, [], f)
                me.polygons.foreach_set("use_smooth", [True] * len(f))
            else:
                me = bpy.data.meshes.new(f"prop_{c['id']}")
                src = cyl if c["kind"] == "cylinder" else cube
                verts = [(p.co.x * sz[0], p.co.y * sz[1], (p.co.z + 0.5) * sz[2]) for p in src.vertices]
                faces = [tuple(p.vertices) for p in src.polygons]
                box_mats = None
                if c["kind"] == "vehicle" and c.get("boxes"):   # open cabin with seats, from vehicle.py
                    verts, faces, box_mats = boxes_mesh(c["boxes"])
                elif c["kind"] == "vehicle":
                    verts, faces = vehicle_shape(sz, c.get("open", False))
                me.from_pydata(verts, [], faces)
            me.materials.append(mat)
            if c["kind"] == "vehicle":                      # white nose block shows the front
                me.materials.append(white)
                if box_mats:
                    me.materials.append(material("bo_interior", (0.10, 0.10, 0.11)))
                    for i, p in enumerate(me.polygons):
                        p.material_index = box_mats[i // 6]
                else:
                    k = len(me.polygons) - 6
                    for p in me.polygons[k:]:
                        p.material_index = 1
            ob = bpy.data.objects.new(c["id"], me)
        c_cast.objects.link(ob)
        ob["bo_kind"] = c["kind"]
        oh = c.get("on_head")
        if oh and oh["to"] in heads:                    # rides the parent's head: turns and tips with it
            hd_, hb_ = heads[oh["to"]]
            ob.parent = hd_
            ob.location = (oh["offset"][0], oh["offset"][1], oh["offset"][2] - hb_)
            if c.get("vis"):
                hid = [0.0 if v else 1.0 for v in c["vis"]]
                write_curves(ob, "OBJECT", {("hide_render", 0): (list(zip(frames, hid)), CONSTANT),
                                            ("hide_viewport", 0): (list(zip(frames, hid)), CONSTANT)}, f"{c['id']}_move")
            continue
        ob.location = c["pos"][0]
        rz = [-math.radians(h) for h in c["head"]]
        for i in range(1, len(rz)):                          # unwrap
            while rz[i] - rz[i - 1] > math.pi: rz[i] -= 2 * math.pi
            while rz[i] - rz[i - 1] < -math.pi: rz[i] += 2 * math.pi
        ob.rotation_euler = (0, 0, rz[0])
        curves = {}
        tilt = c.get("tilt")
        if tilt:                                             # body pitch (nose up) and roll (right side down)
            px = [math.radians(a[0]) for a in tilt]; ry = [math.radians(a[1]) for a in tilt]
            ob.rotation_euler = (px[0], ry[0], rz[0])
            if varies(px):
                curves[("rotation_euler", 0)] = (list(zip(frames, px)), LINEAR)
            if varies(ry):
                curves[("rotation_euler", 1)] = (list(zip(frames, ry)), LINEAR)
        if c["moving"]:
            for k in range(3):
                vals = [p[k] for p in c["pos"]]
                if varies(vals):
                    curves[("location", k)] = (list(zip(frames, vals)), LINEAR)
            if varies(rz):
                curves[("rotation_euler", 2)] = (list(zip(frames, rz)), LINEAR)
        if c.get("vis"):
            hid = [0.0 if v else 1.0 for v in c["vis"]]
            curves[("hide_render", 0)] = (list(zip(frames, hid)), CONSTANT)
            curves[("hide_viewport", 0)] = (list(zip(frames, hid)), CONSTANT)
        if curves:
            write_curves(ob, "OBJECT", curves, f"{c['id']}_move")
        if head_me:                                          # head yaw relative to the body, keyed per frame
            hd = bpy.data.objects.new(f"head_{c['id']}", head_me)
            c_cast.objects.link(hd)
            hd.parent = ob
            hd.location = (0, 0, (HEAD_SPLIT - 0.07) * c["height"])
            rel = [-math.radians(g_ang(c["head"][i], c["head_yaw"][i])) for i in range(len(c["head_yaw"]))]
            tip = [math.radians(a) for a in (c.get("head_pitch") or [0.0] * len(rel))]   # the head tips up (+) or down
            hd.rotation_euler = (tip[0], 0, rel[0])
            hd["bo_kind"] = "head"
            heads[c["id"]] = (hd, (HEAD_SPLIT - 0.07) * c["height"])
            hcurves = {}
            if varies(rel):
                hcurves[("rotation_euler", 2)] = (list(zip(frames, rel)), LINEAR)
            if varies(tip):
                hcurves[("rotation_euler", 0)] = (list(zip(frames, tip)), LINEAR)
            if hcurves:
                write_curves(hd, "OBJECT", hcurves, f"{c['id']}_head_turn")
        if leg_me:                                           # thigh hangs from the hip, shin from the knee; angles keyed per frame
            hipv, kneev = leg_angles(lg, len(frames), fps)
            th = bpy.data.objects.new(f"thigh_{c['id']}", leg_me[0])
            sn = bpy.data.objects.new(f"shin_{c['id']}", leg_me[1])
            for o_, par, z_, vals, sign in ((th, ob, zh, hipv, 1.0), (sn, th, -(zh - zk), kneev, -1.0)):
                c_cast.objects.link(o_)
                o_.parent = par
                o_.location = (0, 0, z_)
                rx = [sign * math.radians(a) for a in vals]      # hip + = thigh swings forward, knee + = shin folds back
                o_.rotation_euler = (rx[0], 0, 0)
                o_["bo_kind"] = "leg"
                lc = {}
                if varies(rx):
                    lc[("rotation_euler", 0)] = (list(zip(frames, rx)), LINEAR)
                if c.get("vis"):
                    hid = [0.0 if v else 1.0 for v in c["vis"]]
                    lc[("hide_render", 0)] = (list(zip(frames, hid)), CONSTANT)
                    lc[("hide_viewport", 0)] = (list(zip(frames, hid)), CONSTANT)
                if lc:
                    write_curves(o_, "OBJECT", lc, f"{o_.name}_bend")
        if c["kind"] == "pill":
            e = bpy.data.objects.new(f"eye_{c['id']}", None)
            e.empty_display_size = 0.08
            e.parent = ob
            e.location = (0, 0, 0.93 * c["height"])
            e.hide_viewport = e.hide_render = True
            c_cast.objects.link(e)
            # where the lens focuses: on the eyes, on the front of the head (it turns with the head). The eye point
            # above sits on the axis inside the head, which is out of focus at a wide open stop.
            hd_ = bpy.data.objects.get(f"head_{c['id']}")
            fc = bpy.data.objects.new(f"face_{c['id']}", None)
            fc.empty_display_size = 0.04
            fc.parent = hd_ or ob
            rr = float(c.get("radius", 0.21))
            fc.location = (0, 0.8 * rr, 0.93 * c["height"] - (hd_.location.z if hd_ else 0.0))
            fc.hide_viewport = fc.hide_render = True
            c_cast.objects.link(fc)

    cams = []
    for sh in S["shots"]:
        cam = build_camera(scene, c_cam, S, sh)
        cams.append(cam)
        m = scene.timeline_markers.new(f"S{sh['index']} {sh['name']}", frame=sh["f0"])
        m.camera = cam
    scene.camera = cams[0]
    meta = {k: S[k] for k in ("name", "fps", "aspect", "res", "frames", "duration")}
    meta["shots"] = [{k: sh[k] for k in ("index", "name", "mode", "start", "end", "f0", "f1", "lens", "sensor", "focus", "fstop")}
                     for sh in S["shots"]]
    scene["blockout"] = json.dumps(meta)
    scene.frame_set(1)
    return scene


def checker_floor(coll, ck):
    """A checkerboard on the ground for perspective: one mesh, two greys.
    ck = {square = 2.0, area = [x0, y0, x1, y1], shades = [0.34, 0.24]} (or true for the defaults)."""
    ck = ck if isinstance(ck, dict) else {}
    sq = float(ck.get("square", 2.0))
    x0, y0, x1, y1 = ck.get("area", [-80.0, -80.0, 80.0, 80.0])
    a, b = ck.get("shades", [0.34, 0.24])
    nx, ny = int(round((x1 - x0) / sq)), int(round((y1 - y0) / sq))
    verts, faces, mats = [], [], []
    for j in range(ny + 1):
        for i in range(nx + 1):
            verts.append((x0 + i * sq, y0 + j * sq, 0.004))
    for j in range(ny):
        for i in range(nx):
            v = j * (nx + 1) + i
            faces.append((v, v + 1, v + nx + 2, v + nx + 1))
            mats.append((i + j) % 2)
    me = bpy.data.meshes.new("bo_checker")
    me.from_pydata(verts, [], faces)
    me.materials.append(grey(a))
    me.materials.append(grey(b))
    me.polygons.foreach_set("material_index", mats)
    me.update()
    ob = bpy.data.objects.new("checker_floor", me)
    coll.objects.link(ob)
    ob.hide_select = True
    return ob


def boxes_mesh(boxes):
    """[[cx, cy, cz, sx, sy, sz, mat], ...] -> verts, faces and one material index per box."""
    verts, faces, mats = [], [], []
    for cx, cy, cz, sx, sy, sz, m in boxes:
        b = len(verts)
        for x in (-0.5, 0.5):
            for y in (-0.5, 0.5):
                for z in (-0.5, 0.5):
                    verts.append((cx + x * sx, cy + y * sy, cz + z * sz))
        for f in [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]:
            faces.append(tuple(b + i for i in f))
        mats.append(int(m))
    return verts, faces, mats


def vehicle_shape(sz, is_open):
    """Body box plus a cabin (or low sides when open) plus a nose block. Front = +Y."""
    w, l, h = sz
    verts, faces = [], []
    def add_box(cx, cy, cz, sx, sy, szz):
        b = len(verts)
        for x in (-0.5, 0.5):
            for y in (-0.5, 0.5):
                for z in (-0.5, 0.5):
                    verts.append((cx + x * sx, cy + y * sy, cz + z * szz))
        for f in [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]:
            faces.append(tuple(b + i for i in f))
    body_h = h * (0.45 if not is_open else 0.6)
    add_box(0, 0, 0.18 + body_h / 2, w, l, body_h)
    if is_open:
        add_box(-w / 2 + 0.04, -l * 0.1, 0.18 + body_h + 0.12, 0.08, l * 0.7, 0.24)
        add_box(w / 2 - 0.04, -l * 0.1, 0.18 + body_h + 0.12, 0.08, l * 0.7, 0.24)
    else:
        add_box(0, -l * 0.08, 0.18 + body_h + (h - body_h - 0.18) / 2, w * 0.9, l * 0.5, h - body_h - 0.18)
    add_box(0, l / 2 - 0.12, 0.18 + body_h + 0.05, w * 0.5, 0.24, 0.10)     # nose, last 6 faces
    return verts, faces


def build_camera(scene, coll, S, sh):
    cd = bpy.data.cameras.new(f"cam_{sh['index']}")
    cd.sensor_fit = "AUTO"
    cd.sensor_width = sh["sensor_width"]
    cd.lens = sh["cam"]["focal"][0]
    cd.clip_start, cd.clip_end = 0.05, 3000.0
    cd.passepartout_alpha = 1.0
    cd.dof.use_dof = False
    cam = bpy.data.objects.new(f"cam_{sh['index']}_{sh['name'].replace(' ', '_')}", cd)
    coll.objects.link(cam)
    frames = list(range(sh["f0"], sh["f1"] + 1))
    P, Q, F = sh["cam"]["pos"], sh["cam"]["quat"], sh["cam"]["focal"]
    cam["bo_shot"] = sh["index"]
    cam["bo_lens"] = float(sh["lens"])
    # a pill is focused at its eye, a prop at its own origin
    focus = None
    if isinstance(sh.get("focus"), str):                 # a pill is sharp on its eyes, a prop at its own origin
        focus = next((o for o in (bpy.data.objects.get(f"{k}{sh['focus']}") for k in ("face_", "eye_", "")) if o), None)
    if focus:
        cd.dof.focus_object = focus
    cd.dof.aperture_fstop = float(sh.get("fstop") or 2.8)
    cam["bo_fstop"] = cd.dof.aperture_fstop
    if sh.get("focus_path"):                          # timed focus pulls: an empty the lens follows
        FP = sh["focus_path"]
        fe = bpy.data.objects.new(f"focus_{sh['index']}", None)
        fe.empty_display_type, fe.empty_display_size = "SPHERE", 0.06
        coll.objects.link(fe)
        fe.location = FP[0]
        fcur = {("location", k): (list(zip(frames, [p[k] for p in FP])), LINEAR)
                for k in range(3) if varies([p[k] for p in FP])}
        if fcur:
            write_curves(fe, "OBJECT", fcur, f"focus_{sh['index']}_pull")
        cd.dof.focus_object = fe
    cam.rotation_mode = "QUATERNION"
    cam.location, cam.rotation_quaternion = P[0], Q[0]
    curves = {}
    for k in range(3):
        if varies([p[k] for p in P]):
            curves[("location", k)] = (list(zip(frames, [p[k] for p in P])), LINEAR)
    if any(varies([q[k] for q in Q]) for k in range(4)):
        for k in range(4):
            curves[("rotation_quaternion", k)] = (list(zip(frames, [q[k] for q in Q])), LINEAR)
    if curves:
        write_curves(cam, "OBJECT", curves, f"cam_{sh['index']}_move")
    if varies(F, 1e-4):
        write_curves(cd, "CAMERA", {("lens", 0): (list(zip(frames, F)), LINEAR)}, f"cam_{sh['index']}_lens")
    if S.get("letterbox"):
        letterbox_bars(scene, coll, cam, S)
    return cam


def letterbox_keys(scene, S):
    """letterbox = {keys = [{t, frac}, ...]}: frac = height of EACH bar as a share of the frame (0.5 = closed).
    Keyed once on the scene as bo_letterbox; every camera's bars read it through a driver."""
    if "bo_letterbox" in scene.keys():
        return
    lb = S["letterbox"]
    keys = lb.get("keys", lb) if isinstance(lb, dict) else lb
    scene["bo_letterbox"] = float(keys[0]["frac"]) if keys else 0.0
    fps = S["fps"]
    for k in keys:
        scene["bo_letterbox"] = float(k["frac"])
        scene.keyframe_insert('["bo_letterbox"]', frame=1 + round(float(k["t"]) * fps))
    ad = scene.animation_data
    act = ad.action if ad else None
    if act:
        try:
            fcs = act.fcurves
        except AttributeError:                       # Blender 5 layered actions
            fcs = [fc for l in act.layers for st in l.strips for cb in st.channelbags for fc in cb.fcurves]
        for fc in fcs:
            if fc.data_path == '["bo_letterbox"]':
                for kp in fc.keyframe_points:
                    kp.interpolation = lb.get("interp", "BEZIER").upper() if isinstance(lb, dict) else "BEZIER"


def letterbox_bars(scene, coll, cam, S):
    """Two black planes just past the near clip, parented to the camera, sized by drivers on the lens."""
    letterbox_keys(scene, S)
    w, h = S["res"]
    sw = cam.data.sensor_width
    d = 0.06
    kh = 1.0 if h >= w else h / w                 # sensor_fit AUTO: sensor_width spans the longer side
    kw = w / h if h >= w else 1.0
    full_h = d * sw * kh                          # frame height at distance d, times lens
    full_w = d * sw * kw * 1.04
    me = bpy.data.meshes.get("letterbox_plane")
    if not me:
        me = bpy.data.meshes.new("letterbox_plane")
        me.from_pydata([(-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0)], [], [(0, 1, 2, 3)])
        m = material("letterbox_black", (0.0, 0.0, 0.0))
        me.materials.append(m)
    for sgn, nm in ((1, "top"), (-1, "bottom")):
        ob = bpy.data.objects.new(f"letterbox_{nm}_{cam.name}", me)
        coll.objects.link(ob)
        ob.parent = cam
        ob.location = (0, 0, -d)
        ob.hide_select = True
        for path, idx, expr in (("scale", 0, f"{full_w:.6f}/lens"),
                                ("scale", 1, f"{full_h:.6f}*f/lens + 0.0004"),
                                ("location", 1, f"{sgn}*{full_h:.6f}*(0.5-f/2)/lens")):
            fc = ob.driver_add(path, idx)
            dr = fc.driver
            dr.type = "SCRIPTED"
            for vn, idt, idv, dp in (("lens", "CAMERA", cam.data, "lens"), ("f", "SCENE", scene, '["bo_letterbox"]')):
                v = dr.variables.new()
                v.name, v.type = vn, "SINGLE_PROP"
                v.targets[0].id_type = idt
                v.targets[0].id = idv
                v.targets[0].data_path = dp
            dr.expression = expr


# ------------------------------------------------------------------ look and render
def setup_workbench(scene):
    """Flat solid look: saturated subjects on plain grey, no shadows, no depth of field."""
    scene.render.engine = "BLENDER_WORKBENCH"
    sh = scene.display.shading
    sh.light = "STUDIO"
    sh.color_type = "MATERIAL"
    sh.show_shadows = False
    sh.show_cavity = False
    sh.show_object_outline = False
    sh.show_specular_highlight = False
    sh.use_dof = False
    sh.background_type = "WORLD"
    scene.display.render_aa = "8"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.render.film_transparent = False
    scene.render.use_motion_blur = False


def pop_colours(scene, glow=0.42, contrast=0.06):
    """Coloured items stand out: every saturated material also emits its own colour, so it keeps its full
    saturation whatever the light does, and a gentle S curve on the view adds contrast to the whole frame."""
    import colorsys
    for m in bpy.data.materials:
        r, g, b = m.diffuse_color[:3]
        h, sat, val = colorsys.rgb_to_hsv(r, g, b)
        white = sat < 0.08 and val > 0.9                 # eyes, fluff: stay white instead of going grey in the shade
        if (sat < 0.25 and not white) or val < 0.08:
            continue
        m.use_nodes = True
        nt = m.node_tree
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if not bsdf:
            continue
        r2, g2, b2 = colorsys.hsv_to_rgb(h, min(1.0, sat * 1.15), val)
        bsdf.inputs["Base Color"].default_value = (r2, g2, b2, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.9
        bsdf.inputs["Emission Color"].default_value = (r2, g2, b2, 1.0)
        bsdf.inputs["Emission Strength"].default_value = glow * (0.8 if white else 1.0)
    vs = scene.view_settings
    vs.use_curve_mapping = True
    cm = vs.curve_mapping
    cv = cm.curves[3]
    while len(cv.points) > 2:
        cv.points.remove(cv.points[1])
    cv.points.new(0.25, 0.25 - contrast)
    cv.points.new(0.75, 0.75 + contrast)
    cm.update()


def setup_cinematic(scene):
    """Optional export: real depth of field on the focus subject and motion blur."""
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.use_motion_blur = True
    scene.render.motion_blur_shutter = 0.5
    scene.view_settings.view_transform = "Standard"   # same contrast as the plain reference (the default AgX washes it out)
    scene.view_settings.look = "None"
    try:
        scene.eevee.taa_render_samples = 24
        scene.eevee.motion_blur_steps = 2
    except Exception:
        pass
    w = scene.world or bpy.data.worlds.new("sky")
    scene.world = w
    w.use_nodes = True
    # the camera sees the plain sky; the scene is lit by a dimmer copy, so greys keep the
    # plain reference's contrast instead of washing out
    nt = w.node_tree
    for nd in list(nt.nodes):
        if nd.type != "OUTPUT_WORLD":
            nt.nodes.remove(nd)
    out = next(nd for nd in nt.nodes if nd.type == "OUTPUT_WORLD")
    lit = nt.nodes.new("ShaderNodeBackground")
    lit.inputs[0].default_value = (*SKY, 1.0)
    lit.inputs[1].default_value = 0.3
    sky = nt.nodes.new("ShaderNodeBackground")
    sky.inputs[0].default_value = (*SKY, 1.0)
    sky.inputs[1].default_value = 1.0
    lp = nt.nodes.new("ShaderNodeLightPath")
    mix = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lp.outputs["Is Camera Ray"], mix.inputs[0])
    nt.links.new(lit.outputs[0], mix.inputs[1])
    nt.links.new(sky.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], out.inputs["Surface"])
    if not bpy.data.objects.get("bo_sun"):
        ld = bpy.data.lights.new("bo_sun", "SUN")
        ld.energy = 1.0
        ld.use_shadow = False
        sun = bpy.data.objects.new("bo_sun", ld)
        sun.rotation_euler = (math.radians(50), 0, math.radians(30))
        scene.collection.objects.link(sun)
    for ob in scene.objects:
        if ob.type == "CAMERA":
            ob.data.dof.use_dof = True


def shot_meta(scene):
    return json.loads(scene["blockout"])


def camera_at(scene, frame):
    cam = scene.camera
    best = -1
    for m in scene.timeline_markers:
        if m.camera and m.frame <= frame and m.frame > best:
            best, cam = m.frame, m.camera
    return cam


def set_size(scene, width):
    meta = shot_meta(scene)
    w, h = meta["res"]
    long_side = max(w, h)
    k = width / long_side
    even = lambda x: max(2, int(round(x * k / 2)) * 2)
    scene.render.resolution_x, scene.render.resolution_y = even(w), even(h)
    scene.render.resolution_percentage = 100


def render_stills(scene, frames, out_dir, width):
    os.makedirs(out_dir, exist_ok=True)
    set_size(scene, width)
    scene.render.image_settings.file_format = "JPEG"
    scene.render.image_settings.quality = 90
    for f in frames:
        scene.frame_set(f)
        scene.camera = camera_at(scene, f)
        scene.render.filepath = os.path.join(out_dir, f"f_{f:04d}.jpg")
        bpy.ops.render.render(write_still=True)


def set_shutter_position(scene, where):
    for holder in (scene.render, getattr(scene, "eevee", None)):
        if holder is not None and hasattr(holder, "motion_blur_position"):
            holder.motion_blur_position = where
            return


def render_video(scene, out_dir, width, cinematic=False, frange=None, shutter=None, pop=False, samples=None, steps=None):
    os.makedirs(out_dir, exist_ok=True)
    if cinematic:
        setup_cinematic(scene)
        if pop:
            pop_colours(scene)
        for attr, val in (("taa_render_samples", samples), ("motion_blur_steps", steps)):
            if val:
                try:
                    setattr(scene.eevee, attr, int(val))
                except AttributeError:
                    pass
        if shutter is not None:                       # longer motion blur on request
            scene.render.motion_blur_shutter = float(shutter)
            try:
                scene.eevee.motion_blur_steps = 4
            except AttributeError:
                pass
    else:
        setup_workbench(scene)
    set_size(scene, width)
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.compression = 15
    scene.render.filepath = os.path.join(out_dir, "f_")
    f0, f1 = frange or (scene.frame_start, scene.frame_end)
    cuts = sorted({m.frame for m in scene.timeline_markers if m.camera and f0 < m.frame <= f1})
    spans = list(zip([f0] + cuts, [c - 1 for c in cuts] + [f1]))
    for a, b in spans:                                # one pass per shot: the cut is exact
        # With motion blur the shutter is open across half a frame. Centred on the frame it would reach over the
        # cut on a shot's first and last frame and smear whatever jumps or appears there, so the first frame
        # opens its shutter on the frame and the last frame closes it on the frame.
        parts = [(a, b, "CENTER")]
        if cinematic and b - a >= 2:
            parts = [(a, a, "START"), (a + 1, b - 1, "CENTER"), (b, b, "END")]
        for pa, pb, where in parts:
            if cinematic:
                set_shutter_position(scene, where)
            scene.frame_start, scene.frame_end = pa, pb
            scene.frame_set(pa)
            scene.camera = camera_at(scene, pa)
            bpy.ops.render.render(animation=True)
    scene.frame_start, scene.frame_end = f0, f1
    return f0, f1


def encode_video(scene, frame_dir, mp4, f0, f1):
    """PNG frames -> H.264 mp4 with the encoder built into Blender, so nothing else has to be installed.
    The frames go through a sequencer strip in a scratch scene with the Standard view, which leaves
    their colours as rendered."""
    names = [f"f_{f:04d}.png" for f in range(f0, f1 + 1)]
    names = [n for n in names if os.path.exists(os.path.join(frame_dir, n))]
    if not names:
        raise RuntimeError("no frames to encode")
    enc = bpy.data.scenes.new("bo_encode")
    r = enc.render
    r.resolution_x, r.resolution_y = scene.render.resolution_x, scene.render.resolution_y
    r.resolution_percentage = 100
    r.fps, r.fps_base = scene.render.fps, scene.render.fps_base
    enc.frame_start, enc.frame_end = 1, len(names)
    enc.view_settings.view_transform = "Standard"
    enc.view_settings.look = "None"
    se = enc.sequence_editor_create()
    strip = se.strips.new_image("frames", os.path.join(frame_dir, names[0]), 1, 1)
    for n in names[1:]:
        strip.elements.append(n)
    r.use_sequencer = True
    try:
        r.image_settings.media_type = "VIDEO"         # Blender 5: pick video output before the format
    except (AttributeError, TypeError):
        pass
    r.image_settings.file_format = "FFMPEG"
    r.ffmpeg.format = "MPEG4"
    r.ffmpeg.codec = "H264"
    r.ffmpeg.constant_rate_factor = "HIGH"
    r.ffmpeg.ffmpeg_preset = "GOOD"
    r.ffmpeg.gopsize = 12
    r.ffmpeg.audio_codec = "NONE"
    r.use_file_extension = False
    r.filepath = mp4
    bpy.ops.render.render(animation=True, scene=enc.name)
    bpy.data.scenes.remove(enc)


def render_video_frames(task):
    """Stills pulled out of an encoded video, to look at what was really written. Frame n of the
    video is frame n of the shot."""
    os.makedirs(task["dir"], exist_ok=True)
    sc = bpy.data.scenes.new("bo_frames")
    se = sc.sequence_editor_create()
    strip = se.strips.new_movie("video", task["mp4"], 1, 1)
    el = strip.elements[0]
    w, h = (el.orig_width, el.orig_height) if el.orig_width and el.orig_height else task["size"]
    sc.render.resolution_x, sc.render.resolution_y = int(w), int(h)
    sc.render.resolution_percentage = 100
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
    sc.render.use_sequencer = True
    sc.render.image_settings.file_format = "JPEG"
    sc.render.image_settings.quality = 90
    sc.render.filepath = os.path.join(task["dir"], "f_")
    for n in task["frames"]:                          # a one frame animation per still: a plain still render
        sc.frame_start = sc.frame_end = int(n)        # of another scene does not move its sequencer to the frame
        bpy.ops.render.render(animation=True, scene=sc.name)
    bpy.data.scenes.remove(sc)


def render_lens(scene, task):
    os.makedirs(task["dir"], exist_ok=True)
    set_size(scene, task["width"])
    scene.render.image_settings.file_format = "JPEG"
    scene.frame_set(task["frame"])
    for m in scene.timeline_markers:                  # bound markers would switch the camera back
        m.camera = None
    cd = bpy.data.cameras.new("lens_pick")
    cam = bpy.data.objects.new("lens_pick", cd)
    scene.collection.objects.link(cam)
    cam.rotation_mode = "QUATERNION"
    cd.clip_start, cd.clip_end = 0.05, 3000.0
    for c in task["cams"]:
        cd.lens, cd.sensor_width = c["lens"], c["sensor_width"]
        cam.location, cam.rotation_quaternion = c["pos"], c["quat"]
        scene.camera = cam
        scene.render.filepath = os.path.join(task["dir"], f"lens_{int(c['lens']):03d}.jpg")
        bpy.ops.render.render(write_still=True)
    bpy.data.objects.remove(cam)


def render_plate(scene, task):
    """Location plate: one grey still of the set alone, through the shot camera at a chosen frame.
    Everything in the Cast collection (people, vehicles, props, arms) is removed except the ids in
    `keep`; the checkerboard floor goes too. Only this background process changes, never the .blend."""
    keep = set(task.get("keep", []))
    coll = bpy.data.collections.get("Cast")
    roots = {}
    for ob in (list(coll.objects) if coll else []):
        root = ob
        while root.parent:
            root = root.parent
        roots[ob] = root.name
    for ob, root in roots.items():
        if root not in keep:
            bpy.data.objects.remove(ob)
    ck = bpy.data.objects.get("checker_floor")
    if ck and not task.get("checker"):
        bpy.data.objects.remove(ck)
    set_size(scene, task["width"])
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.frame_set(task["frame"])
    scene.camera = camera_at(scene, task["frame"])
    scene.render.filepath = task["path"]
    bpy.ops.render.render(write_still=True)


def main():
    job = json.load(open(sys.argv[sys.argv.index("--") + 1]))
    times = {}
    t = time.time()
    if job.get("open"):
        bpy.ops.wm.open_mainfile(filepath=job["open"], load_ui=False)
        scene = bpy.context.scene
    elif job.get("solved"):
        S = json.load(open(job["solved"]))
        scene = build(S)
        os.makedirs(os.path.dirname(job["blend"]), exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=job["blend"], check_existing=False)
    else:
        scene = bpy.context.scene                     # a job that needs no blockout scene
    times["build"] = time.time() - t
    for task in job.get("tasks", []):
        t = time.time()
        if task["type"] == "stills":
            setup_workbench(scene)
            render_stills(scene, task["frames"], task["dir"], task["width"])
        elif task["type"] == "video":
            f0, f1 = render_video(scene, task["dir"], task["width"], task.get("cinematic", False), task.get("range"),
                                  task.get("shutter"), task.get("pop", False), task.get("samples"), task.get("steps"))
            if task.get("mp4"):
                encode_video(scene, task["dir"], task["mp4"], f0, f1)
        elif task["type"] == "lens":
            setup_workbench(scene)
            render_lens(scene, task)
        elif task["type"] == "plate":
            setup_workbench(scene)
            render_plate(scene, task)
        elif task["type"] == "video_frames":
            render_video_frames(task)
        times[task["type"]] = times.get(task["type"], 0.0) + time.time() - t
    print("BLOCKOUT_TIMES " + json.dumps(times))


if __name__ == "__main__":
    main()
