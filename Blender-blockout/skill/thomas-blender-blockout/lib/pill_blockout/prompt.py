"""Seedance 2.5 prompt from the shot file. Pure Python.

The reference video carries camera and blocking. The prompt switches on coarse-blockout
mode, maps each colour pair to a character or prop, lists exact cut times, forbids the
stand-ins from appearing, and puts the lens and the look in words.
No em or en dashes anywhere in the output.
"""
from . import geom as g
from .camfeel import WORDS as FEEL_WORDS
from .arms import describe as describe_arms

MAX_SECONDS = 30.0      # Seedance 2.5 single generation

MOVE_WORDS = {
    "push_in": "push in", "pull_out": "pull out", "orbit": "orbit", "arc": "arc", "follow": "follow from behind",
    "lead": "lead from the front", "side_track": "side tracking", "dolly_zoom": "dolly zoom", "move_to": "reframe",
    "frame": "reframe", "crane": "crane", "locked_off": "locked off", "pan": "pan", "tilt": "tilt",
    "whip_pan": "whip pan", "track": "tracking move", "truck": "truck", "pedestal": "pedestal", "path": "dolly along a path",
    "fpv": "FPV flight", "zoom": "zoom", "crash_zoom": "crash zoom", "roll": "roll", "over_shoulder": "over the shoulder",
    "top_down": "top down", "chase": "FPV drone chase", "pursue": "drone flying its own line around the action", "layer:handheld": "handheld", "layer:speed_ramp": "speed ramp", "layer:zoom": "zoom",
    "layer:roll": "roll",
}


def _secs(t):
    return f"{t:.2f} s"


def _colours(c):
    names = c.get("colors") or [c.get("color")]
    return " and ".join(names)


def _name(c):
    if c.get("name"):
        return c["name"]
    plain = c["id"].replace("_", " ")
    return plain.capitalize() if c["kind"] == "pill" else f"the {plain}"


def camera_words(shot):
    if shot.get("camera_words"):
        return shot["camera_words"]
    words = []
    for m in shot.get("camera", []):
        key = m.get("move") or f"layer:{m.get('layer')}"
        w = MOVE_WORDS.get(key, key.replace("_", " "))
        if w not in words:
            words.append(w)
    if shot.get("shake") and "handheld" not in words:
        words.append("handheld")
    feel = shot.get("feel")
    return (", then ".join(w for w in words if w != "handheld") + (", handheld" if "handheld" in words and not feel else "")
            + (f". {FEEL_WORDS[feel][0].upper() + FEEL_WORDS[feel][1:]}" if feel in FEEL_WORDS else ""))


def lens_line(shot, solved_shot=None):
    f0 = f1 = float(shot["lens"])
    if solved_shot:
        f = solved_shot["cam"]["focal"]
        f0, f1 = f[0], f[-1]
    if abs(f1 - f0) > 0.5:
        return (f"lens travels from {f0:.0f} mm to {f1:.0f} mm on {g.SENSOR_WORDS[shot['sensor']]}: "
                f"starts {g.lens_words(f0, shot['sensor']).split(', ', 1)[1]}, ends {g.lens_words(f1, shot['sensor']).split(', ', 1)[1]}")
    words = g.lens_words(f0, shot["sensor"])
    if shot.get("fstop"):                             # a chosen f-stop decides the depth of field wording
        parts = [p for p in words.split(", ") if not any(k in p for k in ("focus", "depth of field", "soft background"))]
        words = ", ".join(parts) + ", " + fstop_words(float(shot["fstop"]))
    return words


def fstop_words(f):
    n = f"f/{f:g}"
    if f <= 2.0: return f"wide open at {n}, very shallow depth of field, the background melts into soft blur"
    if f <= 2.8: return f"shot at {n}, shallow depth of field, soft background"
    if f <= 5.6: return f"shot at {n}, moderate depth of field"
    return f"stopped down to {n}, deep focus, the background stays sharp"


def focus_line(shot, cast):
    fk = shot.get("focus")
    if not (isinstance(fk, list) and fk and isinstance(fk[0], dict)):
        return None
    def who(ref):
        ids = [ref] if isinstance(ref, str) else ref
        if ids and isinstance(ids[0], str):
            return " and ".join(next((_name(c) for c in cast if c["id"] == i), i) for i in ids)
        return "the background"
    keys = sorted(fk, key=lambda k: float(k.get("t", shot["start"])))
    out = [f"Focus starts on {who(keys[0]['on'])}"]
    out += [f"racks to {who(k['on'])} at {_secs(float(k['t']))}" for k in keys[1:]]
    return ", ".join(out) + "."


def write(d, solved=None, video_name="reference.mp4"):
    """Returns (prompt_text, references_text, warnings)."""
    warnings = []
    refs = []                                   # (tag, file, what)
    def ref_tag(file, what):
        refs.append((f"@Image{len(refs) + 1}", file, what))
        return refs[-1][0]

    L = ["@Video1 is a coarse-blockout reference. Follow it exactly for camera position, camera movement, "
         "lens perspective and cut timing, and for where each subject is, how large it is in frame, which way "
         "it faces and when it moves. Do not copy how it looks.", "", "Colour key"]
    seen_groups = set()
    for c in d["cast"]:
        if c.get("same_as") or c.get("set_piece"):   # set_piece: moving grey set, described with the place                      # a second stand-in for someone already listed (seated, then standing)
            continue
        grp = c.get("group")
        if grp:                                   # several of one kind: one line for all of them
            if (grp, c["kind"]) in seen_groups:
                continue
            seen_groups.add((grp, c["kind"]))
            members = [x for x in d["cast"] if x.get("group") == grp and x["kind"] == c["kind"]]
            role = next((x["role"] for x in members if x.get("role")), "")
            tag = next((ref_tag(x["ref"], f"{grp}, {'look' if c['kind'] == 'pill' else 'prop'}") for x in members if x.get("ref")), None)
            what = {"pill": "striped capsules", "box": "boxes", "sphere": "balls", "cylinder": "cylinders",
                    "vehicle": "block vehicles"}[c["kind"]]
            line = f"The {len(members)} {_colours(c)} {what} are {grp}" + (f", {tag}" if tag else "") + (f": {role}" if role else "") + "."
            if c["kind"] == "pill":
                line += " Each is a different person."
            elif c["kind"] == "vehicle":
                line += " The white block marks the front of each."
            L.append(line)
            continue
        tag = ref_tag(c["ref"], f"{_name(c)}, {'face and wardrobe' if c['kind'] == 'pill' else 'prop'}") if c.get("ref") else None
        who = _name(c) + (f", {tag}" if tag else "") + (f": {c['role']}" if c.get("role") else "")
        if c["kind"] == "pill":
            L.append(f"The {_colours(c)} striped capsule is {who}."
                     + (" " + arms_words if (arms_words := describe_arms(c, lambda r: next((_name(x) for x in d["cast"] if x["id"] == r), r))) else ""))
        else:
            shape = {"box": "box", "sphere": "ball", "cylinder": "cylinder", "vehicle": "block vehicle"}[c["kind"]]
            L.append(f"The {_colours(c)} {shape} is {who}." + (" The white block marks its front." if c["kind"] == "vehicle" else ""))
    place = d.get("place", {})
    if place.get("describe"):
        tag = ref_tag(place["ref"], "location") if place.get("ref") else None
        L.append(f"The grey geometry is the set: {place['describe']}" + (f" ({tag})" if tag else "") + ".")
    L += ["", "Rules",
          "The capsules carry no body motion. Give every character natural human movement that fits the action: "
          "real steps, weight shifts, gestures, head turns, breathing. Each character keeps the position, path, "
          "speed and facing of their capsule.",
          "No capsule, stripe, white dot, coloured block or grey blockout geometry may ever appear in the result.",
          "Discard the grey look completely. Lighting, colour, texture and set detail come from this text and the reference images."]
    if any(c.get("arms") for c in d["cast"]):
        L.append("The rods and the small blocks at their ends are arms and guns. Each gun points exactly where its rod points "
                 "and swings when the rod swings. Give the arms real elbows, hands and grip, but keep every aim and its timing.")
    if any(c["kind"] == "vehicle" for c in d["cast"]):
        L.append("Every vehicle keeps the path, speed, braking, drifting, body lean and timing of its block. Add what the "
                 "block cannot show: spinning and steering wheels, suspension travel, tyre smoke, sparks, lights.")
    if any(c.get("ref") and c["kind"] == "pill" for c in d["cast"]):
        L.append("Use each character reference for identity: the face for the face only, never the pose or the background.")
    shots = d["shots"]
    total = d["duration"]
    L += ["", "Timing"]
    if len(shots) == 1:
        L.append(f"One continuous shot of {_secs(total)}, no cuts.")
    else:
        cuts = ", ".join(_secs(s["start"]) for s in shots[1:])
        L.append(f"{len(shots)} shots in one clip of {_secs(total)}. Hard cuts at exactly {cuts}. Every cut matches @Video1 to the frame. No dissolves.")
    if total > MAX_SECONDS:
        warnings.append(f"sequence is {total:.1f} s, longer than one Seedance 2.5 generation ({MAX_SECONDS:.0f} s): split it")
    for i, s in enumerate(shots):
        ss = solved["shots"][i] if solved else None
        f = ss["cam"]["focal"] if ss else [s["lens"]]
        mm = f"{f[0]:.0f} mm" if abs(f[-1] - f[0]) < 0.5 else f"{f[0]:.0f} to {f[-1]:.0f} mm"
        L += ["", f"Shot {i + 1}, {_secs(s['start'])} to {_secs(s['end'])}, {mm}, {camera_words(s)}"]
        if s.get("action"):
            L.append(s["action"].strip())
        else:
            warnings.append(f"shot {i + 1} '{s['name']}' has no action text")
        fl = focus_line(s, d["cast"])
        if fl:
            L.append(fl)
        for line in sorted(s.get("dialogue", []), key=lambda x: x["t"]):
            who = next((_name(c) for c in d["cast"] if c["id"] == line["who"]), line["who"])
            L.append(f"At {_secs(line['t'])} {who} says{(' ' + line['how']) if line.get('how') else ''}: \"{line['line']}\"")
    L += ["", "Lens and look"]
    seen = []
    for i, s in enumerate(shots):
        ll = lens_line(s, solved["shots"][i] if solved else None)
        same = [j for j, (_, x) in enumerate(seen) if x == ll]
        if same:
            seen[same[0]][0].append(i + 1)
        else:
            seen.append(([i + 1], ll))
    for nums, ll in seen:
        which = "All shots" if len(nums) == len(shots) and len(shots) > 1 else ("Shot " if len(nums) == 1 else "Shots ") + ", ".join(map(str, nums))
        L.append(f"{which}: {ll}." if len(shots) > 1 else f"{ll[0].upper() + ll[1:]}.")
    if d.get("look"):
        L.append(d["look"].strip())
    if d.get("style"):
        L.append(d["style"].strip())
    w, h = (solved or {}).get("res", g.resolution(d["aspect"]))
    R = [f"@Video1  {video_name}  coarse blockout, {_secs(total)}, {w}x{h}, {d['fps']} fps, aspect {d['aspect']}"]
    R += [f"{tag}  {file}  {what}" for tag, file, what in refs]
    missing, seen = [], set()
    for c in d["cast"]:
        if c.get("same_as") or c.get("set_piece"):   # set_piece: moving grey set, described with the place
            continue
        label = c.get("group") or _name(c)
        if not c.get("ref") and label not in seen and not (c.get("group") and any(
                x.get("ref") for x in d["cast"] if x.get("group") == c["group"])):
            seen.add(label); missing.append(label)
    if missing:
        R.append("No reference image set for: " + ", ".join(missing) + " (described in words only)")
    text = "\n".join(L)
    for bad in ("—", "–"):
        if bad in text:
            warnings.append("prompt text contains a dash character from the shot file, replace it")
    return text + "\n", "\n".join(R) + "\n", warnings
