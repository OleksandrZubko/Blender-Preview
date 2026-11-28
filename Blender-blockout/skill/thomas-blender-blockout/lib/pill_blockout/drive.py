"""Vehicle motion model. Pure Python.

The stand-in is a block, but how it moves is copied into the final video, so a vehicle is
not slid along its keys: its keys are waypoints with times, and this module turns them into
the motion of a real car.

- Shape and timing are separate. The route is a centripetal Catmull-Rom curve through the
  waypoints (no kinks, no overshoot).
- A driver sets the speed. Along the route the speed is capped by grip in every bend
  (v = sqrt(lateral g * radius)), then limited forward by engine power and backward by the
  brakes, so the car brakes before a corner, carries speed through it and powers out.
  Keys do not need a time. A key that has one is a story beat the car must hit: the driver
  works harder or eases off between beats to arrive on time ("effort", 1 = the limit of a
  real car). Two keys on the same spot are a stop.
- The body points along the wheelbase chord (rear axle to front axle on the curve), not along
  the instantaneous velocity, so it turns in before a corner and straightens out of it.
- Slip: a little automatic nose-in slip with lateral g, and `drift = degrees` on a key for a
  real slide. Slip runs through an underdamped spring, so a drift builds, hangs and snaps
  back with a small counter-swing.
- Weight transfer: the body rolls outward in a corner, dives under braking and squats under
  power, through a suspension spring.
- Jumps: keys marked `air = true` are airborne. Between the launch key and the landing key
  the height is a ballistic arc under real gravity, the nose follows the flight path, and the
  landing compresses and rebounds. `impact = 2` on the landing key: a hard landing (slam, one bounce, nose dig).
- `mode = "fly"` (helicopters, drones as subjects): banks into turns and pitches nose down to
  accelerate instead of rolling outward.

Returns per-frame position, compass heading, (pitch, roll) in degrees and a report of speeds
and g forces that the motion check prints and warns on.
"""
import math
from . import geom as g

G = 9.81


def pchip(xs, ys):
    """Monotone cubic interpolation (Fritsch-Carlson): smooth, never overshoots its keys."""
    n = len(xs)
    if n == 1:
        return lambda x: ys[0]
    h = [max(xs[i + 1] - xs[i], 1e-9) for i in range(n - 1)]
    d = [(ys[i + 1] - ys[i]) / h[i] for i in range(n - 1)]
    m = [0.0] * n
    m[0], m[-1] = d[0], d[-1]
    for i in range(1, n - 1):
        if d[i - 1] * d[i] > 0:
            w1, w2 = 2 * h[i] + h[i - 1], h[i] + 2 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])

    def f(x):
        if x <= xs[0]:
            return ys[0]
        if x >= xs[-1]:
            return ys[-1]
        lo, hi = 0, n - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if xs[mid] <= x: lo = mid
            else: hi = mid
        u = (x - xs[lo]) / h[lo]
        u2, u3 = u * u, u * u * u
        return ((2 * u3 - 3 * u2 + 1) * ys[lo] + (u3 - 2 * u2 + u) * h[lo] * m[lo]
                + (-2 * u3 + 3 * u2) * ys[hi] + (u3 - u2) * h[lo] * m[hi])
    return f


def gauss(vals, sigma):
    """Gaussian smoothing. The ends continue along their own slope, so a car that is already
    moving at frame 1 is not smoothed into a standing start."""
    if sigma <= 0.01 or len(vals) < 3:
        return list(vals)
    r = max(1, int(sigma * 3))
    w = [math.exp(-0.5 * (j / sigma) ** 2) for j in range(-r, r + 1)]
    tot = sum(w)
    n = len(vals)
    d0, d1 = vals[1] - vals[0], vals[-1] - vals[-2]
    pad = [vals[0] - d0 * k for k in range(r, 0, -1)] + list(vals) + [vals[-1] + d1 * k for k in range(1, r + 1)]
    return [sum(pad[i + r + j] * w[j + r] for j in range(-r, r + 1)) / tot for i in range(n)]


def spring(target, fps, omega, zeta, feed_forward=False, sub=4):
    """Follow a per-frame target with a spring. With feed_forward the damper acts on the
    relative velocity, so a steadily moving target is followed with no lag: only changes lag."""
    n = len(target)
    dt = 1.0 / fps / sub
    vel = lambda i: (target[min(i + 1, n - 1)] - target[max(i - 1, 0)]) * fps / max(min(i + 1, n - 1) - max(i - 1, 0), 1)
    y, vy, out = target[0], (vel(0) if feed_forward else 0.0), []
    for i in range(n):
        x, vx = target[i], (vel(i) if feed_forward else 0.0)
        for _ in range(sub):
            vy += (omega * omega * (x - y) + 2 * zeta * omega * (vx - vy)) * dt
            y += vy * dt
        out.append(y)
    return out


class Curve:
    """Centripetal Catmull-Rom through 2D points, addressed by distance along it."""

    def __init__(self, pts, per_seg=28):
        P = [(float(p[0]), float(p[1])) for p in pts]
        ext = [(2 * P[0][0] - P[1][0], 2 * P[0][1] - P[1][1])] + P + [(2 * P[-1][0] - P[-2][0], 2 * P[-1][1] - P[-2][1])]
        self.pts, self.cum, self.key_s = [P[0]], [0.0], [0.0]
        for i in range(len(P) - 1):
            p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]
            k = lambda a, b: max(math.hypot(b[0] - a[0], b[1] - a[1]) ** 0.5, 1e-4)
            t0 = 0.0; t1 = t0 + k(p0, p1); t2 = t1 + k(p1, p2); t3 = t2 + k(p2, p3)
            for j in range(1, per_seg + 1):
                t = t1 + (t2 - t1) * j / per_seg
                mix = lambda a, b, ta, tb: ((tb - t) / (tb - ta) * a[0] + (t - ta) / (tb - ta) * b[0],
                                            (tb - t) / (tb - ta) * a[1] + (t - ta) / (tb - ta) * b[1])
                a1, a2, a3 = mix(p0, p1, t0, t1), mix(p1, p2, t1, t2), mix(p2, p3, t2, t3)
                b1, b2 = mix(a1, a2, t0, t2), mix(a2, a3, t1, t3)
                c = mix(b1, b2, t1, t2)
                self.cum.append(self.cum[-1] + math.hypot(c[0] - self.pts[-1][0], c[1] - self.pts[-1][1]))
                self.pts.append(c)
            self.key_s.append(self.cum[-1])
        self.length = self.cum[-1]

    def at(self, s):
        s = g.clamp(s, 0.0, self.length)
        lo, hi = 0, len(self.cum) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if self.cum[mid] <= s: lo = mid
            else: hi = mid
        span = self.cum[hi] - self.cum[lo]
        u = (s - self.cum[lo]) / span if span > 1e-9 else 0.0
        a, b = self.pts[lo], self.pts[hi]
        return (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u)


PROFILES = {   # accel g, power W/kg, brake g, lateral g, top speed m/s
    "car":   dict(acc=0.60, power=150.0, brake=1.00, lat=0.95, top=50.0),
    "truck": dict(acc=0.22, power=28.0, brake=0.65, lat=0.50, top=30.0),
    "bus":   dict(acc=0.20, power=24.0, brake=0.65, lat=0.50, top=27.0),
    "fly":   dict(acc=0.50, power=1e9, brake=0.60, lat=1.20, top=75.0),
}
PERF = {       # per vehicle `perf`: tuned performance on top of the style's body
    "sports":  dict(acc=0.85, power=260.0, brake=1.15, lat=1.10, top=65.0),     # supercar: 0 to 100 km/h in about 3.3 s
    "pursuit": dict(acc=0.72, power=200.0, brake=1.05, lat=1.00, top=60.0),     # police interceptor
}


def _schedule(C, keys, node_of, fps, n, prof, pace):
    """Distance along the route for every frame, the real time of every key, and a report."""
    L = C.length
    N = max(int(L / 0.5) + 1, 8)
    ds = L / (N - 1)
    idx = lambda x: int(g.clamp(round(x / ds), 0, N - 1))
    th, prev = [], None
    for i in range(N):
        a, b = C.at(max(i * ds - 1.5, 0.0)), C.at(min(i * ds + 1.5, L))
        h = math.atan2(b[0] - a[0], b[1] - a[1])
        prev = h if prev is None else prev + (h - prev + math.pi) % (2 * math.pi) - math.pi
        th.append(prev)
    kap = gauss([abs(th[min(i + 1, N - 1)] - th[max(i - 1, 0)]) / (ds * max(min(i + 1, N - 1) - max(i - 1, 0), 1)) for i in range(N)], 1.5)

    marks = []                                    # one per route node
    for k, j in zip(keys, node_of):
        if marks and marks[-1]["node"] == j:
            marks[-1]["hold"] = True
            marks[-1]["leave"] = k.get("t")
            marks[-1]["keys"].append(k)
        else:
            marks.append({"node": j, "s": C.key_s[j], "arrive": k.get("t"), "leave": k.get("t"), "hold": False,
                          "keys": [k], "v": k.get("v"), "air": bool(k.get("air")), "drift": bool(k.get("drift")),
                          "wait": float(k.get("wait", 0.0)), "crash": bool(k.get("crash")), "after": k.get("after"),
                          "slide": bool(k.get("slide"))})
    if marks[0]["arrive"] is None:
        marks[0]["arrive"] = marks[0]["leave"] = 0.0
    latm, pin, airs = [1.0] * N, [1e9] * N, [False] * N
    for q, m in enumerate(marks):
        lo = idx((marks[q - 1]["s"] + m["s"]) / 2) if q else 0
        hi = idx((m["s"] + marks[q + 1]["s"]) / 2) if q < len(marks) - 1 else N - 1
        if m["drift"]:
            for i in range(lo, hi + 1): latm[i] = 1.2
        if m["slide"]:                             # skidding, not cornering: only friction slows it
            for i in range(lo, hi + 1): latm[i] = 400.0
        if m["v"] is not None:
            for i in range(max(idx(m["s"]) - 1, 0), min(idx(m["s"]) + 2, N)): pin[i] = float(m["v"])
        if m["air"]:
            a = idx(marks[q - 1]["s"]) if q else 0
            b = idx(marks[q + 1]["s"]) if q < len(marks) - 1 else N - 1
            for i in range(a + 1, b + 1): airs[i] = True
    dur = n / fps
    eff = [pace] * N
    v = [0.0] * N

    def run(i0, i1, v0, v1):
        """Speed over samples i0..i1 for the current efforts. v0 / v1: None = free, else pinned."""
        cap = []
        for i in range(i0, i1 + 1):
            e = eff[i]
            c = min(prof["top"] * min(math.sqrt(e), 1.0), math.sqrt(e * latm[i] * prof["lat"] * G / max(kap[i], 1e-4)), pin[i])
            cap.append(1e9 if airs[i] else c)
        w = list(cap)
        w[0] = min(w[0], cap[0]) if v0 is None else v0
        if w[0] > 1e8: w[0] = prof["top"]
        for k in range(len(w) - 1):
            i = i0 + k
            a = 0.0 if airs[i] and airs[i + 1] else eff[i] * min(prof["acc"] * G, prof["power"] / max(w[k], 1.0))
            w[k + 1] = min(w[k + 1], math.sqrt(w[k] ** 2 + 2 * a * ds))
        if v1 is not None:
            w[-1] = v1
        for k in range(len(w) - 2, -1, -1):
            i = i0 + k
            a = 0.0 if airs[i] and airs[i + 1] else eff[i] * prof["brake"] * G * (0.8 if latm[i] > 100 else 1.0)
            w[k] = min(w[k], math.sqrt(w[k + 1] ** 2 + 2 * a * ds))
        return w

    def times(w):
        t = [0.0]
        for k in range(len(w) - 1):
            t.append(t[-1] + 2 * ds / max(w[k] + w[k + 1], 0.08))
        return t

    legs, start = [], 0
    for q in range(1, len(marks)):
        if marks[q]["hold"] or marks[q]["crash"] or q == len(marks) - 1:
            legs.append((start, q)); start = q
    tS = [0.0] * N                                 # time at every route sample
    late, efforts, key_time = [], [], {}
    clock = marks[0]["leave"] if marks[0]["hold"] and marks[0]["leave"] is not None else marks[0]["arrive"]
    key_time[0] = (marks[0]["arrive"], clock)
    for (qa, qb) in legs:
        i0, i1 = idx(marks[qa]["s"]), idx(marks[qb]["s"])
        if i1 - i0 < 6:                             # a nudge of a metre or two: no driving to solve
            tgt = next((marks[q]["arrive"] for q in range(qb, qa, -1) if marks[q]["arrive"] is not None), None)
            if marks[qb]["after"] is not None:
                tgt = clock + float(marks[qb]["after"])
            arrive = max(tgt if tgt is not None else clock + (marks[qb]["s"] - marks[qa]["s"]) / 2.0, clock + 0.04)
            for k in range(i0, i1 + 1):
                tS[k] = clock + (arrive - clock) * ((k - i0) / max(i1 - i0, 1))
                v[k] = 0.0
            for q in range(qa + 1, qb + 1):
                key_time[q] = (arrive, arrive)
            leave = arrive
            if marks[qb]["hold"]:
                leave = max(arrive, marks[qb]["leave"]) if marks[qb]["leave"] is not None else arrive + marks[qb]["wait"]
            key_time[qb] = (arrive, leave)
            clock = leave
            continue
        last = qb == len(marks) - 1
        parks = marks[qb]["hold"] or (last and (marks[qb]["arrive"] is None or marks[qb]["arrive"] < dur - 0.05))
        v0 = 0.0 if marks[qa]["hold"] or marks[qa]["crash"] or marks[qa]["v"] == 0 else None
        v1 = None if marks[qb]["crash"] else 0.0 if parks else None      # a crash arrives at speed and stops dead
        anchors = [(i0, clock)]
        for q in range(qa + 1, qb + 1):                # `after` = seconds after the previous timed key
            if marks[q]["after"] is not None and anchors[-1][0] == idx(marks[q - 1]["s"]):
                marks[q]["arrive"] = anchors[-1][1] + float(marks[q]["after"])
            if marks[q]["arrive"] is not None:
                anchors.append((idx(marks[q]["s"]), marks[q]["arrive"]))
        stretches = [(anchors[k][0], anchors[k + 1][0], anchors[k + 1][1] - anchors[k][1]) for k in range(len(anchors) - 1)
                     if anchors[k + 1][0] > anchors[k][0]]
        es = [pace] * len(stretches)
        for it in range(14):
            for (a, b, _), e in zip(stretches, es):
                for i in range(a, b + (1 if b == i1 else 0)): eff[i] = e
            if stretches:
                for i in range(stretches[-1][1], i1 + 1): eff[i] = es[-1]
            w = run(i0, i1, v0, v1)
            tt = times(w)
            if not stretches:
                break
            for k, (a, b, want) in enumerate(stretches):
                got = tt[b - i0] - tt[a - i0]
                es[k] = g.clamp(es[k] * (got / max(want, 0.05)) ** 2, 0.002, 4.0)
        for k in range(i0, i1 + 1):
            v[k] = w[k - i0]; tS[k] = clock + tt[k - i0]
        for k, (a, b, want) in enumerate(stretches):
            got = tt[b - i0] - tt[a - i0]
            t_at = clock + tt[b - i0]
            efforts.append((round(es[k], 2), round(clock + tt[a - i0], 2), round(t_at, 2)))
            if got - want > 0.12:
                late.append({"at": round(clock + tt[a - i0] + want, 2), "by": round(got - want, 2)})
        for q in range(qa + 1, qb + 1):
            ta = tS[idx(marks[q]["s"])]
            key_time[q] = (ta, ta)
        arrive = tS[i1]
        leave = arrive
        if marks[qb]["hold"]:
            leave = max(arrive, marks[qb]["leave"]) if marks[qb]["leave"] is not None else arrive + marks[qb]["wait"]
        key_time[qb] = (arrive, leave)
        clock = leave
    # distance for every frame
    s_f, leg_spans = [], []
    for (qa, qb) in legs:
        i0, i1 = idx(marks[qa]["s"]), idx(marks[qb]["s"])
        if i1 > i0:
            leg_spans.append((i0, i1))
    for f in range(n):
        t = f / fps
        x = marks[0]["s"]
        for (i0, i1) in leg_spans:
            if t >= tS[i1]:
                x = i1 * ds
            elif t > tS[i0]:
                lo, hi = i0, i1
                while hi - lo > 1:
                    mid = (lo + hi) // 2
                    if tS[mid] <= t: lo = mid
                    else: hi = mid
                x = (lo + (t - tS[lo]) / max(tS[hi] - tS[lo], 1e-6)) * ds
                break
            else:
                break
        s_f.append(x)
    T = []                                         # the real time of every key, in key order
    q = -1
    for k, j in zip(keys, node_of):
        if q < 0 or marks[q]["node"] != j:
            q += 1
            T.append(key_time.get(q, (0.0, 0.0))[0])
        else:
            T.append(key_time.get(q, (0.0, 0.0))[1])
    for i in range(1, len(T)):
        if T[i] <= T[i - 1]:
            T[i] = T[i - 1] + 1e-3
    skid = [(i * ds) for i in range(N) if latm[i] > 100]
    return s_f, T, {"skid": (min(skid), max(skid)) if skid else None,
                    "effort": max([e[0] for e in efforts], default=round(pace, 2)),
                    "effort_at": max(efforts, default=(0, 0, 0))[1:], "late": late}


def drive(keys, fps, n, ground=None, length=4.6, mode="drive", style="car", pace=0.7, top=None, perf=None):
    """keys, in route order: [{"t": seconds or None, "p": (x, y, z), "zgiven": bool, "face": number or None,
    "drift": deg or None, "air": bool, "v": m/s or None, "wait": s}].
    Returns (pos, head, tilt, report) or None when the keys never move."""
    keys = [dict(k) for k in keys]
    nodes, node_of = [], []
    for k in keys:
        xy = (k["p"][0], k["p"][1])
        if not nodes or math.hypot(xy[0] - nodes[-1][0], xy[1] - nodes[-1][1]) > 1e-3:
            nodes.append(xy)
        node_of.append(len(nodes) - 1)
    if len(nodes) < 2:
        return None
    C = Curve(nodes)
    prof = dict(PROFILES["fly" if mode == "fly" else style if style in PROFILES else "car"])
    if perf:                                     # perf = "sports" (a fast sports car) or a dict of overrides
        prof.update(PERF[perf] if isinstance(perf, str) else {k: float(x) for k, x in perf.items() if k in prof})
    if top:
        prof["top"] = float(top)
    s_raw, T, sched = _schedule(C, keys, node_of, fps, n, prof, pace)
    for k, t in zip(keys, T):
        k["t"] = t
    s = gauss(s_raw, 0.05 * fps)
    v = gauss([(s[min(i + 1, n - 1)] - s[max(i - 1, 0)]) * fps / max(min(i + 1, n - 1) - max(i - 1, 0), 1) for i in range(n)], 0.06 * fps)
    xy = [C.at(x) for x in s]
    # ---- heading along the wheelbase chord, unwrapped
    wb = 0.6 * length
    raw, prev = [], None
    for x in s:
        a, b = C.at(max(x - wb / 2, 0.0)), C.at(min(x + wb / 2, C.length))
        h = g.compass_of((b[0] - a[0], b[1] - a[1], 0.0)) if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-4 else (prev or 0.0)
        prev = h if prev is None else prev + g.ang_diff(prev, h)
        raw.append(prev)
    yaw_rate = gauss([(raw[min(i + 1, n - 1)] - raw[max(i - 1, 0)]) * fps / max(min(i + 1, n - 1) - max(i - 1, 0), 1) for i in range(n)], 0.08 * fps)
    a_lat = [v[i] * math.radians(yaw_rate[i]) for i in range(n)]            # positive = turning right
    a_long = gauss([(v[min(i + 1, n - 1)] - v[max(i - 1, 0)]) * fps / max(min(i + 1, n - 1) - max(i - 1, 0), 1) for i in range(n)], 0.08 * fps)

    # ---- height: explicit keys, ballistic jumps, or the ground under the car
    air = [bool(k.get("air")) for k in keys]
    jumps, airborne, vz = [], [False] * n, [0.0] * n
    if any(k["zgiven"] for k in keys) or any(air):
        solid = [(k["t"], k["p"][2]) for k, a in zip(keys, air) if not a]
        zfun = pchip([p[0] for p in solid], [p[1] for p in solid])
        z = [zfun(f / fps) for f in range(n)]
        i = 0
        while i < len(keys):
            if air[i]:
                a = i - 1
                while i < len(keys) and air[i]:
                    i += 1
                b = min(i, len(keys) - 1)
                if a >= 0 and not air[b]:
                    ta, tb, za, zb = keys[a]["t"], keys[b]["t"], keys[a]["p"][2], keys[b]["p"][2]
                    dur = tb - ta
                    vz0 = (zb - za + 0.5 * G * dur * dur) / dur
                    fa, fb = int(math.ceil(ta * fps)), min(int(math.floor(tb * fps)), n - 1)
                    for f in range(max(fa, 0), fb + 1):
                        tau = f / fps - ta
                        z[f] = za + vz0 * tau - 0.5 * G * tau * tau
                        vz[f] = vz0 - G * tau
                        airborne[f] = True
                    vh = max(v[min(max(fa, 0), n - 1)], 0.1)
                    jumps.append({"t": round(ta, 2), "airtime": round(dur, 2), "distance": round(vh * dur, 1),
                                  "apex": round(vz0 * vz0 / (2 * G), 2) if vz0 > 0 else 0.0,
                                  "launch_angle": round(math.degrees(math.atan2(vz0, vh)), 1),
                                  "land_vz": round(vz0 - G * dur, 1), "land_frame": fb,
                                  "impact": float(keys[b].get("impact", 1.0))})
            else:
                i += 1
    elif ground:
        z, zs = [], None
        for p in xy:
            gz = ground(p[0], p[1])
            zs = gz if zs is None or abs(gz - zs) > 1.0 else zs + (gz - zs) * min(1.0, 14.0 / fps)
            z.append(zs)
    else:
        z = [keys[0]["p"][2]] * n

    # ---- slip: automatic with lateral g, plus keyed drifts, through an underdamped spring
    fly = mode == "fly"
    target = [0.0] * n
    if any(k.get("drift") for k in keys):
        vals = []
        for k in keys:
            d = float(k.get("drift") or 0.0)
            if d:
                f0 = int(g.clamp(k["t"] * fps, 0, n - 1)); w = int(0.4 * fps)
                turn = sum(yaw_rate[max(f0 - w, 0):min(f0 + w, n - 1) + 1])
                d = abs(d) * (1.0 if turn >= 0 else -1.0) if "drift_side" not in k else abs(d) * (1.0 if k["drift_side"] == "right" else -1.0)
            vals.append(d)
        dfun = pchip(T, vals)
        target = [dfun(f / fps) for f in range(n)]
    if not fly:
        target = [target[i] + g.clamp(2.0 * a_lat[i] / G, -5.0, 5.0) * (0.0 if airborne[i] else 1.0) for i in range(n)]
    slip = spring(target, fps, 7.0, 0.5)
    head = [raw[i] + slip[i] for i in range(n)]

    # ---- `face` on keys overrides the heading around those keys (parked angles, spins, stops)
    faces = [(k["t"], float(k["face"])) for k in keys if isinstance(k.get("face"), (int, float))]
    if faces:
        wfun = pchip(T, [1.0 if isinstance(k.get("face"), (int, float)) else 0.0 for k in keys])
        for f in range(n):
            t = f / fps
            w = g.clamp(wfun(t), 0.0, 1.0)
            if t <= T[0] and isinstance(keys[0].get("face"), (int, float)): w = 1.0
            if t >= T[-1] and isinstance(keys[-1].get("face"), (int, float)): w = 1.0
            if w <= 1e-4:
                continue
            before = [x for x in faces if x[0] <= t]
            after = [x for x in faces if x[0] > t]
            if before and after:
                (t0, f0), (t1, f1) = before[-1], after[0]
                u = (t - t0) / max(t1 - t0, 1e-6)
                val = f0 + g.ang_diff(f0, f1) * (u * u * (3 - 2 * u))
            else:
                val = (before[-1] if before else after[0])[1]
            head[f] = head[f] + g.ang_diff(head[f] % 360.0, val % 360.0) * (w * w * (3 - 2 * w))
        head = gauss(head, 0.05 * fps)

    # ---- body: roll and pitch from the g forces through a suspension spring
    if fly:
        pitch_t = [g.clamp(-7.0 * a_long[i] / G, -14.0, 14.0) for i in range(n)]
        roll_t = [g.clamp(math.degrees(math.atan(a_lat[i] / G)) * 0.7, -28.0, 28.0) for i in range(n)]
    else:
        # on a slope (a ramp, a rising bridge leaf) the body lies along the road surface
        grade = gauss([math.degrees(math.atan((z[min(i + 1, n - 1)] - z[max(i - 1, 0)]) * fps
                                               / max(min(i + 1, n - 1) - max(i - 1, 0), 1) / v[i])) if v[i] > 2.0 else 0.0
                       for i in range(n)], 0.04 * fps)
        pitch_t = [0.6 * math.degrees(math.atan2(vz[i], max(v[i], 1.0))) if airborne[i]
                   else grade[i] + g.clamp(2.6 * a_long[i] / G, -5.0, 4.0) for i in range(n)]
        roll_t = [0.0 if airborne[i] else g.clamp(-4.0 * a_lat[i] / G, -6.0, 6.0) for i in range(n)]
    pitch = spring(pitch_t, fps, 9.0, 0.45)
    roll = spring(roll_t, fps, 8.0, 0.5)
    for j in jumps:                                    # landing: compress, rebound, nose bobs
        imp = j.get("impact", 1.0)
        if imp <= 1.0:
            hit = min(abs(j["land_vz"]), 8.0)
            for f in range(j["land_frame"], min(j["land_frame"] + int(1.2 * fps), n)):
                tau = (f - j["land_frame"]) / fps
                z[f] -= min(0.14, 0.022 * hit) * math.exp(-4.5 * tau) * math.sin(13.0 * tau)
                pitch[f] -= 0.5 * hit * math.exp(-4.0 * tau) * math.sin(11.0 * tau)
            continue
        # impact > 1 (landing key option): a hard landing. The body slams down past the suspension,
        # bounces back up clear of it once, then settles; the nose digs in and the tail kicks.
        hit = min(abs(j["land_vz"]), 16.0)
        sq = min(0.32, 0.02 * hit) * min(imp, 2.0) / 2.0
        hop = min(0.30, 0.016 * hit) * min(imp, 2.0) / 2.0
        for f in range(j["land_frame"], min(j["land_frame"] + int(1.6 * fps), n)):
            tau = (f - j["land_frame"]) / fps
            dz = -sq * math.sin(math.pi * tau / 0.2) if tau < 0.2 else 0.0                     # slam
            if 0.2 <= tau < 0.62:
                dz += hop * math.sin(math.pi * (tau - 0.2) / 0.42)                              # bounce
            dz -= 0.3 * sq * math.exp(-5.0 * max(tau - 0.62, 0.0)) * math.sin(14.0 * max(tau - 0.62, 0.0))  # settle
            z[f] += dz
            pitch[f] -= 0.75 * hit * min(imp, 2.0) / 2.0 * math.exp(-3.2 * tau) * math.sin(9.0 * tau)

    # ---- `roll` on keys (degrees, + = onto its right side): a car tipping or rolling in a crash, eased between keys
    rolls = [(T[q], float(k["roll"])) for q, k in enumerate(keys) if isinstance(k.get("roll"), (int, float))]
    if rolls:
        for f in range(n):
            t = f / fps
            if t <= rolls[0][0]:
                continue
            before = [x for x in rolls if x[0] <= t]
            after = [x for x in rolls if x[0] > t]
            if before and after:
                (t0, r0), (t1, r1) = before[-1], after[0]
                u = (t - t0) / max(t1 - t0, 1e-6)
                val = r0 + (r1 - r0) * (u * u * (3 - 2 * u))
            else:
                val = before[-1][1]
            roll[f] = roll[f] + val
            if abs(val) > 1e-3:                        # tipping lifts the body onto its edge (half its width, eased)
                z[f] += 0.9 * math.sin(math.radians(min(abs(val), 90.0))) * 0.5
    pos = [(xy[i][0], xy[i][1], z[i]) for i in range(n)]
    crashes = [k["t"] for k in keys if k.get("crash")]
    moving = [i for i in range(n) if not airborne[i] and not any(tc - 0.3 <= i / fps <= tc + 0.5 for tc in crashes)]   # the smoothing spreads a crash about 0.2 s
    sk = sched["skid"]
    cornering = [i for i in moving if v[i] > 3.0 and abs(slip[i]) < 15.0          # a slide is not cornering
                 and not (sk and sk[0] - 1.0 <= s[i] <= sk[1] + 1.0)]
    report = {
        "top_speed": round(max(v), 1), "top_speed_kmh": round(max(v) * 3.6),
        "accel_g": round(max([a_long[i] for i in moving] or [0.0]) / G, 2),
        "brake_g": round(-min([a_long[i] for i in moving] or [0.0]) / G, 2),
        "lateral_g": round(max([abs(a_lat[i]) for i in cornering] or [0.0]) / G, 2),
        "lateral_at": round((max(cornering, key=lambda i: abs(a_lat[i])) if cornering else 0) / fps, 2),
        "max_slip": round(max(abs(x) for x in slip), 1), "jumps": jumps, "mode": mode,
        "effort": sched["effort"], "effort_at": list(sched["effort_at"]), "late": sched["late"],
        "key_times": [round(t, 2) for t in T],
    }
    return pos, [h % 360.0 for h in head], [(pitch[i], roll[i]) for i in range(n)], report
