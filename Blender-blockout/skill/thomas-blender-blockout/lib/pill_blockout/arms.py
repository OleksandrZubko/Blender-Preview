"""Schematic arms with a gun, and a head that turns on its own. Pure Python.

A pill gets `arms = [...]` in the shot file. Each arm is a rigid rod from the shoulder in the
pill's own colour, with a black gun at its end. It only aims: no other body motion.

  arms = [
    {hand = "right", gun = "pistol", aim = [
      {t = 0.0, at = "guard"},                          # cast id (chest height), [x, y, z] or "ahead"
      {t = 13.2, at = "driver", turn = 0.6},          # swings over `turn` seconds (default 0.35)
    ]},
    {hand = "left", gun = "none", length = 0.5, aim = [...]},   # a bare arm: the second hand on a long gun
  ]

Optional per arm: `color` (gun colour, default "black"), `length` (arm, default 0.62 m),
`shoulder` (fraction of pill height, default 0.70), `shoulder_out` (metres from the body axis, default 0.17; more reaches out, e.g. over a car door), `support = N` (this hand holds the fore-end of arm N's gun, for a two-handed long gun), `show = [t0, t1]` (the arm only exists then, or several windows `[[t0, t1], [t2, t3]]`), `gun_size` (slide or receiver [x, y, z]), `grip_size`.
Guns: pistol, revolver, smg, rifle, shotgun, machine_gun, none. Each is a slide or receiver with
a raked grip under its rear, held at the end of the arm.

A pill can also get `look = [...]`: its head (the top of the capsule, with the eye dot) turns on
its own, the body and the arms stay where they are:

  look = [{t = 0.0, at = "ahead"}, {t = 1.2, at = "boss", turn = 0.25}, {t = 3.0, at = "guard"}]

`at` is a cast id, [x, y] or "ahead" (along the body). A look key can also carry `tilt = 30`: the head
tips up that many degrees (negative = down), for someone looking up at a ceiling or down at a desk. Arms also take "raised" (pointing up to the sky). The head turns at most 85 degrees off the body.

Hands and free poses: `gun = "hand"` puts a small block in the pill's colour at the end of the
rod, as the hand. A key's `at` can also be `{dir = [right, forward, up]}`: a direction in the
body's own frame (right is mirrored for the left hand, so one key works for both arms), which
follows the body when it turns, sits, leans or lies down. Shoulders follow a leaning or lying body.
`reach = true` on an arm: when its target (a cast id or a point) is nearer than the arm is long, the
rod ends on the target (`reach_stop` metres short of its centre, default 0.06) and the spare length
hides inside the body, so a hand rests on a prop and never passes through it.

`apply(d, S)` runs after solve: it adds arm and gun boxes (yaw and pitch per frame) to S["cast"]
and a per-frame `head_yaw` to pills with `look`, which the Blender builder splits off as a head.
`describe(c, name_of)` gives the prompt sentences for a pill's arms and head turns.
"""
import math
from . import geom as g

ARM_LENGTH = 0.62
ARM_THICK = 0.085
GUN_SIZE = {"pistol": [0.04, 0.21, 0.05], "revolver": [0.04, 0.26, 0.05], "rifle": [0.06, 0.85, 0.08],
            "shotgun": [0.06, 0.95, 0.07], "smg": [0.05, 0.36, 0.07],
            "machine_gun": [0.08, 1.05, 0.12]}                                # the slide or receiver
GRIP = {"pistol": [0.034, 0.055, 0.115], "revolver": [0.034, 0.055, 0.11], "rifle": [0.04, 0.06, 0.12],
        "shotgun": [0.04, 0.06, 0.11], "smg": [0.04, 0.06, 0.13],
        "machine_gun": [0.045, 0.07, 0.14]}                                  # hangs under the rear, raked back
GUN_WORDS = {"pistol": "a black pistol", "revolver": "a black revolver", "rifle": "a black rifle",
             "shotgun": "a black shotgun", "smg": "a black submachine gun", "machine_gun": "a black machine gun"}
HAND_SIZE = [0.12, 0.13, 0.12]
STICK_SIZE = [0.025, 0.42, 0.025]     # gun = "stick": a thin stick held in the hand, continuing the line of the arm (drumsticks, a wand, a baton)
GRIP_RAKE = 16.0
SHOULDER_OUT = 0.17
SHOULDER = 0.70            # below the head split in bscene (HEAD_SPLIT 0.84, head from 0.77)
HEAD_MAX = 85.0
EYE = 0.93


class ArmError(ValueError):
    pass


def _ease(u):
    u = g.clamp(u, 0.0, 1.0)
    return u * u * u * (u * (u * 6 - 15) + 10)


def _target(S_cast, ref, i):
    if isinstance(ref, str):
        c = S_cast.get(ref)
        if c is None:
            raise ArmError(f"an arm or a look aims at unknown cast id '{ref}'")
        p = c["pos"][i]
        if c["kind"] == "pill":
            return (p[0], p[1], p[2] + c["height"] * 0.72)
        sz = c.get("size") or [0.5, 0.5, 0.5]
        return (p[0], p[1], p[2] + sz[2] * 0.5)
    r = list(ref) + [1.3]
    return (float(r[0]), float(r[1]), float(r[2]))


def _body(heading, tilt, v):
    """A vector in the body's frame (right, forward, up) as a world vector, for a body that may
    lean or lie down: tilt = (pitch nose up, roll right side down), as the Blender builder turns it."""
    x, y, z = float(v[0]), float(v[1]), float(v[2])
    if tilt:
        pr, rr = math.radians(tilt[0]), math.radians(tilt[1])
        y, z = y * math.cos(pr) - z * math.sin(pr), y * math.sin(pr) + z * math.cos(pr)
        x, z = x * math.cos(rr) + z * math.sin(rr), -x * math.sin(rr) + z * math.cos(rr)
    r, f = g.compass_dir(heading + 90), g.compass_dir(heading)
    return (r[0] * x + f[0] * y, r[1] * x + f[1] * y, z)


def _point(S_cast, ref, i, origin, heading, side=1.0, tilt=None):
    """Where a key points from `origin`: "ahead" = along the body, 5 m out, slightly down."""
    if isinstance(ref, dict):                 # {dir = [right, forward, up]} in the body's own frame
        dv = ref.get("dir")
        if not dv or len(dv) != 3:
            raise ArmError("an arm key `at = {dir = [right, forward, up]}` needs three numbers")
        w = g.norm(_body(heading, tilt, (side * float(dv[0]), dv[1], dv[2])))
        return (origin[0] + w[0] * 5.0, origin[1] + w[1] * 5.0, origin[2] + w[2] * 5.0)
    if ref in ("ahead", "raised"):
        f = g.compass_dir(heading)
        k, up = (5.0, -0.4) if ref == "ahead" else (2.0, 3.0)        # raised: 55 degrees up to the sky
        return (origin[0] + f[0] * k, origin[1] + f[1] * k, origin[2] + up)
    return _target(S_cast, ref, i)


def _when(d, t):
    if isinstance(t, (int, float)):
        return float(t)
    raise ArmError(f"arm or look time '{t}': use seconds")


def _keys(c, keys, what):
    keys = sorted(keys or [], key=lambda a: _when(None, a.get("t", 0.0)))
    if not keys:
        raise ArmError(f"cast '{c['id']}': {what} needs keys")
    for a in keys:
        if "at" not in a:
            raise ArmError(f"cast '{c['id']}': every {what} key needs `at`")
    return keys, [_when(None, a.get("t", 0.0)) for a in keys]


def _up(pitch, yaw):
    pr = math.radians(pitch)
    return g.rot_z((0.0, -math.sin(pr), math.cos(pr)), -yaw)


def _head(c, sc, S_cast, fps, n):
    keys, times = _keys(c, c["look"], "look")
    H = sc["height"]
    out = []
    for i in range(n):
        t = i / fps
        p, h = sc["pos"][i], sc["head"][i]
        eye = (p[0], p[1], p[2] + H * EYE)

        def yaw_for(k):
            q = _point(S_cast, keys[k]["at"], i, eye, h)
            v = g.sub(q, eye)
            want = g.compass_of(v) if math.hypot(v[0], v[1]) > 0.05 else h
            return h + g.clamp(g.ang_diff(h, want), -HEAD_MAX, HEAD_MAX)    # relative to the body, clamped
        cur = max((j for j, kt in enumerate(times) if kt <= t + 1e-9), default=0)
        y = yaw_for(cur)
        if cur > 0:
            turn = float(keys[cur].get("turn", 0.3))
            u = (t - times[cur]) / turn if turn > 1e-6 else 1.0
            if u < 1.0:
                y0 = yaw_for(cur - 1)
                y = y0 + g.ang_diff(y0, y) * _ease(u)
        out.append(y % 360)
    return out


def _head_tilt(c, fps, n):
    """look keys may carry `tilt` = degrees the head tips up (+) or down (-), eased over the key's `turn`."""
    keys, times = _keys(c, c["look"], "look")
    vals = [float(k.get("tilt", 0.0)) for k in keys]
    out = []
    for i in range(n):
        t = i / fps
        cur = max((j for j, kt in enumerate(times) if kt <= t + 1e-9), default=0)
        v = vals[cur]
        if cur > 0:
            turn = float(keys[cur].get("turn", 0.3))
            u = (t - times[cur]) / turn if turn > 1e-6 else 1.0
            if u < 1.0:
                v = vals[cur - 1] + (v - vals[cur - 1]) * _ease(u)
        out.append(g.clamp(v, -60.0, 60.0))
    return out


def apply(d, S):
    """Add arm and gun boxes, and head turns, to the solved timeline."""
    S_cast = {c["id"]: c for c in S["cast"]}
    fps, n = S["fps"], S["frames"]
    from .solve import PALETTE as palette
    for c in d["cast"]:
        if c.get("kind") != "pill":
            continue
        sc = S_cast[c["id"]]
        if c.get("look"):
            sc["head_yaw"] = _head(c, sc, S_cast, fps, n)
            if any("tilt" in k for k in c["look"]):
                sc["head_pitch"] = _head_tilt(c, fps, n)
        if not c.get("arms"):
            continue
        H = sc["height"]
        fore = {}                                     # per arm: where its gun's fore-end is, frame by frame
        for k, arm in enumerate(c["arms"]):
            hand = arm.get("hand", "right" if k == 0 else "left")
            side = 1.0 if hand == "right" else -1.0
            L = float(arm.get("length", ARM_LENGTH))
            AT = float(arm.get("thick", ARM_THICK))      # arm rod thickness, per arm
            gun = arm.get("gun", "pistol")
            if gun not in ("none", "hand", "stick") and gun not in GUN_SIZE:
                raise ArmError(f"cast '{c['id']}': unknown gun '{gun}', have {sorted(GUN_SIZE) + ['none', 'hand', 'stick']}")
            gsz = list(arm.get("gun_size", HAND_SIZE if gun == "hand" else STICK_SIZE if gun == "stick" else GUN_SIZE.get(gun, GUN_SIZE["pistol"])))
            sup = arm.get("support")                 # support = N: this hand holds the fore-end of arm N's gun (two-handed)
            if sup is not None and int(sup) not in fore:
                raise ArmError(f"cast '{c['id']}': arm {k + 1} supports arm {sup}, which must come earlier and hold a gun")
            keys, times = _keys(c, arm.get("aim") or [{"t": 0.0, "at": "ahead"}], f"arm {k + 1} aim")
            sh_frac = float(arm.get("shoulder", SHOULDER))
            grip = list(arm.get("grip_size", GRIP.get(gun, GRIP["pistol"])))
            if sup is not None:                       # arm length = mean shoulder to fore-end distance
                ds = []
                for i in range(n):
                    p0, h0 = sc["pos"][i], sc["head"][i]
                    r0 = g.compass_dir(h0 + 90)
                    sh0 = (p0[0] + r0[0] * float(arm.get("shoulder_out", SHOULDER_OUT)) * side, p0[1] + r0[1] * float(arm.get("shoulder_out", SHOULDER_OUT)) * side, p0[2] + H * float(arm.get("shoulder", SHOULDER)))
                    ds.append(math.dist(sh0, fore[int(sup)][i]))
                L = sum(ds) / len(ds)
            arm_e = {"pos": [], "head": [], "tilt": []}
            fl = []
            gun_e = {"pos": [], "head": [], "tilt": []}
            grip_e = {"pos": [], "head": [], "tilt": []}
            for i in range(n):
                t = i / fps
                p, h = sc["pos"][i], sc["head"][i]
                tl = sc["tilt"][i] if sc.get("tilt") else None
                sh = g.add(p, _body(h, tl, (float(arm.get("shoulder_out", SHOULDER_OUT)) * side, 0.0, H * sh_frac)))
                cur = max((j for j, kt in enumerate(times) if kt <= t + 1e-9), default=0)
                dirn = g.norm(g.sub(_point(S_cast, keys[cur]["at"], i, sh, h, side, tl), sh))
                blend = None
                if sup is not None:
                    dirn = g.norm(g.sub(fore[int(sup)][i], sh))
                elif cur > 0:
                    turn = float(keys[cur].get("turn", 0.35))
                    u = (t - times[cur]) / turn if turn > 1e-6 else 1.0
                    if u < 1.0:
                        prev = g.norm(g.sub(_point(S_cast, keys[cur - 1]["at"], i, sh, h, side, tl), sh))
                        blend = _ease(u)
                        dirn = g.slerp(prev, dirn, blend)
                Lr = L
                if arm.get("reach") and sup is None:      # reach = true: the rod ends on its target, never through it
                    stop = float(arm.get("reach_stop", 0.06))
                    def far(k):
                        ref = keys[k]["at"]
                        if isinstance(ref, dict) or ref in ("ahead", "raised"):
                            return L
                        return min(L, max(0.08, math.dist(sh, _point(S_cast, ref, i, sh, h, side, tl)) - stop))
                    Lr = far(cur)
                    if blend is not None:
                        f0 = far(cur - 1)
                        Lr = f0 + (Lr - f0) * blend
                yaw = g.compass_of(dirn)
                pitch = math.degrees(math.asin(g.clamp(dirn[2], -1.0, 1.0)))
                up = _up(pitch, yaw)                                          # the box's local up after pitch and yaw
                hand_p = g.add(sh, g.mul(dirn, Lr))
                slide = g.add(g.add(hand_p, g.mul(dirn, gsz[1] / 2 - 0.05)), g.mul(up, AT / 2 + gsz[2] / 2 - 0.01))
                fl.append(g.add(slide, g.mul(dirn, gsz[1] * 0.3)))
                gp = pitch - GRIP_RAKE                                        # nose down = the butt rakes back
                gup = _up(gp, yaw)
                grip_c = g.add(g.add(slide, g.mul(dirn, -gsz[1] / 2 + grip[1] / 2 + 0.01)),
                               g.mul(up, -gsz[2] / 2))
                grip_c = g.add(grip_c, g.mul(gup, -grip[2] / 2 + 0.01))
                if gun in ("hand", "stick"):
                    slide = g.add(hand_p, g.mul(dirn, gsz[1] / 2 - 0.02))
                for e, centre, hz, u, pt in ((arm_e, g.sub(hand_p, g.mul(dirn, L / 2)), AT, up, pitch),
                                             (gun_e, slide, gsz[2], up, pitch),
                                             (grip_e, grip_c, grip[2], gup, gp)):
                    e["pos"].append(list(g.sub(centre, g.mul(u, hz / 2))))
                    e["head"].append(yaw)
                    e["tilt"].append([pt, 0.0])
            if gun not in ("none", "hand", "stick"):
                fore[k] = fl
            gcol = arm.get("color", "black")
            if gcol not in palette:
                raise ArmError(f"cast '{c['id']}': unknown gun colour '{gcol}'")
            vis = sc.get("vis")
            if arm.get("show"):                       # show = [t0, t1]: the arm and gun exist only then
                wins = arm["show"] if isinstance(arm["show"][0], (list, tuple)) else [arm["show"]]   # one window or several
                wins = [(float(w[0]), float(w[1])) for w in wins]
                vis = [(vis[i] if vis else True) and any(s0 <= i / fps < s1 for s0, s1 in wins) for i in range(n)]
            base = {"kind": "box", "radius": 0.0, "open": False, "moving": True, "boxes": None, "vis": vis,
                    "bo_arm_of": c["id"]}
            S["cast"].append({**base, "id": f"{c['id']}_arm_{hand}", "colors": [sc["colors"][0]],
                              "color_names": [sc["color_names"][0]], "height": AT,
                              "size": [AT, L, AT], **arm_e})
            if gun == "none":
                continue
            if gun == "hand":                         # a block in the pill's own colour, no grip
                S["cast"].append({**base, "id": f"{c['id']}_hand_{hand}", "colors": [sc["colors"][0]],
                                  "color_names": [sc["color_names"][0]], "height": gsz[2], "size": gsz, **gun_e})
                continue
            if gun == "stick":                        # one thin box, white unless `color` says otherwise
                scol = arm.get("color", "white")
                S["cast"].append({**base, "id": f"{c['id']}_stick_{hand}", "colors": [list(palette[scol])],
                                  "color_names": [scol], "height": gsz[2], "size": gsz, **gun_e})
                continue
            S["cast"].append({**base, "id": f"{c['id']}_{gun}_{hand}", "colors": [list(palette[gcol])],
                              "color_names": [gcol], "height": gsz[2], "size": gsz, **gun_e})
            S["cast"].append({**base, "id": f"{c['id']}_{gun}_{hand}_grip", "colors": [list(palette[gcol])],
                              "color_names": [gcol], "height": grip[2], "size": grip, **grip_e})


def describe(c, name_of):
    """Prompt sentences for a pill's arms (what each hand holds, where it aims) and head turns."""
    who = lambda ref: ({"ahead": "straight ahead", "raised": "up at the sky"}.get(ref) or name_of(ref)) if isinstance(ref, str) else "a point in the scene"
    out = []
    arms = c.get("arms") or []
    guns = [a for a in arms if a.get("gun", "pistol") not in ("none", "hand", "stick")]
    bare = [a for a in arms if a.get("gun", "pistol") == "none"]
    hands = [a for a in arms if a.get("gun", "pistol") == "hand"]
    sticks = [a for a in arms if a.get("gun", "pistol") == "stick"]
    for k, arm in enumerate(guns):
        hand = arm.get("hand", "right" if k == 0 else "left")
        gun = arm.get("gun", "pistol")
        keys = sorted(arm.get("aim") or [], key=lambda a: float(a.get("t", 0.0)))
        if not keys:
            continue
        held = "held in both hands" if bare else f"in the {hand} hand"
        s = f"{GUN_WORDS.get(gun, 'a black ' + gun)} {held}{', pointing' if keys[0]['at'] in ('ahead', 'raised') else ' aimed at'} {who(keys[0]['at'])}"
        for a in keys[1:]:
            s += f", {'levelled' if keys[0]['at'] == 'raised' else 'swung'} onto {who(a['at'])} at {float(a['t']):.2f} s"
        out.append(s)
    text = ""
    if out:
        text = ("The rigid rods from the capsule are the arms, the small black shape at the end the gun, and the gun points exactly "
                "where the rod points: " + "; ".join(out) + ".")
    if hands:
        text += (" " if text else "") + ("The rigid rods from the capsule are the arms and the block at the end of each is the hand: "
                                         "they show where the arms reach and when, not how the arms bend.")
    if sticks:
        text += (" " if text else "") + ("The rigid rods from the capsule are the arms and the thin pale stick at the end of each is a stick held in that hand: "
                                         "they show where the sticks strike and when, not how the arms bend.")
    looks = sorted(c.get("look") or [], key=lambda a: float(a.get("t", 0.0)))
    if looks:
        tgt = lambda ref: "straight ahead" if ref == "ahead" else f"at {who(ref)}"
        steps = [f"{tgt(looks[0]['at'])} at the start"] + [f"{tgt(a['at'])} at {float(a['t']):.2f} s" for a in looks[1:]]
        text += (" " if text else "") + ("The top of the capsule is the head and turns on its own; the head looks "
                                         + ", then ".join(steps) + ", while the body stays put.")
    return text
