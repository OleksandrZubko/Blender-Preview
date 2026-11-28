"""Parametric grey sets. Pure Python: every kit returns plain solids so the solver
can measure clearance without Blender.

A solid is {"name", "shape": "box"|"cyl", "c": centre xyz, "s": size xyz, "yaw": deg,
"shade": grey 0..1, "tags": [..]}. Tags: "floor" (walkable top), "roof" (hidden in plans),
"thin" (skipped by clearance, e.g. floor joints).
"""
import random

G_ROAD, G_FLOOR, G_WALK, G_JOINT = 0.20, 0.30, 0.36, 0.24
G_WALL, G_CEIL, G_FURN, G_TRIM, G_MARK = 0.50, 0.64, 0.40, 0.58, 0.44


class Set:
    def __init__(self):
        self.solids, self.ramps, self.spots = [], [], {}
        self.bounds = None

    def box(self, name, c, s, shade=G_WALL, tags=(), yaw=0.0, shape="box"):
        self.solids.append({"name": name, "shape": shape, "c": [float(v) for v in c],
                            "s": [float(v) for v in s], "yaw": float(yaw),
                            "shade": float(shade), "tags": list(tags)})

    def slab(self, name, x0, x1, y0, y1, top=0.0, thick=0.2, shade=G_FLOOR, tags=("floor",)):
        self.box(name, ((x0 + x1) / 2, (y0 + y1) / 2, top - thick / 2),
                 (abs(x1 - x0), abs(y1 - y0), thick), shade, tags)

    def joints(self, x0, x1, y0, y1, step, z=0.0, shade=G_JOINT):
        """Thin expansion joints: parallax cues on plain floors, far lower contrast than a checker."""
        if not step:
            return
        n = 0
        x = x0 + step
        while x < x1 - 1e-6:
            self.box(f"joint_x{n}", (x, (y0 + y1) / 2, z + 0.002), (0.04, y1 - y0, 0.004), shade, ("thin",)); n += 1
            x += step
        y = y0 + step
        while y < y1 - 1e-6:
            self.box(f"joint_y{n}", ((x0 + x1) / 2, y, z + 0.002), (x1 - x0, 0.04, 0.004), shade, ("thin",)); n += 1
            y += step

    def shift(self, at):
        dx, dy = at[0], at[1]
        dz = at[2] if len(at) > 2 else 0.0
        for s in self.solids:
            s["c"] = [s["c"][0] + dx, s["c"][1] + dy, s["c"][2] + dz]
        for r in self.ramps:
            r["x0"] += dx; r["x1"] += dx; r["y0"] += dy; r["y1"] += dy; r["z0"] += dz; r["z1"] += dz
        self.spots = {k: [v[0] + dx, v[1] + dy, v[2] + dz] for k, v in self.spots.items()}
        return self


# ------------------------------------------------------------------ kits
def ground(size=80, joints=4.0, scatter=True, seed=1, clear=12.0, **_):
    """Open ground with coarse grey masses around a clear centre."""
    S = Set(); h = size / 2
    S.slab("ground", -h, h, -h, h)
    S.joints(-min(h, 24), min(h, 24), -min(h, 24), min(h, 24), joints)
    if scatter:
        rnd = random.Random(seed)
        for i in range(34):
            a = rnd.uniform(0, 6.283); r = rnd.uniform(clear, h * 0.9)
            import math
            w, d, z = rnd.uniform(1.0, 5.0), rnd.uniform(1.0, 5.0), rnd.choice([0.6, 1.0, 1.4, 2.5, 4.0, 7.0])
            S.box(f"mass{i}", (r * math.cos(a), r * math.sin(a), z / 2), (w, d, z),
                  rnd.uniform(0.40, 0.58), yaw=rnd.choice([0, 0, 15, 30, 45]))
    return S


def street(length=80, road=7.0, sidewalk=2.6, blocks=True, lamps=True, parked=3, seed=2,
           dashes=True, **_):
    """Straight street along Y. Road centre at x = 0."""
    S = Set(); L = length / 2; rw = road / 2
    S.slab("road", -rw, rw, -L, L, shade=G_ROAD)
    for sgn, side in ((-1, "w"), (1, "e")):
        x0, x1 = sorted((sgn * rw, sgn * (rw + sidewalk)))
        S.slab(f"sidewalk_{side}", x0, x1, -L, L, top=0.15, thick=0.35, shade=G_WALK)
        b0, b1 = sorted((sgn * (rw + sidewalk), sgn * (rw + sidewalk + 40)))
        S.slab(f"lot_{side}", b0, b1, -L, L, top=0.15, thick=0.35, shade=0.32)   # ground under and between the blocks
    if dashes:
        y = -L + 2
        i = 0
        while y < L - 3:
            S.box(f"dash{i}", (0, y + 1.5, 0.002), (0.14, 3.0, 0.004), G_MARK, ("thin",)); i += 1
            y += 9.0
    rnd = random.Random(seed)
    if blocks:
        for sgn, side in ((-1, "w"), (1, "e")):
            y = -L; i = 0
            face = sgn * (rw + sidewalk)
            while y < L:
                w = rnd.uniform(6, 13); hgt = rnd.choice([5, 7, 9, 12, 16, 22]); dep = rnd.uniform(8, 12)
                w = min(w, L - y)
                if w < 2: break
                S.box(f"bldg_{side}{i}", (face + sgn * dep / 2, y + w / 2, hgt / 2), (dep, w, hgt), rnd.uniform(0.42, 0.56))
                # ground floor relief: an awning and a doorway block
                S.box(f"awning_{side}{i}", (face - sgn * 0.5, y + w / 2, 2.9), (1.0, w * 0.6, 0.18), G_TRIM)
                S.box(f"door_{side}{i}", (face - sgn * 0.06, y + w * 0.25, 1.1), (0.12, 1.2, 2.2), 0.34)
                y += w + rnd.choice([0, 0, 0, 1.8]); i += 1
    if lamps:
        y = -L + 5; i = 0
        while y < L:
            sgn = 1 if i % 2 else -1
            x = sgn * (rw + 0.4)
            S.box(f"lamp{i}", (x, y, 2.6), (0.14, 0.14, 5.2), G_TRIM)
            S.box(f"lamp_arm{i}", (x - sgn * 0.6, y, 5.1), (1.2, 0.12, 0.12), G_TRIM)
            y += 11.0; i += 1
    for i in range(int(parked)):
        sgn = rnd.choice([-1, 1]); y = rnd.uniform(-L * 0.8, L * 0.8)
        x = sgn * (rw - 1.05)
        S.box(f"parked{i}", (x, y, 0.42), (1.8, 4.3, 0.84), 0.46)
        S.box(f"parked_top{i}", (x, y - 0.2, 1.1), (1.6, 2.2, 0.55), 0.50)
    S.spots = {"road": [0, 0, 0], "west_walk": [-(rw + sidewalk / 2), 0, 0.15], "east_walk": [rw + sidewalk / 2, 0, 0.15]}
    return S


def corridor(length=24, width=2.4, height=2.8, doors=True, ends=True, lights=True, **_):
    """Corridor along Y, centred on the origin."""
    S = Set(); L = length / 2; w = width / 2; t = 0.2
    S.slab("floor", -w, w, -L, L)
    S.joints(-w, w, -L, L, 0)
    S.box("ceiling", (0, 0, height + t / 2), (width + 2 * t, length, t), G_CEIL, ("roof",))
    S.box("wall_w", (-w - t / 2, 0, height / 2), (t, length, height))
    S.box("wall_e", (w + t / 2, 0, height / 2), (t, length, height))
    if ends:
        S.box("end_s", (0, -L - t / 2, height / 2), (width + 2 * t, t, height), 0.46)
        S.box("end_n", (0, L + t / 2, height / 2), (width + 2 * t, t, height), 0.46)
    if doors:
        y = -L + 2.5; i = 0
        while y < L - 1:
            sgn = 1 if i % 2 else -1
            S.box(f"door{i}", (sgn * (w - 0.03), y, 1.05), (0.06, 0.95, 2.1), 0.36)
            S.box(f"frame{i}", (sgn * (w - 0.05), y, 2.17), (0.10, 1.15, 0.12), G_TRIM)
            y += 3.5; i += 1
    if lights:
        y = -L + 1.5; i = 0
        while y < L:
            S.box(f"light{i}", (0, y, height - 0.04), (0.5, 1.2, 0.08), 0.80); i += 1
            y += 3.0
    S.spots = {"south_end": [0, -L + 1, 0], "north_end": [0, L - 1, 0], "middle": [0, 0, 0]}
    return S


def _wall_with_gap(S, name, axis, pos, a0, a1, height, gap=None, t=0.2, shade=G_WALL):
    """A wall along x (axis='x', at y=pos) or along y (axis='y', at x=pos) from a0 to a1,
    with an optional opening gap = (centre, width, sill, top)."""
    def piece(n, lo, hi, z0, z1):
        if hi - lo < 0.01 or z1 - z0 < 0.01: return
        c = ((lo + hi) / 2, pos, (z0 + z1) / 2) if axis == "x" else (pos, (lo + hi) / 2, (z0 + z1) / 2)
        s = (hi - lo, t, z1 - z0) if axis == "x" else (t, hi - lo, z1 - z0)
        S.box(f"{name}_{n}", c, s, shade)
    if not gap:
        piece("a", a0, a1, 0, height); return
    gc, gw, sill, top = gap
    piece("a", a0, gc - gw / 2, 0, height)
    piece("b", gc + gw / 2, a1, 0, height)
    piece("sill", gc - gw / 2, gc + gw / 2, 0, sill)
    piece("head", gc - gw / 2, gc + gw / 2, top, height)


def room(width=6.0, depth=5.0, height=2.8, open=(), door="north", window="east",
         furniture="table", ceiling=True, **_):
    """Rectangular room centred on the origin. open = walls to leave out, e.g. ["south"]."""
    S = Set(); w = width / 2; d = depth / 2
    S.slab("floor", -w, w, -d, d)
    if ceiling:
        S.box("ceiling", (0, 0, height + 0.1), (width + 0.4, depth + 0.4, 0.2), G_CEIL, ("roof",))
    sides = {"north": ("x", d + 0.1, -w, w), "south": ("x", -d - 0.1, -w, w),
             "east": ("y", w + 0.1, -d, d), "west": ("y", -w - 0.1, -d, d)}
    for side, (axis, pos, a0, a1) in sides.items():
        if side in open: continue
        gap = None
        if side == door: gap = (0.0 if axis == "x" else 0.0, 0.95, 0.0, 2.1)
        elif side == window: gap = (0.0, 1.8, 0.9, 2.2)
        _wall_with_gap(S, f"wall_{side}", axis, pos, a0, a1, height, gap)
    if furniture == "table":
        S.box("table_top", (0, 0, 0.74), (1.6, 0.9, 0.06), G_FURN)
        for i, (x, y) in enumerate(((-0.7, -0.35), (0.7, -0.35), (-0.7, 0.35), (0.7, 0.35))):
            S.box(f"table_leg{i}", (x, y, 0.36), (0.07, 0.07, 0.72), G_FURN)
        for i, y in enumerate((-0.85, 0.85)):
            S.box(f"chair{i}", (0, y, 0.23), (0.45, 0.45, 0.46), 0.44)
            S.box(f"chair_back{i}", (0, y + (0.2 if y > 0 else -0.2), 0.7), (0.45, 0.06, 0.5), 0.44)
    elif furniture == "sofa":
        S.box("sofa_seat", (0, d - 0.6, 0.22), (2.2, 0.9, 0.44), G_FURN)
        S.box("sofa_back", (0, d - 0.22, 0.6), (2.2, 0.22, 0.5), G_FURN)
        S.box("low_table", (0, d - 1.9, 0.2), (1.1, 0.6, 0.4), 0.44)
    elif furniture == "desk":
        S.box("desk", (0, d - 0.6, 0.37), (1.8, 0.8, 0.74), G_FURN)
        S.box("screen", (0, d - 0.4, 1.0), (0.6, 0.05, 0.38), 0.34)
        S.box("chair", (0, d - 1.45, 0.24), (0.5, 0.5, 0.48), 0.44)
    S.spots = {"centre": [0, 0, 0], "door": [0, d - 0.3, 0] if door == "north" else [0, -d + 0.3, 0],
               "window": [w - 0.5, 0, 0], "table_south": [0, -1.5, 0], "table_north": [0, 1.5, 0]}
    return S


def hall(width=22.0, depth=36.0, height=8.0, columns=True, spacing=6.0, balcony=False, joints=3.0, **_):
    """Large hall along Y with two rows of columns."""
    S = Set(); w = width / 2; d = depth / 2; t = 0.3
    S.slab("floor", -w, w, -d, d)
    S.joints(-w, w, -d, d, joints)
    S.box("ceiling", (0, 0, height + t / 2), (width + 2 * t, depth + 2 * t, t), G_CEIL, ("roof",))
    S.box("wall_w", (-w - t / 2, 0, height / 2), (t, depth, height))
    S.box("wall_e", (w + t / 2, 0, height / 2), (t, depth, height))
    S.box("wall_n", (0, d + t / 2, height / 2), (width + 2 * t, t, height), 0.46)
    _wall_with_gap(S, "wall_s", "x", -d - t / 2, -w - t, w + t, height, (0.0, 3.0, 0.0, 3.2), t, 0.46)
    S.slab("lobby_floor", -3.5, 3.5, -d - 3.4, -d)                 # a dark lobby behind the doorway, so it is not a white panel
    S.box("lobby", (0, -d - 3.2, 2.0), (7.0, 0.3, 4.0), 0.30)
    if columns:
        y = -d + spacing / 2; i = 0
        while y < d:
            for sgn in (-1, 1):
                S.box(f"col{i}_{'e' if sgn > 0 else 'w'}", (sgn * w * 0.5, y, height / 2), (0.7, 0.7, height), 0.56, shape="cyl")
                S.box(f"colbase{i}_{'e' if sgn > 0 else 'w'}", (sgn * w * 0.5, y, 0.2), (1.0, 1.0, 0.4), 0.44)
            y += spacing; i += 1
    if balcony:
        S.box("balcony", (0, d - 2.0, 3.6), (width, 4.0, 0.3), 0.54)
        S.box("balcony_rail", (0, d - 4.0, 4.3), (width, 0.1, 1.0), G_TRIM)
    S.spots = {"centre": [0, 0, 0], "entrance": [0, -d + 1.5, 0], "far_end": [0, d - 1.5, 0]}
    return S


def stairs(steps=16, rise=0.17, run=0.30, width=3.0, landing=5.0, walls=True, **_):
    """Straight flight rising along +Y from y = 0. Pills slide on a hidden ramp."""
    S = Set(); w = width / 2; top = steps * rise; ylen = steps * run
    S.slab("lower_landing", -w - 3, w + 3, -landing, 0)
    S.joints(-w - 3, w + 3, -landing, 0, 0)
    for i in range(steps):
        z = (i + 1) * rise
        S.box(f"step{i}", (0, i * run + run / 2, z / 2), (width, run, z), 0.38 if i % 2 else 0.33)
    S.slab("upper_landing", -w - 3, w + 3, ylen, ylen + landing, top=top, thick=top + 0.2)
    S.ramps.append({"x0": -w, "x1": w, "y0": 0.0, "y1": ylen, "z0": 0.0, "z1": top})
    if walls:
        for sgn, n in ((-1, "w"), (1, "e")):
            S.box(f"stair_wall_{n}", (sgn * (w + 0.15), ylen / 2, (top + 1.0) / 2), (0.3, ylen, top + 1.0))
        S.box("back_wall", (0, ylen + landing + 0.15, top + 1.6), (width + 6.6, 0.3, 3.2), 0.46)
    S.spots = {"bottom": [0, -1.5, 0], "top": [0, ylen + 1.5, top], "mid": [0, ylen / 2, top / 2]}
    return S


def vehicle_interior(road=True, length=120, seed=5, **_):
    """A static car cabin pointing +Y, open windows, on an optional street.
    Seat spots sit on the cushions: use pills about 0.85 m tall."""
    S = street(length=length, seed=seed, parked=0) if road else Set()
    fz, shade = 0.35, 0.40                     # cabin floor height, cabin grey
    S.box("car_floor", (0, 0, fz - 0.05), (1.7, 3.0, 0.10), 0.30)
    for x, n in ((-0.38, "l"), (0.38, "r")):
        S.box(f"seat_{n}", (x, 0.15, fz + 0.16), (0.52, 0.52, 0.30), shade)
        S.box(f"seat_back_{n}", (x, -0.15, fz + 0.62), (0.52, 0.12, 0.66), shade)
        S.box(f"headrest_{n}", (x, -0.15, fz + 1.02), (0.22, 0.08, 0.14), shade)
    S.box("rear_bench", (0, -0.85, fz + 0.16), (1.4, 0.5, 0.30), shade)
    S.box("rear_back", (0, -1.14, fz + 0.60), (1.4, 0.12, 0.62), shade)
    S.box("dash", (0, 0.98, fz + 0.62), (1.62, 0.36, 0.30), 0.34)
    S.box("console", (0, 0.35, fz + 0.18), (0.20, 0.9, 0.34), 0.34)
    S.box("wheel", (-0.38, 0.72, fz + 0.72), (0.36, 0.06, 0.36), 0.28, shape="cyl")
    for sgn, n in ((-1, "l"), (1, "r")):
        S.box(f"door_{n}", (sgn * 0.83, -0.05, fz + 0.32), (0.08, 2.5, 0.64), 0.46)
        S.box(f"pillar_a_{n}", (sgn * 0.80, 1.12, fz + 0.95), (0.08, 0.08, 0.62), 0.46)
        S.box(f"pillar_b_{n}", (sgn * 0.83, -0.18, fz + 0.95), (0.08, 0.10, 0.62), 0.46)
        S.box(f"pillar_c_{n}", (sgn * 0.83, -1.22, fz + 0.95), (0.08, 0.14, 0.62), 0.46)
    S.box("roof", (0, -0.05, fz + 1.29), (1.74, 2.5, 0.06), 0.52, ("roof",))
    S.box("hood", (0, 1.85, fz + 0.30), (1.7, 1.4, 0.60), 0.48)
    S.box("trunk", (0, -1.75, fz + 0.30), (1.7, 1.0, 0.60), 0.48)
    S.box("underbody", (0, 0.05, 0.22), (1.6, 4.4, 0.16), 0.24)
    S.spots = {"driver": [-0.38, 0.15, fz + 0.31], "passenger": [0.38, 0.15, fz + 0.31],
               "rear_left": [-0.42, -0.85, fz + 0.31], "rear_right": [0.42, -0.85, fz + 0.31],
               "dash_cam": [0, 1.02, fz + 0.92], "back_seat_cam": [0, -0.95, fz + 1.02]}
    return S


KITS = {"ground": ground, "street": street, "corridor": corridor, "room": room, "hall": hall,
        "stairs": stairs, "vehicle_interior": vehicle_interior}


def build_place(place, extras=()):
    """place = {"kit": name, ...params}; extras = [{kit=..., at=[..]} | {box=[sx,sy,sz], at=[x,y,z]}]."""
    kit = place.get("kit", "ground")
    if kit not in KITS:
        raise ValueError(f"unknown kit '{kit}', have {sorted(KITS)}")
    S = KITS[kit](**{k: v for k, v in place.items() if k not in ("kit", "describe", "ref")})
    for i, e in enumerate(extras):
        if "kit" in e:
            sub = KITS[e["kit"]](**{k: v for k, v in e.items() if k not in ("kit", "at")}).shift(e.get("at", [0, 0, 0]))
            for s in sub.solids:
                s["name"] = f"x{i}_{s['name']}"
            S.solids += sub.solids; S.ramps += sub.ramps
            S.spots.update({f"{e.get('name', e['kit'])}.{k}": v for k, v in sub.spots.items()})
        else:
            size = e.get("box") or e.get("cyl")
            at = list(e.get("at", [0, 0, 0])) + [0.0]
            z = at[2] if len(e.get("at", [])) > 2 else 0.0
            S.box(e.get("name", f"extra{i}"), (at[0], at[1], z + size[2] / 2), size,
                  e.get("shade", G_FURN), e.get("tags", ()), e.get("yaw", 0.0), "cyl" if "cyl" in e else "box")
    return S


def ground_z(S, x, y):
    """Height of the walkable surface under (x, y)."""
    z = None
    for r in S.ramps:
        if r["x0"] <= x <= r["x1"] and r["y0"] <= y <= r["y1"]:
            u = (y - r["y0"]) / (r["y1"] - r["y0"])
            zz = r["z0"] + (r["z1"] - r["z0"]) * u
            z = zz if z is None else max(z, zz)
    if z is not None:
        return z
    for s in S.solids:
        if "floor" in s["tags"]:
            cx, cy, cz = s["c"]; sx, sy, sz = s["s"]
            if abs(x - cx) <= sx / 2 and abs(y - cy) <= sy / 2:
                top = cz + sz / 2
                z = top if z is None else max(z, top)
    return z if z is not None else 0.0
