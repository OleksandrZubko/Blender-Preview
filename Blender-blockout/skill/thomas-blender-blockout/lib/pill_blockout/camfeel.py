"""Camera feel: how the camera is carried. Pure Python.

A designed move gives the ideal camera. A feel makes it behave like the thing carrying it:
a spring between the ideal move and the real camera (a steady move is followed exactly, a
sudden start, stop or swerve lags a little and settles), plus the motion that support adds
by itself (hand sway and tremor, footsteps, a floating gimbal, road vibration).

    feel = "handheld"        # per shot or at the top level
    feel_amount = 1.0        # scales the added motion, not the springs

| feel            | carried by                 | what you see |
| tripod          | fluid head on sticks       | no travel, pans start and stop softly, dead steady |
| dolly           | track, slider, crane       | perfectly smooth travel, eased, no shake |
| gimbal          | stabiliser on foot         | floating, slow drift, corners rounded, faint step bob |
| handheld        | shoulder or hands          | breathing sway, small tremor, reacts a beat late and overshoots slightly, steps when walking |
| heavy_handheld  | run and gun                | big sway, jolts, late reframes, strong steps |
| car_mount       | rigged to a moving vehicle | rigid to the car, fine road vibration that grows with speed |
| fpv             | racing drone               | locked to its flight line, tiny prop buzz (banking comes from the fpv and chase moves) |
| drone           | stabilised aerial          | slow float, very smooth, no shake |
"""
import math
from . import geom as g
from .drive import spring

# pos_w / aim_w: spring stiffness in rad/s (0 = rigid), *_z: damping (below 1 overshoots).
# sway, tremor, vib: degrees. roll: degrees. pos: metres of drift. bob: metres per footstep.
FEELS = {
    "tripod":         dict(pos_w=0.0, aim_w=22.0, aim_z=1.0, sway=0.0, tremor=0.008, roll=0.0, pos=0.0, bob=0.0, vib=0.0, slow=1.0),
    "dolly":          dict(pos_w=0.0, aim_w=20.0, aim_z=1.0, sway=0.015, tremor=0.0, roll=0.0, pos=0.0, bob=0.0, vib=0.0, slow=1.0),
    "gimbal":         dict(pos_w=6.0, pos_z=1.0, aim_w=7.0, aim_z=1.0, sway=0.12, tremor=0.0, roll=0.08, pos=0.008, bob=0.004, vib=0.0, slow=0.4),
    "handheld":       dict(pos_w=9.0, pos_z=0.8, aim_w=14.0, aim_z=0.6, sway=0.35, tremor=0.05, roll=0.25, pos=0.012, bob=0.012, vib=0.03, slow=1.0),
    "heavy_handheld": dict(pos_w=7.5, pos_z=0.7, aim_w=11.0, aim_z=0.5, sway=0.8, tremor=0.12, roll=0.6, pos=0.025, bob=0.02, vib=0.06, slow=1.3),
    "car_mount":      dict(pos_w=0.0, aim_w=18.0, aim_z=0.9, sway=0.08, tremor=0.0, roll=0.1, pos=0.0, bob=0.0, vib=0.14, slow=1.0),
    "fpv":            dict(pos_w=0.0, aim_w=12.0, aim_z=0.8, sway=0.06, tremor=0.03, roll=0.15, pos=0.0, bob=0.0, vib=0.03, slow=1.0),
    "drone":          dict(pos_w=5.0, pos_z=1.0, aim_w=6.0, aim_z=1.0, sway=0.08, tremor=0.0, roll=0.05, pos=0.02, bob=0.0, vib=0.0, slow=0.3),
}
WORDS = {
    "tripod": "locked off on a tripod, pans start and stop softly",
    "dolly": "perfectly smooth dolly move, no shake",
    "gimbal": "floating stabilised gimbal move",
    "handheld": "handheld, natural breathing sway, the operator reacts a beat late",
    "heavy_handheld": "heavy run and gun handheld, jolts and late reframes",
    "car_mount": "camera rigged to the moving vehicle, fine road vibration",
    "fpv": "FPV racing drone, banking into turns",
    "drone": "smooth stabilised aerial drone",
}


def _band(seed, t, k, lo, hi, parts=5):
    """Band-limited noise around unit amplitude: a few sines spread between lo and hi Hz."""
    s = 0.0
    for i in range(parts):
        f = lo + (hi - lo) * ((i + 0.37 * ((seed * 7 + k * 3 + i) % 5) / 5.0) / parts)
        ph = (seed * 12.9898 + k * 78.233 + i * 37.719) % 6.2832
        s += math.sin(6.2832 * f * t + ph) / (1.0 + 0.35 * i)
    return s / 1.9


def apply(states, fps, feel, amount=1.0, seed=1, t0=0.0):
    if feel not in FEELS:
        raise ValueError(f"unknown camera feel '{feel}', have {sorted(FEELS)}")
    F, n = FEELS[feel], len(states)
    if n < 3:
        return states
    pos = [list(s["pos"]) for s in states]
    fwd = [list(g.norm(s["fwd"])) for s in states]
    steep = sum(abs(f[2]) for f in fwd) / n > 0.97            # top-down: leave the aim alone
    if F["pos_w"] > 0:
        cols = [spring([p[k] for p in pos], fps, F["pos_w"], F.get("pos_z", 1.0), True) for k in range(3)]
        pos = [[cols[0][i], cols[1][i], cols[2][i]] for i in range(n)]
    if F["aim_w"] > 0 and not steep:
        cols = [spring([f[k] for f in fwd], fps, F["aim_w"], F.get("aim_z", 1.0), True) for k in range(3)]
        fwd = [list(g.norm((cols[0][i], cols[1][i], cols[2][i]))) for i in range(n)]
    out = []
    for i, s in enumerate(states):
        t = t0 + i / fps
        a, b = pos[max(i - 1, 0)], pos[min(i + 1, n - 1)]
        speed = math.hypot(b[0] - a[0], b[1] - a[1]) * fps / max(min(i + 1, n - 1) - max(i - 1, 0), 1)
        walk = g.clamp((speed - 0.3) / 0.5, 0.0, 1.0) * g.clamp((4.5 - speed) / 2.0, 0.0, 1.0)
        ride = g.clamp(speed / 20.0, 0.0, 1.0)
        sl = F["slow"]
        yaw = amount * (F["sway"] * _band(seed, t, 1, 0.2 * sl, 1.1 * sl) + F["tremor"] * _band(seed, t, 2, 4.0, 9.0)
                        + F["vib"] * ride * _band(seed, t, 3, 7.0, 14.0))
        pit = amount * (0.8 * F["sway"] * _band(seed, t, 4, 0.25 * sl, 1.3 * sl) + F["tremor"] * _band(seed, t, 5, 4.0, 9.0)
                        + F["vib"] * ride * _band(seed, t, 6, 8.0, 15.0)
                        + 12.0 * F["bob"] * walk * math.sin(6.2832 * 1.9 * t))
        rol = amount * (F["roll"] * _band(seed, t, 7, 0.15 * sl, 0.9 * sl) + 8.0 * F["bob"] * walk * math.sin(6.2832 * 0.95 * t))
        right, up, f = g.basis(fwd[i], 0.0, s.get("up", (0, 0, 1)))
        f = g.rot_axis(f, up, yaw)
        f = g.rot_axis(f, right, pit)
        p = g.add(tuple(pos[i]), g.add(g.mul(right, amount * F["pos"] * _band(seed, t, 8, 0.2 * sl, 0.9 * sl)
                                             + amount * 0.5 * F["bob"] * walk * math.sin(6.2832 * 0.95 * t)),
                                       (0.0, 0.0, amount * (F["pos"] * _band(seed, t, 9, 0.2 * sl, 0.9 * sl)
                                                            + F["bob"] * walk * abs(math.sin(6.2832 * 0.95 * t))
                                                            + 0.02 * F["vib"] * ride * _band(seed, t, 10, 6.0, 12.0)))))
        ns = dict(s)
        ns["pos"], ns["fwd"], ns["roll"] = p, f, s.get("roll", 0.0) + rol
        out.append(ns)
    return out
