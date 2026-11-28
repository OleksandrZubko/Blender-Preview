"""Shot file -> solved timeline. Pure Python, no bpy.

Reads one TOML shot file, bakes every stand-in and every camera per frame, and returns a
plain dict that the Blender builder, the motion check, the plan drawing and the prompt
writer all share.

Conventions: metres, Z up, seconds. Compass headings: 0 = +Y (north), 90 = +X (east).
Frame 1 is t = 0. A shot covers frames [start, end) so cuts land on exact frames.
"""
import math
import random
import re
import tomllib
from . import geom as g
from . import kits
from . import vehicle
from . import drive as drivemod
from . import camfeel

PALETTE = {
    "red": (0.90, 0.07, 0.07), "orange": (1.00, 0.42, 0.00), "yellow": (1.00, 0.85, 0.00),
    "lime": (0.55, 0.90, 0.05), "green": (0.05, 0.62, 0.15), "cyan": (0.00, 0.78, 0.90),
    "blue": (0.05, 0.22, 0.90), "purple": (0.48, 0.12, 0.85), "magenta": (0.92, 0.05, 0.70),
    "pink": (1.00, 0.45, 0.65), "white": (0.95, 0.95, 0.95), "black": (0.03, 0.03, 0.03),
    "grey": (0.46, 0.46, 0.46),     # set pieces that move (set_piece = true), never a pill
}
PILL_COLOURS = [k for k in PALETTE if k not in ("black", "white", "grey")]   # a pill is one of these plus black stripes
SIZES = {  # visible frame height as a multiple of the subject's height
    "extreme_wide": 5.0, "wide": 2.4, "full": 1.3, "medium_wide": 0.85, "medium": 0.58,
    "medium_close": 0.40, "close": 0.27, "extreme_close": 0.14,
}
HEIGHTS = {"ground": 0.12, "low": 0.40, "knee": 0.50, "waist": 1.0, "chest": 1.3,
           "high": 2.8, "overhead": 5.0}
EYE = 0.93            # eye line as a fraction of height
PILL_RADIUS = 0.21


class ShotError(Exception):
    pass


# ====================================================================== loading
def load(path):
    with open(path, "rb") as f:
        d = tomllib.load(f)
    d.setdefault("name", str(path).rsplit("/", 1)[-1].rsplit(".", 1)[0])
    d.setdefault("fps", 24)
    d.setdefault("aspect", "16:9")
    d.setdefault("sensor", "full_frame")
    d.setdefault("place", {"kit": "ground"})
    d.setdefault("set", [])
    d.setdefault("cast", [])
    if not d.get("shots"):
        raise ShotError("shot file has no [[shots]]")
    if d["sensor"] not in g.SENSORS:
        raise ShotError(f"unknown sensor '{d['sensor']}', have {sorted(g.SENSORS)}")
    _expand_crowds(d)
    ids = set()
    pill_colours = {}
    group_colour = {}
    for c in d["cast"]:
        if "id" not in c:
            raise ShotError("every [[cast]] entry needs an id")
        if c["id"] in ids:
            raise ShotError(f"duplicate cast id '{c['id']}'")
        ids.add(c["id"])
        c.setdefault("kind", "pill")
        c["_height_given"] = "height" in c
        if c["kind"] == "pill":
            # House rule: every pill is ONE colour with black stripes.
            # Write `color = "red"`. An old `colors = [a, b]` pair keeps its first real colour.
            given = [c["color"]] if c.get("color") else list(c.get("colors") or ["red"])
            for col in given:
                if col not in PALETTE:
                    raise ShotError(f"cast '{c['id']}': unknown colour '{col}', have {sorted(PILL_COLOURS)}")
            base = next((x for x in given if x not in ("black", "white")), None)
            if base is None:
                raise ShotError(f"cast '{c['id']}': a pill needs one colour from {sorted(PILL_COLOURS)} "
                                "(black is the stripe, white is the eye dot)")
            # Main characters each own a colour. Several of one kind (cops, a crowd) share one:
            # give them the same `group`.
            grp = c.get("group")
            owner = pill_colours.get(base)
            me = c.get("same_as") or c["id"]          # same_as = "man": a second stand-in for the same person
            if owner is not None and owner != me and not (grp and owner == ("group", grp)):
                who = f"the group '{owner[1]}'" if isinstance(owner, tuple) else f"'{owner}'"
                raise ShotError(f"cast '{c['id']}': pill colour '{base}' is already used by {who}, "
                                f"free colours: {sorted(set(PILL_COLOURS) - set(pill_colours))}. "
                                "Extras of one kind can share a colour: give them the same `group`.")
            if grp and group_colour.setdefault(grp, base) != base:
                raise ShotError(f"cast '{c['id']}': group '{grp}' is {group_colour[grp]}, one colour per group")
            pill_colours[base] = ("group", grp) if grp else me
            c.pop("color", None)
            c["colors"] = [base, "black"]
            c.setdefault("height", 1.75)
        else:
            if c.get("set_piece"):            # moving set (a bridge leaf, a door): grey like the set
                c["color"] = "grey"
            c.setdefault("color", "yellow")
            if c["color"] not in PALETTE:
                raise ShotError(f"cast '{c['id']}': unknown colour '{c['color']}', have {sorted(PALETTE)}")
    by_id = {c["id"]: c for c in d["cast"]}
    for c in d["cast"]:                       # vehicles: an open cabin with seats unless told otherwise
        if c["kind"] == "vehicle":
            c.setdefault("size", [1.9, 4.6, 1.4])
            c.setdefault("style", "car")
            c.setdefault("cabin", not c.get("open", False))
            try:
                c["_layout"] = vehicle.layout(c["size"], c["style"], c.get("open", False), c["cabin"],
                                             c.get("convertible", False) or c.get("roof", True) is False)   # roof = false: same as convertible
            except ValueError as e:
                raise ShotError(f"cast '{c['id']}': {e}")
    for c in d["cast"]:                       # attach = {to = "car", seat = "driver"}: sit on that seat
        a = c.get("attach")
        if a and "seat" in a:
            par = by_id.get(a.get("to"))
            if not par or par["kind"] != "vehicle":
                raise ShotError(f"cast '{c['id']}': seat needs `to` = a vehicle id")
            seats = par["_layout"]["seats"]
            if a["seat"] not in seats:
                raise ShotError(f"cast '{c['id']}': '{par['id']}' has no seat '{a['seat']}', it has {sorted(seats)} "
                                "(a vehicle with open = true or cabin = false has no seats)")
            a["offset"] = list(seats[a["seat"]])
            if c["kind"] == "pill" and not c["_height_given"]:
                c["height"] = par["_layout"]["seated"]
    prev_end = 0.0
    for i, s in enumerate(d["shots"]):
        s.setdefault("name", f"shot {i + 1}")
        s.setdefault("start", prev_end)
        if "end" not in s:
            raise ShotError(f"shot '{s['name']}' needs an end time")
        if abs(s["start"] - prev_end) > 1e-6:
            raise ShotError(f"shot '{s['name']}' starts at {s['start']} but the previous shot ends at {prev_end}")
        if s["end"] <= s["start"]:
            raise ShotError(f"shot '{s['name']}' ends before it starts")
        if s.setdefault("mode", "designed") != "designed":
            raise ShotError(f"shot '{s['name']}': mode '{s['mode']}' is not supported, every camera is a designed camera")
        s.setdefault("lens", d.get("lens", 35))
        s.setdefault("sensor", d["sensor"])
        if s["sensor"] not in g.SENSORS:
            raise ShotError(f"shot '{s['name']}': unknown sensor '{s['sensor']}'")
        prev_end = s["end"]
    d["duration"] = prev_end
    return d


def _expand_crowds(d):
    """[[crowd]] -> pills that share one group and colour. Everyone is moving from frame 1,
    at their own pace and with their own pauses, so the group never reads as choreography.
    scatter = {t, from = [x, y], radius, speed}: those near the point run from it, each a beat apart."""
    dur = max((s.get("end", 0.0) for s in d.get("shots", [])), default=10.0)
    for cr in d.get("crowd", []):
        cid = cr.get("id", "crowd")
        rnd = random.Random(cr.get("seed", 1))
        x0, y0, x1, y1 = cr["area"]
        sc = cr.get("scatter")
        clr = cr.get("clear")                     # {from, to, t = [t0, t1], radius}: a car sweeps this line
        for i in range(int(cr.get("count", 8))):
            x, y, t = rnd.uniform(x0, x1), rnd.uniform(y0, y1), 0.0
            keys = [{"t": 0.0, "at": [round(x, 2), round(y, 2)]}]
            t_run = (sc["t"] + rnd.uniform(0.0, 0.45)) if sc else None
            while t < dur:
                step, pace = rnd.uniform(1.5, 4.5), rnd.uniform(0.8, 1.5)
                ang = rnd.uniform(0, 6.2832)
                nx = g.clamp(x + step * math.cos(ang), x0, x1); ny = g.clamp(y + step * math.sin(ang), y0, y1)
                nt = t + math.hypot(nx - x, ny - y) / pace + 0.05
                if t_run is not None and nt >= t_run:
                    fx, fy = sc["from"]
                    u = (t_run - t) / max(nt - t, 1e-6)
                    x, y = x + (nx - x) * u, y + (ny - y) * u
                    keys.append({"t": round(t_run, 2), "at": [round(x, 2), round(y, 2)]})
                    dist = math.hypot(x - fx, y - fy)
                    if dist < sc.get("radius", 8.0):
                        away = (x - fx, y - fy) if dist > 0.2 else (rnd.uniform(-1, 1), rnd.uniform(-1, 1))
                        L = math.hypot(*away) or 1.0
                        run = sc.get("radius", 8.0) - dist + rnd.uniform(3.0, 6.0)
                        x, y = x + away[0] / L * run, y + away[1] / L * run
                        t = t_run + run / (sc.get("speed", 4.5) * rnd.uniform(0.8, 1.15))
                        keys.append({"t": round(t, 2), "at": [round(x, 2), round(y, 2)]})
                    else:
                        t = t_run
                    t_run = None
                    continue
                if clr:
                    (ax, ay), (bx, by), (ta, tb), rad = clr["from"], clr["to"], clr["t"], clr.get("radius", 3.0)
                    LL = (bx - ax) ** 2 + (by - ay) ** 2
                    u = g.clamp(((nx - ax) * (bx - ax) + (ny - ay) * (by - ay)) / LL, 0.0, 1.0)
                    px, py = ax + (bx - ax) * u, ay + (by - ay) * u
                    hit = ta + (tb - ta) * u
                    dd = math.hypot(nx - px, ny - py)
                    if dd < rad and nt > hit - 2.2 and t < hit + 0.3:      # in the way when it comes: get clear
                        go = max(min(hit - rnd.uniform(0.5, 1.1), max(t, hit - 1.6)), t)
                        if go > t + 0.05:
                            keys.append({"t": round(go, 2), "at": [round(x, 2), round(y, 2)]})
                        ox, oy = (x - px, y - py) if math.hypot(x - px, y - py) > 0.3 else (-(by - ay), bx - ax)
                        if rnd.random() < 0.5 and math.hypot(x - px, y - py) <= 0.3: ox, oy = -ox, -oy
                        LO = math.hypot(ox, oy) or 1.0
                        far = rad + rnd.uniform(1.2, 2.6)
                        cx, cy = px, py
                        if math.hypot(x - px, y - py) <= rad:
                            ux = g.clamp(((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / LL, 0.0, 1.0)
                            cx, cy = ax + (bx - ax) * ux, ay + (by - ay) * ux
                        x, y = cx + ox / LO * far, cy + oy / LO * far
                        t = max(go, t) + rnd.uniform(0.5, 0.8)
                        keys.append({"t": round(t, 2), "at": [round(x, 2), round(y, 2)]})
                        t = max(t, hit + rnd.uniform(1.5, 3.0))
                        keys.append({"t": round(t, 2), "at": [round(x, 2), round(y, 2)]})
                        continue
                x, y, t = nx, ny, nt
                keys.append({"t": round(t, 2), "at": [round(x, 2), round(y, 2)]})
                if rnd.random() < 0.45:                              # an irregular pause
                    t += rnd.uniform(0.4, 1.8)
                    keys.append({"t": round(t, 2), "at": [round(x, 2), round(y, 2)]})
            d["cast"].append({"id": f"{cid}_{i + 1}", "group": cr.get("group", cid), "color": cr.get("color", "pink"),
                              "height": round(rnd.uniform(1.58, 1.88), 2), "role": cr.get("role", ""), "path": keys})


# ====================================================================== paths
def _hermite(p0, p1, m0, m1, u):
    u2, u3 = u * u, u * u * u
    a, b, c, e = 2 * u3 - 3 * u2 + 1, u3 - 2 * u2 + u, -2 * u3 + 3 * u2, u3 - u2
    return tuple(a * p0[k] + b * m0[k] + c * p1[k] + e * m1[k] for k in range(3))


class Path:
    """Timed path through keys [(t, (x, y, z))]. Smooth velocity, natural stops at holds."""

    def __init__(self, keys, jumps=()):
        self.keys = sorted(keys, key=lambda k: k[0])
        self.jumps = set(jumps)          # indices where the position jumps (no travel)
        n = len(self.keys)
        self.vel = []
        for i in range(n):
            t, p = self.keys[i]
            left = None if i == 0 or i in self.jumps else self.keys[i - 1]
            right = None if i == n - 1 or (i + 1) in self.jumps else self.keys[i + 1]
            def still(a, b): return a is None or b is None or g.dist(a[1], b[1]) < 1e-4
            if left and right:
                if still(left, self.keys[i]) or still(self.keys[i], right):
                    v = (0.0, 0.0, 0.0)
                else:
                    v = g.mul(g.sub(right[1], left[1]), 1.0 / max(right[0] - left[0], 1e-6))
            elif right:
                v = g.mul(g.sub(right[1], p), 1.0 / max(right[0] - t, 1e-6))
            elif left:
                v = g.mul(g.sub(p, left[1]), 1.0 / max(t - left[0], 1e-6))
            else:
                v = (0.0, 0.0, 0.0)
            self.vel.append(v)

    def at(self, t):
        K = self.keys
        if t <= K[0][0]:
            return K[0][1]
        if t >= K[-1][0]:
            return K[-1][1]
        for i in range(len(K) - 1):
            t0, p0 = K[i]; t1, p1 = K[i + 1]
            if t0 <= t < t1:
                if (i + 1) in self.jumps:
                    return p0
                dt = t1 - t0
                return _hermite(p0, p1, g.mul(self.vel[i], dt), g.mul(self.vel[i + 1], dt), (t - t0) / dt)
        return K[-1][1]


def spline_by_length(points, samples=400):
    """Catmull-Rom through points, returned as a function of 0..1 at constant speed."""
    P = [tuple(float(v) for v in p) for p in points]
    if len(P) == 1:
        return lambda u: P[0]
    ext = [g.sub(g.mul(P[0], 2), P[1])] + P + [g.sub(g.mul(P[-1], 2), P[-2])]
    def cr(i, u):
        p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]
        return tuple(0.5 * ((2 * p1[k]) + (-p0[k] + p2[k]) * u + (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * u * u
                            + (-p0[k] + 3 * p1[k] - 3 * p2[k] + p3[k]) * u ** 3) for k in range(3))
    segs = len(P) - 1
    pts = [cr(min(int(s / samples * segs), segs - 1), s / samples * segs - min(int(s / samples * segs), segs - 1))
           for s in range(samples + 1)]
    cum = [0.0]
    for a, b in zip(pts, pts[1:]):
        cum.append(cum[-1] + g.dist(a, b))
    total = cum[-1] or 1e-9
    def f(u):
        d = g.clamp(u, 0.0, 1.0) * total
        lo, hi = 0, samples
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if cum[mid] <= d: lo = mid
            else: hi = mid
        span = cum[hi] - cum[lo]
        return g.lerp3(pts[lo], pts[hi], (d - cum[lo]) / span if span > 1e-9 else 0.0)
    f.length = total
    return f


# ====================================================================== world (cast bake)
class World:
    def __init__(self, d):
        self.d = d
        self.fps = d["fps"]
        self.n = int(round(d["duration"] * self.fps))
        self.set = kits.build_place(d["place"], d["set"])
        self.cast = {c["id"]: c for c in d["cast"]}
        self.pos, self.head, self.vis = {}, {}, {}
        self.tilt, self.drive_report, self.key_times = {}, {}, {}
        free = [c for c in d["cast"] if "attach" not in c and "carry" not in c]
        self._faces = {}
        driven = set()
        for c in free:                    # positions first, so anyone can face anyone
            if c.get("hinge"):
                self._bake_hinge(c); driven.add(c["id"])
            elif self._bake_vehicle(c):
                driven.add(c["id"])
            else:
                self._bake_pos(c)
        for c in free:
            if c["id"] not in driven:
                self._bake_head(c)
        for c in free:                    # ride = {on = "ship"}: carried by it from the last key (or `from`) on
            ride = c.get("ride")
            if ride:
                cid, on = c["id"], ride["on"]
                if on not in self.pos:
                    raise ShotError(f"cast '{cid}' rides unknown '{on}'")
                f0 = int(g.clamp(round(self.when(ride.get("from", f"{cid}.{len(self.key_times[cid])}")) * self.fps), 0, self.n - 1))
                pos, base = list(self.pos[cid]), self.pos[on][f0]
                for i in range(f0 + 1, self.n):
                    dd = g.sub(self.pos[on][i], base)
                    pos[i] = (pos[f0][0] + dd[0], pos[f0][1] + dd[1], pos[f0][2] + dd[2])
                    self.head[cid][i] = self.head[cid][f0] + g.ang_diff(self.head[on][f0], self.head[on][i])
                self.pos[cid] = pos
        for c in d["cast"]:
            if "carry" in c:
                self._bake_carried(c)
        for c in d["cast"]:
            if "attach" in c:
                self._bake_attached(c)

    # ---- helpers
    def when(self, t):
        """A time: seconds, or "id.N" = the moment cast `id` reaches its Nth path key (1-based), with an
        optional offset: "getaway.7-0.4". The motion model decides when a vehicle reaches its keys, so
        everything that has to meet it is timed off it."""
        if not isinstance(t, str):
            return float(t)
        m = re.match(r"^\s*([A-Za-z_]\w*)\.(\d+)\s*(?:([+-])\s*([0-9.]+))?\s*$", t)
        if not m:
            raise ShotError(f"cannot read the time '{t}', use seconds or \"id.N+0.5\"")
        cid, k = m.group(1), int(m.group(2))
        if cid not in self.key_times:
            raise ShotError(f"time '{t}': '{cid}' has no path yet, define it earlier in the file than whatever is timed off it")
        if not 1 <= k <= len(self.key_times[cid]):
            raise ShotError(f"time '{t}': '{cid}' has {len(self.key_times[cid])} path keys")
        off = float(m.group(4)) * (-1 if m.group(3) == "-" else 1) if m.group(3) else 0.0
        return self.key_times[cid][k - 1] + off

    def spot(self, at, auto_z=True):
        """Resolve a spot name, [x, y] or [x, y, z] to a 3D point and whether z was automatic."""
        if isinstance(at, str):
            if at not in self.set.spots:
                raise ShotError(f"unknown spot '{at}', this place has {sorted(self.set.spots)}")
            return tuple(self.set.spots[at]), False
        if len(at) >= 3:
            return (float(at[0]), float(at[1]), float(at[2])), False
        return (float(at[0]), float(at[1]), kits.ground_z(self.set, at[0], at[1])), True

    def height(self, cid):
        c = self.cast[cid]
        if c["kind"] == "pill":
            return c["height"]
        return c.get("size", [0.5, 0.5, 0.5])[2] if c["kind"] != "sphere" else c.get("size", [0.4])[0]

    def _sample(self, arr, t):
        x = g.clamp(t * self.fps, 0.0, self.n - 1.0)
        i = min(int(x), self.n - 1)
        return arr[i], arr[min(i + 1, self.n - 1)], x - i

    def base(self, cid, t):
        a, b, u = self._sample(self.pos[cid], t)
        return g.lerp3(a, b, u) if u > 1e-9 else a

    def heading(self, cid, t):
        a, b, u = self._sample(self.head[cid], t)
        return (a + g.ang_diff(a, b) * u) % 360

    def eye(self, cid, t):
        b = self.base(cid, t)
        frac = EYE if self.cast[cid]["kind"] == "pill" else 0.5
        return (b[0], b[1], b[2] + self.height(cid) * frac)

    def point(self, ref, t, frac=None):
        """A cast id, a list of ids (centroid) or an [x, y, z] point -> world point at time t."""
        if isinstance(ref, str):
            if ref not in self.cast:
                raise ShotError(f"unknown cast id '{ref}'")
            b = self.base(ref, t)
            return (b[0], b[1], b[2] + (self.height(ref) * frac if frac is not None else 0.0))
        if ref and isinstance(ref[0], str):
            pts = [self.point(r, t, frac) for r in ref]
            return tuple(sum(p[k] for p in pts) / len(pts) for k in range(3))
        return (float(ref[0]), float(ref[1]), float(ref[2]) if len(ref) > 2 else 0.0)

    def subj_height(self, ref):
        if isinstance(ref, str):
            return self.height(ref)
        if ref and isinstance(ref[0], str):
            return sum(self.height(r) for r in ref) / len(ref)
        return 1.75

    def subj_heading(self, ref, t):
        if isinstance(ref, str):
            return self.heading(ref, t)
        if ref and isinstance(ref[0], str):
            return self.heading(ref[0], t)
        return 0.0

    # ---- bake one cast member
    def _bake_vehicle(self, c):
        """A vehicle with a path moves through the motion model (drive.py): smooth speed, a body
        that follows its wheelbase, slip and drifts, weight transfer, ballistic jumps.
        `motion = "keys"` keeps the plain key slide, `motion = "fly"` is for aircraft."""
        mode = c.get("motion", "drive")
        if c["kind"] != "vehicle" or not c.get("path") or mode == "keys":
            return False
        if any(k.get("jump") or not (k.get("face") is None or isinstance(k.get("face"), (int, float))) for k in c["path"]):
            if any("t" not in k for k in c["path"]):
                raise ShotError(f"cast '{c['id']}': keys without a time need the motion model, which does not take "
                                "`jump` or a `face` that follows someone")
            return False
        keys = []
        for k in c["path"]:
            p, auto = self.spot(k["at"])
            keys.append({"t": self.when(k["t"]) if "t" in k else None, "p": p, "zgiven": not auto, "face": k.get("face"),
                         "drift": k.get("drift"), "air": k.get("air", False), "v": k.get("v"), "wait": k.get("wait", 0.0),
                         "crash": k.get("crash", False), "after": k.get("after"), "slide": k.get("slide", False), "roll": k.get("roll"),
                         **({"drift_side": k["drift_side"]} if "drift_side" in k else {})})
        timed = [k["t"] for k in keys if k["t"] is not None]
        if any(b <= a for a, b in zip(timed, timed[1:])) and len(set(timed)) != len(timed) - sum(
                1 for a, b in zip(timed, timed[1:]) if b == a):
            raise ShotError(f"cast '{c['id']}': the times on its path must increase along the route")
        res = drivemod.drive(keys, self.fps, self.n, lambda x, y: kits.ground_z(self.set, x, y),
                             length=c.get("size", [1.9, 4.6, 1.4])[1], mode=mode,
                             style=c.get("style", "car"), pace=float(c.get("pace", 0.7)), top=c.get("top"),
                             perf=c.get("perf"))
        if res is None:
            return False
        cid = c["id"]
        pos, head, tilt, rep = res
        rep["untimed"] = any(k["t"] is None for k in keys) or any(isinstance(k.get("t"), str) for k in c["path"])
        self.pos[cid], self.head[cid], self.tilt[cid], self.drive_report[cid] = pos, head, tilt, rep
        self.key_times[cid] = rep["key_times"]
        self.vis[cid] = self._visibility(c)
        return True

    def _bake_hinge(self, c):
        """A box that swings about one edge (a bascule bridge leaf, a gate, a ramp).
        hinge = {at = [x, y, z], face = compass, pitch = [{t, deg}, ...]}: `at` is the middle of the hinge
        edge on the top surface, the box extends from it toward `face`, and `deg` lifts the far end
        (eased between keys, `t` takes "id.N" times). Its pitch is in the body tilt like a car's."""
        cid, n, fps = c["id"], self.n, self.fps
        h = c["hinge"]
        sx, sy, sz = (float(v) for v in c.get("size", [8.0, 20.0, 1.0]))
        H = tuple(float(v) for v in (list(h["at"]) + [0.0])[:3])
        head = float(h.get("face", 0.0))
        keys = sorted(((self.when(k.get("t", 0.0)), float(k.get("deg", 0.0))) for k in h.get("pitch", [{"t": 0.0}])))
        fwd, P, T = g.compass_dir(head), [], []
        for i in range(n):
            t = i / fps
            th = keys[0][1]
            for (ta, da), (tb, db) in zip(keys, keys[1:]):
                if ta <= t < tb:
                    u = (t - ta) / max(tb - ta, 1e-6); th = da + (db - da) * u * u * (3 - 2 * u); break
                if t >= tb:
                    th = db
            r = math.radians(th)
            vy, vz = -sy / 2 * math.cos(r) - sz * math.sin(r), -sy / 2 * math.sin(r) + sz * math.cos(r)
            P.append((H[0] - fwd[0] * vy, H[1] - fwd[1] * vy, H[2] - vz))
            T.append((th, 0.0))
        self.pos[cid], self.head[cid], self.tilt[cid] = P, [head] * n, T
        self.key_times[cid] = [k[0] for k in keys]
        self.vis[cid] = self._visibility(c)

    def surface_z(self, cid, x, y, t):
        """Height of the top of a hinged box at (x, y) at time t (None when off it)."""
        h = self.cast[cid]["hinge"]
        th = self.tilt[cid][int(g.clamp(round(t * self.fps), 0, self.n - 1))][0]
        H = (list(h["at"]) + [0.0])[:3]
        f = g.compass_dir(float(h.get("face", 0.0)))
        along = (x - H[0]) * f[0] + (y - H[1]) * f[1]
        L = float(self.cast[cid].get("size", [8.0, 20.0, 1.0])[1])
        if not 0.0 <= along <= L * math.cos(math.radians(th)):
            return None
        return float(H[2]) + along * math.tan(math.radians(th))

    def _bake_attached(self, c):
        cid, n, fps = c["id"], self.n, self.fps
        if True:
            a = c["attach"]
            par = a["to"]
            if par not in self.pos:
                raise ShotError(f"cast '{cid}' attaches to unknown or later-attached '{par}'")
            off = list(a.get("offset", [0, 0, 0])) + [0, 0, 0]
            fk = a.get("face", 0.0)
            if isinstance(fk, list):                  # face = [{t, deg}]: turns in the seat over time (eased)
                fk = sorted(((self.when(k["t"]), float(k["deg"])) for k in fk), key=lambda k: k[0])

            def eased(keys, field):                   # rise = [{t, z}], lean = [{t, deg}]: eased between keys
                if not keys:
                    return None
                ks = sorted(((self.when(k["t"]), float(k[field])) for k in keys), key=lambda k: k[0])
                out = []
                for i in range(n):
                    t_ = i / fps
                    j = max((q for q, k in enumerate(ks) if k[0] <= t_), default=0)
                    if t_ <= ks[0][0] or j >= len(ks) - 1:
                        out.append(ks[0][1] if t_ <= ks[0][0] else ks[-1][1])
                    else:
                        u = (t_ - ks[j][0]) / max(ks[j + 1][0] - ks[j][0], 1e-6)
                        out.append(ks[j][1] + (ks[j + 1][1] - ks[j][1]) * u * u * (3 - 2 * u))
                return out
            rise = eased(a.get("rise"), "z")          # metres up out of the seat (standing up in an open car)
            lean = eased(a.get("lean"), "deg")        # degrees toward the way the pill faces (+) or away (-)
            slide = eased(a.get("slide"), "y")        # metres forward (+) along the vehicle, e.g. off the seat back
            slide_out = eased(a.get("slide_out"), "x")  # metres toward the vehicle's right (+) or left (-)
            lean_out = eased(a.get("lean_out"), "deg")  # degrees toward the vehicle's right (+), e.g. out over the door
            tilt = self.tilt.get(par)
            P, H = [], []
            for i in range(n):
                pp, ph = self.pos[par][i], self.head[par][i]
                r, f = g.compass_dir(ph + 90), g.compass_dir(ph)
                ox, oy, oz = off[0] + (slide_out[i] if slide_out else 0.0), off[1] + (slide[i] if slide else 0.0), off[2]
                if tilt:                                  # ride the parent's pitch and roll
                    pr, rr = math.radians(tilt[i][0]), math.radians(tilt[i][1])
                    oy, oz = oy * math.cos(pr) - oz * math.sin(pr), oy * math.sin(pr) + oz * math.cos(pr)
                    ox, oz = ox * math.cos(rr) + oz * math.sin(rr), -ox * math.sin(rr) + oz * math.cos(rr)
                P.append((pp[0] + r[0] * ox + f[0] * oy, pp[1] + r[1] * ox + f[1] * oy, pp[2] + oz + (rise[i] if rise else 0.0)))
                if isinstance(fk, list):
                    t_ = i / fps
                    j = max((q for q, k in enumerate(fk) if k[0] <= t_), default=0)
                    if t_ <= fk[0][0] or j >= len(fk) - 1:
                        rel = fk[0][1] if t_ <= fk[0][0] else fk[-1][1]
                    else:
                        u = (t_ - fk[j][0]) / max(fk[j + 1][0] - fk[j][0], 1e-6)
                        rel = fk[j][1] + (fk[j + 1][1] - fk[j][1]) * u * u * (3 - 2 * u)
                else:
                    rel = float(fk)
                H.append((ph + rel) % 360)
            sway = float(a.get("sway", 0.0))          # sway = 1.0: a live body in a moving seat (small turns, rocks and bobs)
            if sway:
                seed = sum(ord(ch) for ch in cid) % 97
                for i in range(n):
                    t_ = i / fps
                    H[i] = (H[i] + sway * 5.0 * _noise(seed, t_ * 1.3, 1)) % 360
                    P[i] = (P[i][0], P[i][1], P[i][2] + sway * 0.015 * _noise(seed, t_ * 2.2, 4))
            self.pos[cid], self.head[cid] = P, H
            react = float(a.get("react", 0.0))        # react = 1.0: the body leans against the vehicle's g forces
            if react:
                pp = self.pos[par]
                def sm(v, sig):
                    k = max(1, int(sig * fps)); w = [math.exp(-0.5 * (j / (k / 1.5)) ** 2) for j in range(-k, k + 1)]
                    return [sum(v[min(max(i + j, 0), n - 1)] * w[j + k] for j in range(-k, k + 1)) / sum(w) for i in range(n)]
                ax = sm([(pp[min(i + 1, n - 1)][0] - 2 * pp[i][0] + pp[max(i - 1, 0)][0]) * fps * fps for i in range(n)], 0.12)
                ay = sm([(pp[min(i + 1, n - 1)][1] - 2 * pp[i][1] + pp[max(i - 1, 0)][1]) * fps * fps for i in range(n)], 0.12)
                lr, lf = [], []
                for i in range(n):
                    hr = math.radians(self.head[par][i])
                    a_f = ax[i] * math.sin(hr) + ay[i] * math.cos(hr)
                    a_r = ax[i] * math.cos(hr) - ay[i] * math.sin(hr)
                    lr.append(g.clamp(-10.0 * react * a_r / 9.81, -14.0, 14.0))   # thrown to the outside of a turn
                    lf.append(g.clamp(-8.0 * react * a_f / 9.81, -12.0, 12.0))   # pushed back under power, forward under braking
                lr, lf = sm(lr, 0.18), sm(lf, 0.18)                               # the body lags the car a little
                base_r = tilt or [(0.0, 0.0)] * n
                T = []
                for i in range(n):
                    rel = (H[i] - self.head[par][i]) % 360.0
                    pr, pf = math.radians(90.0 - rel), math.radians(-rel)
                    along = lr[i] * math.cos(pr) + lf[i] * math.cos(pf)
                    side = lr[i] * math.sin(pr) + lf[i] * math.sin(pf)
                    T.append((base_r[i][0] - along, base_r[i][1] + side))
                tilt = T
            if sway:
                base_s = tilt or [(0.0, 0.0)] * n
                tilt = [(base_s[i][0] + sway * 2.5 * _noise(seed, i / fps * 1.1, 2),
                         base_s[i][1] + sway * 3.0 * _noise(seed, i / fps * 0.9, 3)) for i in range(n)]
            if lean or lean_out:                      # pitch is nose up, so leaning toward the facing is negative
                base_t = tilt or [(0.0, 0.0)] * n
                T = []
                for i in range(n):
                    pt, rl = base_t[i][0] - (lean[i] if lean else 0.0), base_t[i][1]
                    if lean_out:                      # the vehicle's right seen from the pill: 90 - (pill heading - vehicle heading)
                        phi = math.radians(90.0 - ((H[i] - self.head[par][i]) % 360.0))
                        pt -= lean_out[i] * math.cos(phi)
                        rl += lean_out[i] * math.sin(phi)
                    T.append((pt, rl))
                self.tilt[cid] = T
            elif tilt:
                self.tilt[cid] = tilt
            self.vis[cid] = self._visibility(c)

    def _bake_carried(self, c):
        """A prop that is carried for some time windows and follows its own path keys between them.
        carry = [{who = "kai", t = [0, 9.5], offset = [right, forward, up]}, ...]"""
        cid, n, fps = c["id"], self.n, self.fps
        wins = sorted(c["carry"], key=lambda w: w["t"][0])
        for w in wins:
            if w["who"] not in self.head:
                raise ShotError(f"cast '{cid}' is carried by unknown '{w['who']}'")
        def held(w, t):
            off = list(w.get("offset", [0.32, 0.05, 0.9])) + [0, 0, 0]
            pp, ph = self.base(w["who"], t), self.heading(w["who"], t)
            r, f = g.compass_dir(ph + 90), g.compass_dir(ph)
            return ((pp[0] + r[0] * off[0] + f[0] * off[1], pp[1] + r[1] * off[0] + f[1] * off[1], pp[2] + off[2]),
                    (ph + float(w.get("face", 0.0))) % 360)
        keys = [(float(k["t"]), self.spot(k["at"])[0]) for k in c.get("path", [])]
        for w in wins:
            keys += [(float(t), held(w, t)[0]) for t in w["t"]]
        path = Path(keys)
        P, H, cur = [], [], None
        for i in range(n):
            t = i / fps
            w = next((w for w in wins if w["t"][0] <= t <= w["t"][1]), None)
            if w:
                p, cur = held(w, t)
            else:
                p = path.at(t)
                cur = cur if cur is not None else float(c.get("face", 0.0))
            P.append(p); H.append(cur)
        self.pos[cid], self.head[cid] = P, H
        self.vis[cid] = self._visibility(c)

    def _bake_pos(self, c):
        cid, n, fps = c["id"], self.n, self.fps
        keys_in = c.get("path") or [{"t": 0.0, "at": c.get("at", [0, 0]), "face": c.get("face")}]
        keys, jumps, faces, auto = [], [], [], True
        for i, k in enumerate(keys_in):
            p, az = self.spot(k["at"])
            auto = auto and az
            kt = self.when(k.get("t", 0.0))
            keys.append((kt, p))
            if k.get("jump"):
                jumps.append(i)
            faces.append((kt, k.get("face")))
        self.key_times[cid] = [k[0] for k in keys]
        path = Path(keys, jumps)
        P = []
        zs = None
        for i in range(n):
            p = path.at(i / fps)
            if auto:
                z = kits.ground_z(self.set, p[0], p[1])
                zs = z if zs is None or abs(z - zs) > 1.0 else zs + (z - zs) * min(1.0, 14.0 / fps)
                p = (p[0], p[1], zs)
            P.append(p)
        self.pos[cid] = P
        self._faces[cid] = faces

    def _bake_head(self, c):
        """Heading: along travel, or the key's `face` until the next key."""
        cid, n, fps = c["id"], self.n, self.fps
        P, faces = self.pos[cid], self._faces[cid]
        turn = float(c.get("turn_rate", 220.0)) / fps
        jumps = {int(round(float(k["t"]) * fps)) for k in (c.get("path") or []) if isinstance(k, dict) and k.get("jump") and "t" in k}
        H, cur = [], None
        for i in range(n):
            t = i / fps
            want = None
            f = None
            for ft, fv in faces:
                if ft <= t + 1e-9:
                    f = fv
            if f is not None and f != "path":
                if isinstance(f, (int, float)):
                    want = float(f)
                else:
                    tp = self.point(f, t) if not isinstance(f, str) or f in self.pos else None
                    if tp is None:
                        raise ShotError(f"cast '{cid}' faces unknown '{f}' (attached items cannot be faced)")
                    dv = g.sub(tp, P[i])
                    if math.hypot(dv[0], dv[1]) > 0.05:
                        want = g.compass_of(dv)
            else:
                j = min(i + 1, n - 1); h = max(i - 1, 0)
                dv = g.sub(P[j], P[h])
                if math.hypot(dv[0], dv[1]) * fps / max(j - h, 1) > 0.08:
                    want = g.compass_of(dv)
            if cur is None:
                cur = want if want is not None else self._first_heading(P, faces)
            elif want is not None and i in jumps:
                cur = want % 360                       # a jump cut carries its new heading with it, no turning into it
            elif want is not None:
                dlt = g.ang_diff(cur, want)
                cur = (cur + g.clamp(dlt * 0.25, -turn, turn)) % 360
            H.append(cur)
        self.head[cid] = H
        self.vis[cid] = self._visibility(c)

    def _first_heading(self, P, faces):
        for i in range(1, len(P)):
            dv = g.sub(P[i], P[0])
            if math.hypot(dv[0], dv[1]) > 0.05:
                return g.compass_of(dv)
        return 180.0     # default: face south, toward a camera placed in front

    def _visibility(self, c):
        a, b = self.when(c.get("enter", -1e9)), self.when(c.get("exit", 1e9))
        gone = [(float(h[0]), float(h[1])) for h in c.get("hide", [])]   # extra windows [[from, to], ...]
        return [a <= i / self.fps < b and not any(h0 <= i / self.fps < h1 for h0, h1 in gone)
                for i in range(self.n)]


# ====================================================================== camera framing
class Ctx:
    def __init__(self, W, d, shot):
        self.W, self.d, self.shot = W, d, shot
        self.aspect, self.sensor = d["aspect"], shot["sensor"]
        self.subject = shot.get("subject") or next((c["id"] for c in d["cast"] if c["kind"] == "pill"), None)

    def fov(self, focal):
        return g.fov(focal, self.sensor, self.aspect)

    def cam_height(self, h, subject):
        H = self.W.subj_height(subject)
        if h is None or h == "eye":
            return H * EYE
        if isinstance(h, str):
            if h not in HEIGHTS:
                raise ShotError(f"unknown camera height '{h}', use a number or one of {['eye'] + sorted(HEIGHTS)}")
            return HEIGHTS[h]
        return float(h)

    def frame_params(self, spec, t, focal, base=None):
        """Resolve a framing spec to polar rig parameters around its subject."""
        P = dict(base) if base else {}
        subject = spec.get("subject", P.get("subject", self.subject))
        if subject is None:
            raise ShotError(f"shot '{self.shot['name']}': a framing needs a subject")
        H = self.W.subj_height(subject)
        P["subject"] = subject
        if "size" in spec or "dist" not in P:
            size = spec.get("size", "medium")
            if isinstance(size, str):
                if size not in SIZES:
                    raise ShotError(f"unknown shot size '{size}', have {list(SIZES)}")
                V = SIZES[size] * H
            else:
                V = float(size)            # a number = visible frame height in metres
            hf, vf = self.fov(focal)
            dist = V / (2 * math.tan(vf / 2))
            if not isinstance(subject, str) and len(subject) > 1:      # fit a group across the width
                pts = [self.W.point(s, t) for s in subject]
                spread = max(g.dist(a, b) for a in pts for b in pts)
                dist = max(dist, (spread / 2 + 0.55) / math.tan(hf / 2))
            P["dist"] = dist
            P["aim_h"] = g.clamp(1.07 * H - V / 2, 0.5 * H, EYE * H) if V <= 1.3 * H else 0.5 * H
        if "distance" in spec:
            P["dist"] = float(spec["distance"])
        if "aim_h" in spec:
            P["aim_h"] = float(spec["aim_h"])
        P.setdefault("aim_h", 0.8 * H)
        if "bearing" in spec:
            P["bearing"] = float(spec["bearing"])
        elif "angle" in spec or "bearing" not in P:
            P["bearing"] = (self.W.subj_heading(subject, t) + float(spec.get("angle", 0.0))) % 360
        if "height" in spec or "cam_h" not in P:
            P["cam_h"] = self.cam_height(spec.get("height"), subject)
        if "screen" in spec or "screen" not in P:
            P["screen"] = tuple(spec.get("screen", (0.0, 0.0)))
        return P

    def polar(self, P, t, focal, anchor=None):
        """Camera position and view direction for polar parameters at time t."""
        base = anchor if anchor is not None else self.W.point(P["subject"], t)
        aim = self.W.point(P["subject"], t)
        aim = (aim[0], aim[1], aim[2] + P["aim_h"])
        cz = base[2] + P["cam_h"]
        dz = cz - (base[2] + P["aim_h"])
        horiz = math.sqrt(max(P["dist"] ** 2 - dz * dz, (0.25 * P["dist"]) ** 2))
        b = g.compass_dir(P["bearing"])
        pos = (base[0] + b[0] * horiz, base[1] + b[1] * horiz, cz)
        return pos, self.aim_dir(pos, aim, P.get("screen", (0, 0)), focal)

    def aim_dir(self, pos, aim, screen, focal):
        fwd = g.norm(g.sub(aim, pos))
        sx, sy = screen
        if sx or sy:
            hf, vf = self.fov(focal)
            right, up, _ = g.basis(fwd)
            fwd = g.rot_axis(fwd, (0, 0, 1), math.degrees(math.atan(sx * math.tan(hf / 2))))
            right, up, _ = g.basis(fwd)
            fwd = g.rot_axis(fwd, right, -math.degrees(math.atan(sy * math.tan(vf / 2))))
        return fwd

    def derive(self, start, subject, t):
        """Polar parameters that reproduce an existing camera state around a subject."""
        base = self.W.point(subject, t)
        H = self.W.subj_height(subject)
        dx, dy = start["pos"][0] - base[0], start["pos"][1] - base[1]
        horiz = math.hypot(dx, dy)
        fxy = math.hypot(start["fwd"][0], start["fwd"][1])
        aim_h = start["pos"][2] + start["fwd"][2] * (horiz / fxy) - base[2] if fxy > 1e-3 else 0.5 * H
        aim_h = g.clamp(aim_h, 0.2 * H, 1.0 * H)
        cam_h = start["pos"][2] - base[2]
        sx = 0.0
        if horiz > 1e-3 and fxy > 1e-3:               # keep the subject where it sits on screen
            off = -g.ang_diff(g.compass_of((-dx, -dy, 0)), g.compass_of(start["fwd"]))
            hf, _ = self.fov(start["focal"])
            sx = math.tan(math.radians(g.clamp(off, -80, 80))) / math.tan(hf / 2)
            if abs(sx) > 1.3:
                sx = 0.0
        return {"subject": subject, "bearing": g.compass_of((dx, dy, 0)) if horiz > 1e-3 else 0.0,
                "cam_h": cam_h, "aim_h": aim_h, "screen": (sx, 0.0),
                "dist": math.sqrt(horiz ** 2 + (cam_h - aim_h) ** 2)}


# ====================================================================== camera templates
POLAR = {"push_in", "pull_out", "orbit", "arc", "follow", "lead", "side_track", "dolly_zoom",
         "move_to", "frame", "crane"}
WORLD = {"locked_off", "pan", "tilt", "whip_pan", "track", "truck", "pedestal", "path",
         "fpv", "zoom", "crash_zoom", "roll"}
SPECIAL = {"over_shoulder", "top_down", "chase", "pursue"}
LAYERS = {"handheld", "speed_ramp", "zoom", "roll"}
TEMPLATES = sorted(POLAR | WORLD | SPECIAL)

DEFAULT_EASE = {"whip_pan": "soft", "crash_zoom": "snap", "follow": "linear", "lead": "linear",
                "side_track": "linear", "locked_off": "linear", "fpv": "linear", "over_shoulder": "linear"}


def _polar_move(ctx, seg, t0, t1, start):
    mv, W = seg["move"], ctx.W
    f0 = float(seg.get("lens", start["focal"] if start else ctx.shot["lens"]))
    subject = seg.get("subject", ctx.subject)
    spec0 = dict(seg.get("from", {}))
    if not start or "from" in seg:
        defaults = {"follow": {"angle": 180, "size": "medium_wide"}, "lead": {"angle": 0, "size": "medium"},
                    "side_track": {"angle": 270 if seg.get("side") == "left" else 90, "size": "medium_wide"}}.get(mv, {})
        for k in ("subject", "size", "angle", "bearing", "height", "distance", "screen", "aim_h"):
            if k == "distance" and mv in ("push_in", "pull_out"):
                continue                   # on these moves `distance` is the travel, not the framing
            if k in seg and k not in spec0:
                spec0[k] = seg[k]
        spec0 = {**defaults, "subject": subject, **spec0}
        P0 = ctx.frame_params(spec0, t0, f0)
    else:
        P0 = ctx.derive(start, subject, t0)
        if "screen" in seg:
            P0["screen"] = tuple(seg["screen"])
    P1 = dict(P0)
    f1 = float(seg.get("to_lens", f0))
    if mv == "dolly_zoom":
        f1 = float(seg.get("to_lens", f0 * 2))
        P1["dist"] = P0["dist"] * f1 / f0
    if "to" in seg and isinstance(seg["to"], dict):
        tgt = {k: v for k, v in seg["to"].items()}
        if "angle" in tgt and "bearing" not in tgt:
            tgt["bearing"] = (W.subj_heading(tgt.get("subject", P0["subject"]), t0) + float(tgt.pop("angle"))) % 360
        P1 = ctx.frame_params(tgt, t1, f1, base=P0)
        P1["bearing"] = P0["bearing"] + g.ang_diff(P0["bearing"], P1["bearing"])
    if "to_size" in seg:
        P1 = ctx.frame_params({"size": seg["to_size"]}, t1, f1, base=P1)
    if mv == "push_in" and not any(k in seg for k in ("to", "to_size", "distance")):
        P1["dist"] = P0["dist"] * 0.55
    if mv == "pull_out" and not any(k in seg for k in ("to", "to_size", "distance")):
        P1["dist"] = P0["dist"] * 1.8
    if "distance" in seg and mv in ("push_in", "pull_out"):
        P1["dist"] = max(0.35, P0["dist"] + (-1 if mv == "push_in" else 1) * float(seg["distance"]))
    if P1["dist"] != P0["dist"] and "to_size" not in seg and "aim_h" not in seg.get("to", {}) and "size" not in seg.get("to", {}):
        # keep natural headroom as the frame tightens or widens (same rule as the named sizes)
        H = W.subj_height(P0["subject"])
        def rule(dist, focal):
            V = 2 * dist * math.tan(ctx.fov(focal)[1] / 2)
            return g.clamp(1.07 * H - V / 2, 0.5 * H, EYE * H) if V <= 1.3 * H else 0.5 * H
        P1["aim_h"] = g.clamp(P0["aim_h"] + rule(P1["dist"], f1) - rule(P0["dist"], f0), 0.2 * H, H)
    if "degrees" in seg:
        P1["bearing"] = P0["bearing"] + float(seg["degrees"])
    elif mv in ("orbit", "arc") and "to" not in seg:
        P1["bearing"] = P0["bearing"] + 90.0
    if "rise" in seg or "to_height" in seg:
        h1 = ctx.cam_height(seg["to_height"], P0["subject"]) if "to_height" in seg else P0["cam_h"] + float(seg["rise"])
        hz0 = math.sqrt(max(P0["dist"] ** 2 - (P0["cam_h"] - P0["aim_h"]) ** 2, 0.01))
        if not any(k in seg for k in ("to", "to_size", "distance")) and mv != "dolly_zoom":
            P1["dist"] = math.sqrt(hz0 ** 2 + (h1 - P1["aim_h"]) ** 2)   # keep the ground distance
        P1["cam_h"] = h1
    lock = seg.get("lock", "facing" if mv in ("follow", "lead", "side_track") else "world")
    rel0 = g.ang_diff(W.subj_heading(P0["subject"], t0), P0["bearing"])
    anchor = W.point(P0["subject"], t0) if seg.get("anchor") == "start" else None
    keep_dir = start["fwd"] if (start and seg.get("aim") == "keep") else None

    def fn(t, u):
        P = {"subject": P0["subject"]}
        for k in ("dist", "cam_h", "aim_h", "bearing"):
            P[k] = g.lerp(P0[k], P1[k], u)
        P["screen"] = (g.lerp(P0["screen"][0], P1["screen"][0], u), g.lerp(P0["screen"][1], P1["screen"][1], u))
        if lock == "facing":
            P["bearing"] = W.subj_heading(P0["subject"], t) + rel0 + (P1["bearing"] - P0["bearing"]) * u
        focal = g.lerp(f0, f1, u) if mv != "dolly_zoom" else f0 * P["dist"] / P0["dist"]
        pos, fwd = ctx.polar(P, t, focal, anchor)
        return {"pos": pos, "fwd": keep_dir or fwd, "roll": start["roll"] if start else 0.0, "focal": focal}
    return fn


def _cam_axes(fwd):
    f = g.norm((fwd[0], fwd[1], 0.0)) if math.hypot(fwd[0], fwd[1]) > 1e-3 else (0.0, 1.0, 0.0)
    return {"forward": f, "back": g.mul(f, -1), "right": (f[1], -f[0], 0.0), "left": (-f[1], f[0], 0.0),
            "up": (0.0, 0.0, 1.0), "down": (0.0, 0.0, -1.0)}


def _world_move(ctx, seg, t0, t1, start):
    mv, W = seg["move"], ctx.W
    f0 = float(seg.get("lens", start["focal"] if start else ctx.shot["lens"]))
    f1 = float(seg.get("to_lens", f0))
    if mv == "crash_zoom" and "to_lens" not in seg:
        f1 = f0 * 2.5
    if "from" in seg and isinstance(seg["from"], dict):
        P = ctx.frame_params({"subject": ctx.subject, **seg["from"]}, t0, f0)
        pos0, fwd0 = ctx.polar(P, t0, f0)
    elif "at" in seg:
        pos0 = W.spot(seg["at"])[0] if not (isinstance(seg["at"], list) and len(seg["at"]) == 3) else tuple(map(float, seg["at"]))
        fwd0 = start["fwd"] if start else (0.0, 1.0, 0.0)
        if "heading" in seg or "tilt_start" in seg:
            fwd0 = g.compass_dir(seg.get("heading", g.compass_of(fwd0)))
            right = g.basis(fwd0)[0]
            fwd0 = g.rot_axis(fwd0, right, float(seg.get("tilt_start", 0.0)))
    elif start:
        pos0, fwd0 = start["pos"], start["fwd"]
    elif mv in ("path", "fpv") and seg.get("points"):
        pos0, fwd0 = tuple(float(v) for v in seg["points"][0]), (0.0, 1.0, 0.0)   # starts on its first point
    else:
        raise ShotError(f"shot '{ctx.shot['name']}': the first camera move '{mv}' needs `from` (a framing) or `at`")
    roll0 = start["roll"] if start else float(seg.get("roll_start", 0.0))
    roll1 = float(seg.get("roll", roll0)) if mv != "fpv" else roll0
    # --- position
    spline = None
    pos1 = pos0
    if mv in ("track", "truck"):
        if "to" in seg and not isinstance(seg["to"], (dict, str)):
            pos1 = tuple(float(v) for v in (list(seg["to"]) + [pos0[2]])[:3])
        else:
            dirn = seg.get("dir", "right")
            v = _cam_axes(fwd0)[dirn] if isinstance(dirn, str) else g.compass_dir(float(dirn))
            pos1 = g.add(pos0, g.mul(v, float(seg.get("distance", 3.0))))
    if mv == "pedestal" or (mv == "track" and "rise" in seg):
        pos1 = (pos1[0], pos1[1], pos1[2] + float(seg.get("rise", 1.0)))
    if mv in ("path", "fpv"):
        pts = [list(p) for p in seg["points"]]
        pts = [p if len(p) > 2 else [p[0], p[1], pos0[2]] for p in pts]
        if start and "at" not in seg and "from" not in seg:
            pts = [list(pos0)] + pts
        else:
            pos0 = tuple(pts[0])
        spline = spline_by_length(pts)
    # --- aim
    look = seg.get("look")
    look_frac = seg.get("aim_frac", EYE if isinstance(look, str) and W.cast.get(look, {}).get("kind") == "pill" else 0.5)
    whip_to = seg["to"] if mv in ("pan", "whip_pan", "tilt") and isinstance(seg.get("to"), str) else None
    deg = float(seg.get("degrees", 0.0))
    bank = float(seg.get("bank", 0.5))
    dur = max(t1 - t0, 1e-6)

    def fn(t, u):
        if spline:
            pos = spline(u)
        else:
            pos = g.lerp3(pos0, pos1, u)
        roll = g.lerp(roll0, roll1, u)
        if mv == "fpv":
            du = 0.5 / max(dur * ctx.d["fps"], 1)
            a, b = spline(max(u - du, 0.0)), spline(min(u + du * 6, 1.0))
            fwd = g.norm(g.sub(b, a)) if g.dist(a, b) > 1e-5 else fwd0
            c = spline(min(u + du * 14, 1.0))
            h1 = g.compass_of(g.sub(b, a)); h2 = g.compass_of(g.sub(c, b)) if g.dist(c, b) > 1e-5 else h1
            roll = roll0 + g.clamp(g.ang_diff(h1, h2) * bank * 2.0, -40.0, 40.0)
            if look:
                tgt = g.norm(g.sub(W.point(look, t, look_frac), pos))
                fwd = g.slerp(fwd, tgt, float(seg.get("look_mix", 1.0)))
        elif look:
            fwd = ctx.aim_dir(pos, W.point(look, t, look_frac), seg.get("screen", (0, 0)), g.lerp(f0, f1, u))
        elif whip_to:
            fwd = g.slerp(fwd0, g.norm(g.sub(W.point(whip_to, t, EYE), pos)), u)
        elif mv in ("pan", "whip_pan"):
            fwd = g.rot_z(fwd0, -deg * u)                       # positive = pan right
        elif mv == "tilt":
            fwd = g.rot_axis(fwd0, g.basis(fwd0)[0], deg * u)   # positive = tilt up
        else:
            fwd = fwd0
        return {"pos": pos, "fwd": fwd, "roll": roll, "focal": g.lerp(f0, f1, u)}
    fn.own_aim = bool(whip_to) or mv in ("pan", "whip_pan", "tilt", "fpv") or not look
    return fn


def _over_shoulder(ctx, seg, t0, t1, start):
    W = ctx.W
    a, b = seg["over"], seg["on"]
    side = -1.0 if seg.get("side", "right") == "left" else 1.0
    back, out, up = float(seg.get("back", 0.75)), float(seg.get("out", 0.34)), float(seg.get("up", 0.06))
    f0 = float(seg.get("lens", start["focal"] if start else ctx.shot["lens"]))
    f1 = float(seg.get("to_lens", f0))
    push = float(seg.get("push", 0.0))

    def fn(t, u):
        ea, eb = W.eye(a, t), W.eye(b, t)
        d = g.norm((eb[0] - ea[0], eb[1] - ea[1], 0.0))
        right = (d[1], -d[0], 0.0)
        bk = back - push * u
        pos = (ea[0] - d[0] * bk + right[0] * out * side, ea[1] - d[1] * bk + right[1] * out * side, ea[2] + up)
        focal = g.lerp(f0, f1, u)
        fwd = ctx.aim_dir(pos, eb, seg.get("screen", (0.22 * side, 0.12)), focal)
        return {"pos": pos, "fwd": fwd, "roll": 0.0, "focal": focal}
    return fn


def _top_down(ctx, seg, t0, t1, start):
    W = ctx.W
    subject = seg.get("subject", ctx.subject)
    f0 = float(seg.get("lens", start["focal"] if start else ctx.shot["lens"]))
    f1 = float(seg.get("to_lens", f0))
    h0 = float(seg.get("height", 8.0)); h1 = float(seg.get("to_height", h0 - float(seg.get("descend", 0.0))))
    n0 = float(seg.get("north", 0.0)); n1 = n0 + float(seg.get("spin", 0.0))
    anchor = W.point(subject, t0) if seg.get("anchor") == "start" else None

    def fn(t, u):
        b = anchor or W.point(subject, t)
        return {"pos": (b[0], b[1], b[2] + g.lerp(h0, h1, u)), "fwd": (0.0, 0.0, -1.0), "roll": 0.0,
                "focal": g.lerp(f0, f1, u), "up": g.compass_dir(g.lerp(n0, n1, u))}
    return fn


def _chase(ctx, seg, t0, t1, start):
    """FPV drone chase: the camera flies the subject's own path a moment behind it and looks at it.
    keys = [{t, lag, z, side}]: seconds behind on the path, absolute height, metres right of travel.
    Because it rides the subject's path it threads every gap the subject threads."""
    W, fps = ctx.W, ctx.d["fps"]
    subject = seg.get("subject", ctx.subject)
    look = seg.get("look", subject)
    f0 = float(seg.get("lens", start["focal"] if start else ctx.shot["lens"]))
    keys = seg.get("keys") or [{"t": t0}]
    K = Path([(W.when(k.get("t", t0)), (float(k.get("lag", 0.0 if "back" in k else 0.4)), float(k.get("z", 2.3)), float(k.get("side", 0.0))))
              for k in keys])
    Kb = Path([(W.when(k.get("t", t0)), (float(k.get("back", 0.0)), 0.0, 0.0)) for k in keys])
    track = W.pos[subject]
    cum = [0.0]
    for a, b in zip(track, track[1:]):
        cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    n = max(2, int(round((t1 - t0) * fps)) + 1)
    P = []
    for i in range(n):
        t = t0 + i / fps
        lag, z, side = K.at(t)
        td = max(t - lag, 0.0)
        back = Kb.at(t)[0]
        behind = 0.0
        if back > 0:                              # `back` metres behind along the route it has driven
            x = g.clamp(td * fps, 0.0, len(cum) - 1.0)
            j = min(int(x), len(cum) - 2)
            raw = cum[j] + (cum[j + 1] - cum[j]) * (x - j) - back
            want = max(raw, 0.0)
            behind = max(-raw, 0.0)               # the subject has not driven that far yet: the route is extended straight back from its start
            lo, hi = 0, len(cum) - 1
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if cum[mid] <= want: lo = mid
                else: hi = mid
            span = cum[hi] - cum[lo]
            td = (lo + ((want - cum[lo]) / span if span > 1e-9 else 0.0)) / fps
        b = W.base(subject, td)
        a, c = W.base(subject, max(td - 0.12, 0.0)), W.base(subject, td + 0.12)
        dx, dy = c[0] - a[0], c[1] - a[1]
        L = math.hypot(dx, dy)
        if L > 0.05:
            tx, ty = dx / L, dy / L
        else:
            hd = g.compass_dir(W.heading(subject, td)); tx, ty = hd[0], hd[1]
        P.append((b[0] + ty * side - tx * behind, b[1] - tx * side - ty * behind, z))   # right of travel = (ty, -tx)

    def smooth(vals, sigma):
        r = max(1, int(sigma * 3))
        w = [math.exp(-0.5 * (j / sigma) ** 2) for j in range(-r, r + 1)]
        out = []
        for i in range(len(vals)):
            acc = tot = 0.0
            for j in range(-r, r + 1):
                q = min(max(i + j, 0), len(vals) - 1)
                acc += vals[q] * w[j + r]; tot += w[j + r]
            out.append(acc / tot)
        return out
    sig = max(0.5, float(seg.get("smooth", 0.14)) * fps)
    xs, ys, zs = (smooth([p[k] for p in P], sig) for k in range(3))
    P = list(zip(xs, ys, zs))
    bank_k, bank_max = float(seg.get("bank", 0.5)), float(seg.get("bank_max", 20.0))
    R, prev = [], None
    for i in range(n):
        a, c = P[max(i - 2, 0)], P[min(i + 2, n - 1)]
        dt = (min(i + 2, n - 1) - max(i - 2, 0)) / fps
        v = math.hypot(c[0] - a[0], c[1] - a[1]) / max(dt, 1e-6)
        h = g.compass_of((c[0] - a[0], c[1] - a[1], 0.0)) if v > 0.5 else prev
        rate = math.radians(g.ang_diff(prev, h)) * fps if (prev is not None and h is not None) else 0.0
        prev = h
        R.append(g.clamp(math.degrees(bank_k * math.atan(v * rate / 9.81)), -bank_max, bank_max))
    R = smooth(R, max(0.5, 0.3 * fps))
    frac = seg.get("aim_frac", EYE if isinstance(look, str) and W.cast.get(look, {}).get("kind") == "pill" else 0.5)

    def fn(t, u):                                  # time-locked: easing does not apply
        x = g.clamp((t - t0) * fps, 0.0, n - 1.0)
        i = min(int(x), n - 1); j = min(i + 1, n - 1)
        pos = g.lerp3(P[i], P[j], x - i)
        fwd = ctx.aim_dir(pos, W.point(look, t, frac), seg.get("screen", (0, 0)), f0)
        return {"pos": pos, "fwd": fwd, "roll": g.lerp(R[i], R[j], x - i), "focal": f0}
    fn.own_aim = True
    return fn


def _pursue(ctx, seg, t0, t1, start):
    """A drone with its own flight. Keys set a slot it chases, the drone is a mass with a top speed and
    limited thrust, so it is never glued to the subject: it falls behind when the car accelerates,
    swings wide in a bend, needs time to overtake, overshoots and settles, and banks into its own
    acceleration like a real quad.

    keys = [{t, subject, back, side, up | z | at, look, screen, mix}]
      back   metres behind the subject along its own route (negative = ahead of it, looking back)
      side   metres right of its travel (negative = left)
      up     metres above the subject's base (default 2.0), or z = absolute height
      at     [x, y, z] a world point instead (hover, hold a line, let the car pass)
      look   cast id or [x, y, z] (default: the key's subject); screen = [x, y]; mix = 1 aims fully at
             the target, 0 looks along the drone's own flight line
    Slots blend from key to key (smoothstep). Per move: top (m/s, default 44), acc (g of thrust,
    default 2.2), climb (g, default 1.2), follow (rad/s, default 2.2: how tightly it chases the slot),
    damping (default 0.8), bank (default 0.7), bank_max (default 32 degrees)."""
    W, fps = ctx.W, ctx.d["fps"]
    keys = sorted(seg.get("keys") or [{"t": t0}], key=lambda k: W.when(k.get("t", t0)))
    times = [W.when(k.get("t", t0)) for k in keys]
    f0 = float(seg.get("lens", start["focal"] if start else ctx.shot["lens"]))
    tracks = {}

    def route(cid):
        if cid not in tracks:
            if cid not in W.pos:
                raise ShotError(f"shot '{ctx.shot['name']}': pursue key subject '{cid}' is not in the cast")
            tr = W.pos[cid]
            cum = [0.0]
            for a, b in zip(tr, tr[1:]):
                cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
            tracks[cid] = (tr, cum)
        return tracks[cid]

    def on_route(cid, s):
        """Point and travel direction at route distance s (extends straight past both ends)."""
        tr, cum = route(cid)
        if cum[-1] < 0.05:
            h = g.compass_dir(W.head[cid][0])
            return (tr[0][0] + h[0] * s, tr[0][1] + h[1] * s, tr[0][2]), (h[0], h[1])
        def dir_at(i):
            j0, j1 = i, i
            while j0 > 0 and cum[i] - cum[j0] < 1.2: j0 -= 1
            while j1 < len(cum) - 1 and cum[j1] - cum[i] < 1.2: j1 += 1
            dx, dy = tr[j1][0] - tr[j0][0], tr[j1][1] - tr[j0][1]
            L = math.hypot(dx, dy)
            if L < 1e-4:
                h = g.compass_dir(W.head[cid][i]); return (h[0], h[1])
            return (dx / L, dy / L)
        if s <= 0.0:
            d = dir_at(0)
            return (tr[0][0] + d[0] * s, tr[0][1] + d[1] * s, tr[0][2]), d
        if s >= cum[-1]:
            d = dir_at(len(cum) - 1)
            e = s - cum[-1]
            return (tr[-1][0] + d[0] * e, tr[-1][1] + d[1] * e, tr[-1][2]), d
        lo, hi = 0, len(cum) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if cum[mid] <= s: lo = mid
            else: hi = mid
        u = (s - cum[lo]) / max(cum[hi] - cum[lo], 1e-9)
        d = dir_at(lo if u < 0.5 else hi)
        return g.lerp3(tr[lo], tr[hi], u), d

    def dist_now(cid, t):
        tr, cum = route(cid)
        x = g.clamp(t * fps, 0.0, len(cum) - 1.0)
        i = min(int(x), len(cum) - 2)
        return cum[i] + (cum[i + 1] - cum[i]) * (x - i)

    def slot(k, t):
        if "at" in k:
            p = k["at"]
            return (float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 else 2.0)
        cid = k.get("subject", seg.get("subject", ctx.subject))
        p, d = on_route(cid, dist_now(cid, t) - float(k.get("back", 8.0)))
        side = float(k.get("side", 0.0))
        z = float(k["z"]) if "z" in k else W.base(cid, t)[2] + float(k.get("up", 2.0))
        return (p[0] + d[1] * side, p[1] - d[0] * side, z)       # right of travel = (dy, -dx)

    def blend_w(t):
        cur = max((j for j, tk in enumerate(times) if tk <= t + 1e-9), default=0)
        if cur >= len(keys) - 1 or t < times[0]:
            return cur, cur, 0.0
        u = (t - times[cur]) / max(times[cur + 1] - times[cur], 1e-6)
        return cur, cur + 1, u * u * (3 - 2 * u)

    def target(t):
        a, b, w = blend_w(t)
        pa = slot(keys[a], t)
        return pa if w <= 0 else g.lerp3(pa, slot(keys[b], t), w)

    n = max(2, int(round((t1 - t0) * fps)) + 1)
    dt = 1.0 / fps
    S = [target(t0 + i * dt) for i in range(-1, n + 1)]
    Sd = [tuple((S[i + 2][k] - S[i][k]) / (2 * dt) for k in range(3)) for i in range(n)]
    # first frame: forward difference, so a shot that opens on moving action joins the drone mid-flight
    # (a subject before t = 0 does not move, which halved the central difference)
    Sd[0] = tuple((S[2][k] - S[1][k]) / dt for k in range(3))
    S = S[1:-1]
    top = float(seg.get("top", 44.0))
    acc_h, acc_z = float(seg.get("acc", 2.2)) * 9.81, float(seg.get("climb", 1.2)) * 9.81
    w0, z0 = float(seg.get("follow", 2.2)), float(seg.get("damping", 0.8))
    p = list(start["pos"]) if start else list(S[0])
    v = list(Sd[0])
    sub = 8
    P, V, A = [], [], []
    for i in range(n):
        a_rec = [0.0, 0.0, 0.0]
        for q in range(sub):
            uq = q / sub
            s_ = [S[i][k] + (S[min(i + 1, n - 1)][k] - S[i][k]) * uq for k in range(3)]
            sd = Sd[i]
            a = [w0 * w0 * (s_[k] - p[k]) + 2 * z0 * w0 * (sd[k] - v[k]) for k in range(3)]
            ah = math.hypot(a[0], a[1])
            if ah > acc_h:
                a[0] *= acc_h / ah; a[1] *= acc_h / ah
            a[2] = g.clamp(a[2], -acc_z, acc_z)
            for k in range(3):
                v[k] += a[k] * dt / sub
            sp = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
            if sp > top:
                v = [x * top / sp for x in v]
            for k in range(3):
                p[k] += v[k] * dt / sub
                a_rec[k] += a[k] / sub
        P.append(tuple(p)); V.append(tuple(v)); A.append(a_rec)
    bank_k, bank_max = float(seg.get("bank", 0.7)), float(seg.get("bank_max", 32.0))
    R = []
    for i in range(n):
        vh = math.hypot(V[i][0], V[i][1])
        if vh < 0.5:
            R.append(0.0); continue
        rx, ry = V[i][1] / vh, -V[i][0] / vh
        alat = A[i][0] * rx + A[i][1] * ry
        R.append(g.clamp(bank_k * math.degrees(math.atan(alat / 9.81)), -bank_max, bank_max))
    sig = max(1, int(0.25 * fps))
    wts = [math.exp(-0.5 * (j / (sig / 1.5)) ** 2) for j in range(-sig, sig + 1)]
    R = [sum(R[min(max(i + j, 0), n - 1)] * wts[j + sig] for j in range(-sig, sig + 1)) / sum(wts) for i in range(n)]

    def look_point(k, t):
        lk = k.get("look", seg.get("look", k.get("subject", seg.get("subject", ctx.subject))))
        if isinstance(lk, str):
            pill = W.cast.get(lk, {}).get("kind") == "pill"
            return W.point(lk, t, EYE if pill else 0.5)
        return W.point(lk, t)

    def fn(t, u):                                  # time-locked: easing does not apply
        x = g.clamp((t - t0) * fps, 0.0, n - 1.0)
        i = min(int(x), n - 1); j = min(i + 1, n - 1); w = x - i
        pos = g.lerp3(P[i], P[j], w)
        a, b, bw = blend_w(t)
        tgt = look_point(keys[a], t)
        scr = keys[a].get("screen", seg.get("screen", (0.0, 0.0)))
        mix = float(keys[a].get("mix", seg.get("mix", 1.0)))
        if bw > 0:
            tgt = g.lerp3(tgt, look_point(keys[b], t), bw)
            sb = keys[b].get("screen", seg.get("screen", (0.0, 0.0)))
            scr = (g.lerp(scr[0], sb[0], bw), g.lerp(scr[1], sb[1], bw))
            mix = g.lerp(mix, float(keys[b].get("mix", seg.get("mix", 1.0))), bw)
        fwd = ctx.aim_dir(pos, tgt, tuple(scr), f0)
        if mix < 0.999:
            vel = g.lerp3(V[i], V[j], w)
            if math.sqrt(sum(c * c for c in vel)) > 0.5:
                fwd = g.slerp(g.norm(vel), fwd, mix)
        return {"pos": pos, "fwd": fwd, "roll": g.lerp(R[i], R[j], w), "focal": f0}
    fn.own_aim = True
    return fn


def _noise(seed, t, k):
    s = 0.0
    for i, (f, a) in enumerate(((0.31, 1.0), (0.77, 0.6), (1.63, 0.35), (2.9, 0.18))):
        s += a * math.sin(6.2832 * f * t + (seed * 12.9898 + k * 78.233 + i * 37.719) % 6.2832)
    return s / 2.13


def solve_designed(ctx, shot, frames):
    segs = [dict(s) for s in shot.get("camera", [])]
    if not segs:
        raise ShotError(f"shot '{shot['name']}' is designed but has no [[shots.camera]] moves")
    base = [s for s in segs if "layer" not in s]
    layers = [s for s in segs if "layer" in s]
    if shot.get("shake"):
        layers.append({"layer": "handheld", "t": [shot["start"], shot["end"]], "amount": shot["shake"]})
    for s in base:
        if s.get("move") not in POLAR | WORLD | SPECIAL:
            raise ShotError(f"shot '{shot['name']}': unknown camera move '{s.get('move')}', have {TEMPLATES}")
        s.setdefault("t", [shot["start"], shot["end"]])
        s["t"] = [ctx.W.when(x) for x in s["t"]]
    for s in layers:
        if s["layer"] not in LAYERS:
            raise ShotError(f"shot '{shot['name']}': unknown layer '{s['layer']}', have {sorted(LAYERS)}")
        s.setdefault("t", [shot["start"], shot["end"]])
    base.sort(key=lambda s: s["t"][0])
    fns, start = [], None
    for s in base:
        t0, t1 = s["t"]
        mv = s["move"]
        maker = (_polar_move if mv in POLAR else _world_move if mv in WORLD else _over_shoulder if mv == "over_shoulder"
                 else _chase if mv == "chase" else _pursue if mv == "pursue" else _top_down)
        if mv == "crane" and not (s.get("subject") or ctx.subject) :
            maker = _world_move; s["move"] = "pedestal"
        fn = maker(ctx, s, t0, t1, start)
        ez = s.get("ease", DEFAULT_EASE.get(mv, "inout"))
        blend = None
        if start and "from" not in s and "at" not in s and not getattr(fn, "own_aim", False) and s.get("aim") != "keep":
            first = fn(t0, 0.0)
            off = g.angle_between(start["fwd"], first["fwd"])
            if off > 0.3:
                blend = (start["fwd"], min(t1 - t0, float(s.get("blend", max(0.6, off / 60.0)))))
        fns.append((t0, t1, fn, ez, blend))
        end = fn(t1, 1.0)
        start = {"pos": end["pos"], "fwd": end["fwd"], "roll": end.get("roll", 0.0), "focal": end["focal"]}

    def warp(t):
        for L in layers:
            if L["layer"] == "speed_ramp" and L["t"][0] <= t <= L["t"][1]:
                a, b = L["t"]
                u = (t - a) / max(b - a, 1e-6)
                pts = [[0.0, 0.0]] + [list(p) for p in L.get("curve", [[0.5, 0.15]])] + [[1.0, 1.0]]
                pts.sort()
                for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                    if x0 <= u <= x1:
                        w = (u - x0) / max(x1 - x0, 1e-6)
                        return a + (y0 + (y1 - y0) * w * w * (3 - 2 * w)) * (b - a)
        return t

    def state(t):
        tw = warp(t)
        cur = fns[0]
        for f in fns:
            if f[0] <= tw + 1e-9:
                cur = f
        t0, t1, fn, ez, blend = cur
        u = g.ease(ez, (tw - t0) / max(t1 - t0, 1e-6)) if tw >= t0 else 0.0
        st = dict(fn(tw if tw <= t1 else t, u))
        if blend and tw < t0 + blend[1]:
            st["fwd"] = g.slerp(blend[0], st["fwd"], g.ease("inout", (tw - t0) / blend[1]))
        st.setdefault("roll", 0.0)
        for L in layers:
            a, b = L["t"]
            if L["layer"] == "zoom" and t >= a:
                fa = float(L.get("from_lens", st["focal"]))
                st["focal"] = g.lerp(fa, float(L["to_lens"]), g.ease(L.get("ease", "inout"), (t - a) / max(b - a, 1e-6)))
            elif L["layer"] == "roll" and t >= a:
                st["roll"] += float(L.get("to", 0.0)) * g.ease(L.get("ease", "inout"), (t - a) / max(b - a, 1e-6))
            elif L["layer"] == "handheld" and a <= t <= b:
                amt = float(L.get("amount", 1.0)); sd = float(L.get("seed", 1.0))
                fade = min(1.0, (t - a) / 0.4, (b - t) / 0.4) if L.get("fade", False) else 1.0
                amt *= fade
                right, up, fwd = g.basis(st["fwd"], 0.0, st.get("up", (0, 0, 1)))
                fwd = g.rot_axis(fwd, up, 0.40 * amt * _noise(sd, t, 1))
                fwd = g.rot_axis(fwd, right, 0.32 * amt * _noise(sd, t, 2))
                st["fwd"] = fwd
                st["roll"] += 0.28 * amt * _noise(sd, t, 3)
                st["pos"] = g.add(st["pos"], g.add(g.mul(right, 0.012 * amt * _noise(sd, t, 4)),
                                                   g.mul(up, 0.012 * amt * _noise(sd, t, 5))))
        return st

    states = [state(f / ctx.d["fps"]) for f in frames]
    feel = shot.get("feel", ctx.d.get("feel"))
    if feel:
        try:
            states = camfeel.apply(states, ctx.d["fps"], feel, float(shot.get("feel_amount", ctx.d.get("feel_amount", 1.0))),
                                   seed=len(shot["name"]) + int(shot["start"] * 7), t0=shot["start"])
        except ValueError as e:
            raise ShotError(f"shot '{shot['name']}': {e}")
    return states


# ====================================================================== top level
def solve(path_or_dict):
    d = load(path_or_dict) if not isinstance(path_or_dict, dict) else path_or_dict
    W = World(d)
    fps, n = d["fps"], W.n
    w, h = g.resolution(d["aspect"])
    out = {
        "name": d["name"], "fps": fps, "aspect": d["aspect"], "aspect_value": g.aspect_value(d["aspect"]),
        "res": [w, h], "frames": n, "duration": d["duration"],
        "solids": W.set.solids, "spots": W.set.spots,
        "cast": [], "shots": [], "warnings": [],
        "vehicles": W.drive_report,
        "eyes": d.get("eyes", "dot"),                  # "two" = two small eyes on every pill instead of one look dot
        "grass": d.get("grass", []),                   # tall grass patches, drawn only (see bscene.grass_object)
        "letterbox": d.get("letterbox"),               # black cinema bars in frame over time (see bscene.letterbox_bars)
    }
    for c in d["cast"]:
        cid = c["id"]
        moving = any(g.dist(W.pos[cid][0], p) > 1e-5 for p in W.pos[cid]) or any(abs(g.ang_diff(W.head[cid][0], x)) > 1e-4 for x in W.head[cid])
        out["cast"].append({
            "id": cid, "kind": c["kind"], "colors": [list(PALETTE[x]) for x in c.get("colors", [c.get("color")])],
            "color_names": c.get("colors", [c.get("color")]),
            "height": W.height(cid), "size": c.get("size"), "radius": c.get("radius", PILL_RADIUS),
            "open": c.get("open", False), "moving": moving,
            "shape": c.get("shape"),                       # "puff" on a box prop: drawn as a soft tuft (bscene.puff_shape)
            "boxes": c["_layout"]["boxes"] if c["kind"] == "vehicle" else None,
            "tilt": [list(x) for x in W.tilt[cid]] if cid in W.tilt else None,
            "pos": [list(p) for p in W.pos[cid]], "head": W.head[cid],
            "vis": W.vis[cid] if not all(W.vis[cid]) else None,
            "legs": c.get("legs"),                         # {hip_z, knee_z, keys = [{t, hip, knee}]}: drawn as torso + thigh + shin (bscene)
            # attach = {to, offset, head = true}: drawn riding the parent's head, so it turns and tips with the head
            "on_head": ({"to": c["attach"]["to"], "offset": [float(v) for v in c["attach"].get("offset", [0.0, 0.0, 0.0])]}
                        if isinstance(c.get("attach"), dict) and c["attach"].get("head") else None),
        })
    for i, s in enumerate(d["shots"]):
        f0, f1 = int(round(s["start"] * fps)), int(round(s["end"] * fps))
        frames = list(range(f0, f1))
        ctx = Ctx(W, d, s)
        if s["lens"] not in g.LENS_SET:
            out["warnings"].append(f"shot '{s['name']}': {s['lens']} mm is not in the lens set {g.LENS_SET}")
        states = solve_designed(ctx, s, frames)
        cam = {"pos": [], "quat": [], "fwd": [], "up": [], "focal": [], "roll": []}
        prev_q = None
        for st in states:
            right, up, fwd = g.basis(st["fwd"], st.get("roll", 0.0), st.get("up", (0, 0, 1)))
            q = g.quat_from_basis(right, up, fwd)
            if prev_q and sum(a * b for a, b in zip(q, prev_q)) < 0:
                q = tuple(-a for a in q)
            prev_q = q
            cam["pos"].append(list(st["pos"])); cam["quat"].append(list(q)); cam["fwd"].append(list(fwd)); cam["up"].append(list(up))
            cam["focal"].append(st["focal"]); cam["roll"].append(st.get("roll", 0.0))
        focus = s.get("focus", ctx.subject)
        s.setdefault("fstop", d.get("fstop"))            # None = not chosen: built at f/2.8, not named in the prompt
        fstop = float(s["fstop"] or 2.8)
        focus_path = None
        if isinstance(focus, list) and focus and isinstance(focus[0], dict):     # timed focus pulls
            keys = sorted(focus, key=lambda k: float(k.get("t", s["start"])))
            for k in keys:
                k.setdefault("t", s["start"])

            def fpoint(ref, t, fi=0):
                pill = isinstance(ref, str) and W.cast.get(ref, {}).get("kind") == "pill"
                p = W.point(ref, t, EYE if pill else 0.5)
                if pill:                                 # the face, not the axis inside the head: a head radius toward the lens
                    c0 = cam["pos"][fi]
                    dv = [c0[j] - p[j] for j in range(3)]
                    L = math.sqrt(sum(x * x for x in dv))
                    rr = 0.9 * float(W.cast[ref].get("radius", PILL_RADIUS))
                    if L > rr + 0.05:
                        p = [p[j] + dv[j] / L * rr for j in range(3)]
                return p
            focus_path = []
            for fi_, f in enumerate(frames):
                t = f / fps
                fpoint_ = lambda ref, t, _fi=fi_: fpoint(ref, t, _fi)
                cur = max((j for j, k in enumerate(keys) if float(k["t"]) <= t + 1e-9), default=0)
                p = fpoint_(keys[cur]["on"], t)
                if cur > 0:
                    pull = float(keys[cur].get("pull", 0.3))
                    u = (t - float(keys[cur]["t"])) / pull if pull > 1e-6 else 1.0
                    if u < 1.0:
                        u = u * u * (3 - 2 * u)
                        p = g.lerp3(fpoint_(keys[cur - 1]["on"], t), p, u)
                focus_path.append(list(p))
        out["shots"].append({
            "index": i + 1, "name": s["name"], "mode": s["mode"], "start": s["start"], "end": s["end"],
            "f0": f0 + 1, "f1": f1, "lens": s["lens"], "sensor": s["sensor"],
            "sensor_width": g.SENSORS[s["sensor"]][0], "subject": ctx.subject, "focus": focus,
            "fstop": fstop, "focus_path": focus_path,
            "keep": s.get("keep", [ctx.subject] if ctx.subject else []),
            "inside": s.get("inside"), "feel": s.get("feel", d.get("feel")),
            "moves": [m.get("move") or f"layer:{m.get('layer')}" for m in s.get("camera", [])],
            "cam": cam,
            **({"clearance": float(s["clearance"])} if "clearance" in s else {}),   # a shot's own lower clearance limit
        })
    return d, out
