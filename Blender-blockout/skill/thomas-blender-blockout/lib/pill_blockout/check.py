"""Motion check on a solved timeline. Pure Python.

Measures rotation rate, speed, jumps, clearance from geometry and stand-ins, and whether
each kept subject is inside the frame and unobstructed (by projection and a sight ray).
Numbers only: the contact sheet is still the real check.
"""
import math
from . import geom as g

ROT_WARN = 120.0        # deg/s outside whip pans
SPEED_WARN = 14.0       # m/s
ACCEL_WARN, BRAKE_WARN, LATERAL_WARN = 0.9, 1.4, 1.35   # g, generous: this is an action film
SPEED_WARN_DRONE = 45.0 # m/s, the top end of a real chase FPV (fpv and chase moves)
CLEAR_DESIGNED = 0.25   # m
IN_FRAME_WARN = 0.90
TINY = 0.06             # subject under 6 % of frame height


def _local(p, s):
    """Point in a solid's local frame (centre at origin, yaw removed)."""
    v = g.sub(p, s["c"])
    v = g.rot_z(v, -s.get("yaw", 0.0)) if s.get("yaw") else v
    if s.get("pitch"):                       # a pitched stand-in (a car on a ramp, a raised bridge leaf)
        r = math.radians(s["pitch"])
        v = (v[0], v[1] * math.cos(r) + v[2] * math.sin(r), -v[1] * math.sin(r) + v[2] * math.cos(r))
    return v


def box_distance(p, s):
    v = _local(p, s)
    dx = max(abs(v[0]) - s["s"][0] / 2, 0.0)
    dy = max(abs(v[1]) - s["s"][1] / 2, 0.0)
    dz = max(abs(v[2]) - s["s"][2] / 2, 0.0)
    if dx == 0 and dy == 0 and dz == 0:      # inside: negative penetration depth
        return -min(s["s"][0] / 2 - abs(v[0]), s["s"][1] / 2 - abs(v[1]), s["s"][2] / 2 - abs(v[2]))
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def ray_hits_box(a, b, s, pad=0.0):
    """Does the segment a -> b pass through the solid?"""
    o = _local(a, s)
    e = _local(b, s)
    d = g.sub(e, o)
    t0, t1 = 0.0, 1.0
    for k in range(3):
        h = s["s"][k] / 2 - pad
        if h <= 0:
            return False
        if abs(d[k]) < 1e-9:
            if abs(o[k]) > h:
                return False
            continue
        ta, tb = (-h - o[k]) / d[k], (h - o[k]) / d[k]
        if ta > tb: ta, tb = tb, ta
        t0, t1 = max(t0, ta), min(t1, tb)
        if t0 > t1:
            return False
    return True


def project(p, pos, right, up, fwd, hf, vf):
    v = g.sub(p, pos)
    z = g.dot(v, fwd)
    if z <= 1e-4:
        return None
    return (g.dot(v, right) / (z * math.tan(hf / 2)), g.dot(v, up) / (z * math.tan(vf / 2)), z)


def _cast_solid(c, i):
    """A stand-in as a clearance solid at frame index i."""
    p, h = c["pos"][i], c["head"][i]
    if c["kind"] == "pill":
        r = c["radius"]
        return {"c": [p[0], p[1], p[2] + c["height"] / 2], "s": [2 * r, 2 * r, c["height"]], "yaw": 0.0}
    sz = c.get("size") or [0.5, 0.5, 0.5]
    if c["kind"] == "sphere":
        sz = [sz[0]] * 3
    pitch = c["tilt"][i][0] if c.get("tilt") else 0.0
    if abs(pitch) > 0.5:                     # the body pitches about its base centre
        r, f = math.radians(pitch), g.compass_dir(h)
        up_y, up_z = -sz[2] / 2 * math.sin(r), sz[2] / 2 * math.cos(r)
        return {"c": [p[0] + f[0] * up_y, p[1] + f[1] * up_y, p[2] + up_z], "s": list(sz), "yaw": -h, "pitch": pitch}
    return {"c": [p[0], p[1], p[2] + sz[2] / 2], "s": list(sz), "yaw": -h}


def run(solved):
    fps, aspect = solved["fps"], solved["aspect"]
    solids = [s for s in solved["solids"] if "thin" not in s["tags"]]
    cast = {c["id"]: c for c in solved["cast"]}
    report, warnings = [], list(solved.get("warnings", []))
    for sh in solved["shots"]:
        cam, n = sh["cam"], len(sh["cam"]["pos"])
        rot = [0.0] + [g.angle_between(cam["fwd"][i - 1], cam["fwd"][i]) * fps + abs(cam["roll"][i] - cam["roll"][i - 1]) * fps
                       for i in range(1, n)]
        step = [0.0] + [g.dist(cam["pos"][i - 1], cam["pos"][i]) for i in range(1, n)]
        speed = [s * fps for s in step]
        med = sorted(step)[n // 2] if n else 0.0
        jumps = [sh["f0"] + i for i in range(1, n) if step[i] > 0.5 and step[i] > 6 * max(med, 0.02)]
        ride = sh.get("inside")                                      # the vehicle the camera is in
        clear, clear_at, below = 1e9, None, 0
        for i in range(n):
            p = cam["pos"][i]
            gi = sh["f0"] - 1 + i
            for s in solids:
                dd = box_distance(p, s)
                if dd < clear:
                    clear, clear_at = dd, (s["name"], sh["f0"] + i)
            for c in cast.values():
                if c["id"] == ride or (c.get("vis") and not c["vis"][gi]):
                    continue
                dd = box_distance(p, _cast_solid(c, gi))
                if dd < clear:
                    clear, clear_at = dd, (c["id"], sh["f0"] + i)
        subjects = {}
        for sid in sh.get("keep", []):
            ids = [sid] if isinstance(sid, str) else list(sid)
            for cid in ids:
                c = cast.get(cid)
                if not c:
                    continue
                inside = hidden = 0
                heights = []
                for i in range(n):
                    gi = sh["f0"] - 1 + i
                    hf, vf = g.fov(cam["focal"][i], sh["sensor"], aspect)
                    fwd, up = cam["fwd"][i], cam["up"][i]
                    right = g.cross(fwd, up)
                    b = c["pos"][gi]
                    frac = 0.93 if c["kind"] == "pill" else 0.5
                    eye = (b[0], b[1], b[2] + c["height"] * frac)
                    pe = project(eye, cam["pos"][i], right, up, fwd, hf, vf)
                    ok = pe is not None and abs(pe[0]) <= 1.0 and abs(pe[1]) <= 1.0
                    inside += ok
                    if pe:
                        pt = project((b[0], b[1], b[2] + c["height"]), cam["pos"][i], right, up, fwd, hf, vf)
                        pb = project(b, cam["pos"][i], right, up, fwd, hf, vf)
                        if pt and pb:
                            heights.append(abs(pt[1] - pb[1]) / 2)
                    if ok and any(ray_hits_box(cam["pos"][i], eye, s, 0.01) for s in solids):
                        hidden += 1
                subjects[cid] = {"in_frame": inside / n, "hidden": hidden / n,
                                 "frame_height": sum(heights) / len(heights) if heights else 0.0}
        limit = sh.get("clearance", CLEAR_DESIGNED)
        whip = any(m in ("whip_pan", "fpv", "chase", "pursue") for m in sh.get("moves", []))
        drone = any(m in ("fpv", "chase", "pursue") for m in sh.get("moves", []))
        r = {"shot": sh["index"], "name": sh["name"], "mode": sh["mode"], "frames": n,
             "rot_max": max(rot), "speed_max": max(speed), "speed_mean": sum(speed) / n,
             "travel": sum(step), "clearance": clear, "clearance_at": clear_at, "jumps": jumps,
             "focal": [min(cam["focal"]), max(cam["focal"])], "subjects": subjects}
        report.append(r)
        tag = f"shot {sh['index']} '{sh['name']}'"
        if not whip and max(rot) > ROT_WARN:
            warnings.append(f"{tag}: rotation peaks at {max(rot):.0f} deg/s (frame {sh['f0'] + rot.index(max(rot))})")
        if max(speed) > (SPEED_WARN_DRONE if drone else SPEED_WARN) and not ride:
            warnings.append(f"{tag}: camera speed peaks at {max(speed):.1f} m/s")
        if jumps:
            warnings.append(f"{tag}: position jumps inside the shot at frames {jumps[:4]}")
        if clear < limit:
            warnings.append(f"{tag}: only {clear:.2f} m clear of '{clear_at[0]}' at frame {clear_at[1]} (limit {limit} m)")
        for cid, s in subjects.items():
            if s["in_frame"] < IN_FRAME_WARN:
                warnings.append(f"{tag}: '{cid}' eye line is in frame only {s['in_frame'] * 100:.0f} % of the shot")
            if s["hidden"] > 0.2:
                warnings.append(f"{tag}: '{cid}' is hidden behind set geometry {s['hidden'] * 100:.0f} % of the shot")
            steep = sum(f[2] for f in cam["fwd"]) / n < -0.85        # top-down: height on screen means nothing
            if 0 < s["frame_height"] < TINY and not steep:
                warnings.append(f"{tag}: '{cid}' is tiny, {s['frame_height'] * 100:.0f} % of frame height")
    vehicles = solved.get("vehicles") or {}
    for cid, v in vehicles.items():
        if v.get("mode") == "fly":
            continue
        if v["accel_g"] > ACCEL_WARN:
            warnings.append(f"vehicle '{cid}': accelerates at {v['accel_g']:.2f} g, a road car manages about {ACCEL_WARN} g: give it more time or distance")
        if v["brake_g"] > BRAKE_WARN:
            warnings.append(f"vehicle '{cid}': brakes at {v['brake_g']:.2f} g, the limit is about {BRAKE_WARN} g: start braking earlier")
        if v["lateral_g"] > LATERAL_WARN:
            warnings.append(f"vehicle '{cid}': corners at {v['lateral_g']:.2f} g at {v['lateral_at']:.1f} s, tyres hold about 1 g: "
                            "slow down for the corner, open the line, or make it a drift")
        if v.get("effort", 0) > 1.3:
            warnings.append(f"vehicle '{cid}': between {v['effort_at'][0]} s and {v['effort_at'][1]} s it is driven at "
                            f"{v['effort']:.1f} times what a real car can do to hit its times: give that stretch more time, "
                            "shorten it, or drop a time from a key")
        for l in v.get("late", []):
            warnings.append(f"vehicle '{cid}': cannot reach its key at {l['at']} s, it arrives {l['by']} s late")
        for j in v["jumps"]:
            if abs(j["launch_angle"]) > 30:
                warnings.append(f"vehicle '{cid}': the jump at {j['t']} s needs a {j['launch_angle']:.0f} degree launch for "
                                f"{j['airtime']} s in the air: shorten the airtime or lengthen the jump")
    return {"shots": report, "warnings": warnings, "vehicles": vehicles}


def text(result):
    lines = []
    for r in result["shots"]:
        subj = ", ".join(f"{k} in frame {v['in_frame'] * 100:.0f} %, {v['frame_height'] * 100:.0f} % tall"
                         for k, v in r["subjects"].items())
        lines.append(f"shot {r['shot']} {r['name']} ({r['frames']} f): rot max {r['rot_max']:.0f} deg/s, "
                     f"speed max {r['speed_max']:.1f} m/s, travel {r['travel']:.1f} m, clear {r['clearance']:.2f} m, "
                     f"lens {r['focal'][0]:.0f} to {r['focal'][1]:.0f} mm" + (f"; {subj}" if subj else ""))
    for cid, v in (result.get("vehicles") or {}).items():
        jumps = "".join(f"; jump at {j['t']} s: {j['airtime']} s, {j['distance']} m, apex {j['apex']} m, lands at {abs(j['land_vz'])} m/s down"
                        for j in v["jumps"])
        lines.append(f"vehicle {cid}: effort {v.get('effort', 0)}, top {v['top_speed_kmh']} km/h, accel {v['accel_g']} g, brake {v['brake_g']} g, "
                     f"lateral {v['lateral_g']} g, slip up to {v['max_slip']} deg{jumps}")
        if v.get("untimed"):
            lines.append("  reaches its keys at: " + "  ".join(f"{i + 1}:{t}" for i, t in enumerate(v["key_times"])))
    lines += [f"WARNING {w}" for w in result["warnings"]] or ["no warnings"]
    return "\n".join(lines)
