"""Blockout, run from inside the open Blender through the Blender MCP.

    import sys; sys.path.insert(0, "<skill folder>/lib")
    from pill_blockout import run
    check_is_finished = run.build("/path/to/project/shots/my_shot.toml")

Quick calls answer at once:        result = run.check(path)
Calls that start a background job  (build, video, lens, plate) return a checker. Assign it to
`check_is_finished` and the MCP call answers when the job is done. The heavy work runs in a
second, windowless Blender, so the open Blender stays free to use meanwhile.

A shot file lives in <project>/shots/<name>.toml. Everything made from it goes to
<project>/output/<name>/. Safety copies of unsaved work go to <project>/output/_safety/.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import traceback

import bpy

from . import arms, check as _check, geom, kits, prompt as _prompt, sheets, solve

BSCENE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bscene.py")
MIN_BLENDER = (5, 1)
THREADS = 4
# The running job is remembered on Blender itself, so it survives a reload of this module.
_job = bpy.app.driver_namespace.setdefault("pill_blockout_job", {"proc": None, "what": ""})


# ------------------------------------------------------------------ paths
def _abs(path):
    return os.path.abspath(os.path.expanduser(path))


def out_root(shot_path):
    base = os.path.dirname(_abs(shot_path))
    if os.path.basename(base).lower() == "shots":
        base = os.path.dirname(base)
    return os.path.join(base, "output")


def _out_dir(shot_path, name):
    p = os.path.join(out_root(shot_path), name)
    os.makedirs(p, exist_ok=True)
    return p


def _blend(out, d):
    return os.path.join(out, f"{d['name']}.blend")


# ------------------------------------------------------------------ solve and check
def _solve(path):
    path = _abs(path)
    if not os.path.exists(path):
        raise solve.ShotError(f"no shot file at {path}")
    d, S = solve.solve(path)
    try:
        arms.apply(d, S)                      # schematic arms and guns aimed per frame (pills with `arms`)
    except arms.ArmError as e:
        raise solve.ShotError(str(e))
    S["checker"] = d.get("place", {}).get("checker")   # optional checkerboard floor, drawn by bscene
    S["check_at"] = [float(t) for t in d.get("check_at") or []]   # extra moments for the contact sheets
    out = _out_dir(path, d["name"])
    res = _check.run(S)
    with open(os.path.join(out, "solved.json"), "w") as f:
        json.dump(S, f)
    txt = _check.text(res)
    with open(os.path.join(out, "check.txt"), "w") as f:
        f.write(txt + "\n")
    return d, S, res, out, txt


def _error(e):
    if isinstance(e, solve.ShotError):
        return {"status": "error", "message": f"shot file error: {e}"}
    if isinstance(e, RuntimeError):
        return {"status": "error", "message": str(e)}
    return {"status": "error", "message": traceback.format_exc()}


def check(path):
    """Solve the shot file, run the motion check and draw the plan. Under a second, no background job."""
    t = time.time()
    try:
        d, S, res, out, txt = _solve(path)
        plan = sheets.plan(S, os.path.join(out, "plan.png"))
    except Exception as e:
        return _error(e)
    return {"status": "ok", "name": d["name"], "check": txt, "plan": plan, "spots": _spots(S), "output": out,
            "seconds": round(time.time() - t, 2)}


def _spots(S):
    """The named spots of the set with their coordinates, so people can be placed before the first build."""
    return {k: [round(x, 2) for x in v] for k, v in (S.get("spots") or {}).items()}


def _write_prompt(d, S, out):
    text, refs, warns = _prompt.write(d, S)
    with open(os.path.join(out, "prompt.txt"), "w") as f:
        f.write(text)
    with open(os.path.join(out, "references.txt"), "w") as f:
        f.write(refs)
    return [f"PROMPT WARNING {w}" for w in warns]


# ------------------------------------------------------------------ background jobs
def _command(job_path):
    cmd = [bpy.app.binary_path, "-b", "--factory-startup", "-t", str(THREADS),
           "--python-exit-code", "1", "--python", BSCENE, "--", job_path]
    if os.name != "nt" and shutil.which("nice"):
        cmd = ["nice", "-n", "10"] + cmd
    return cmd


def _start(what, job, out, finish):
    """Run one job in a background Blender and return the checker for it."""
    if bpy.app.version < MIN_BLENDER:
        raise RuntimeError(f"Blockout needs Blender {MIN_BLENDER[0]}.{MIN_BLENDER[1]} or newer, this is {bpy.app.version_string}")
    running = _job["proc"]
    if running is not None and running.poll() is None:
        raise RuntimeError(f"a blockout job is still running ({_job['what']}): wait for it, one at a time")
    jp = os.path.join(out, "_job.json")
    with open(jp, "w") as f:
        json.dump(job, f)
    log_path = os.path.join(out, "_job.log")
    log = open(log_path, "w")
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    proc = subprocess.Popen(_command(jp), stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            creationflags=flags)
    _job["proc"], _job["what"] = proc, what
    t0 = time.time()

    def check_is_finished():
        if proc.poll() is None:
            return None
        log.close()
        with open(log_path, errors="replace") as f:
            lines = f.read().splitlines()
        times = {}
        for line in lines:
            if line.startswith("BLOCKOUT_TIMES "):
                times = json.loads(line.split(" ", 1)[1])
        if proc.returncode != 0 or not times:
            return {"status": "error", "message": f"the background Blender job failed ({what}):\n" + "\n".join(lines[-30:])}
        try:
            result = finish(times)
        except Exception as e:
            return _error(e)
        for p in (jp, log_path):
            if os.path.exists(p):
                os.remove(p)
        result["seconds"] = round(time.time() - t0, 1)
        return {"status": "ok", **result}

    return check_is_finished


def _failed(e):
    err = _error(e)
    return lambda: err


def wait(checker, timeout=3600.0):
    """Outside the MCP (tests, a terminal): block until a checker answers."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = checker()
        if r is not None:
            return r
        time.sleep(0.2)
    return {"status": "error", "message": "timed out"}


# ------------------------------------------------------------------ build
def build(path):
    """Check, build the .blend in the background, render the check frames, make the contact sheets
    and write the prompt skeleton. Look at every sheet and the plan, then call run.load(path)."""
    try:
        d, S, res, out, txt = _solve(path)
        plan = sheets.plan(S, os.path.join(out, "plan.png"))
        blend = _blend(out, d)
        fdir = os.path.join(out, "frames")
        shutil.rmtree(fdir, ignore_errors=True)
        picks = sorted({f for f, _ in sheets.check_frames(S)})

        def finish(times):
            for old in [f for f in os.listdir(out) if f.startswith("sheet_")]:
                os.remove(os.path.join(out, old))
            sh = sheets.contact_sheets(S, fdir, out)
            warns = _write_prompt(d, S, out)
            return {"name": d["name"], "blend": blend, "sheets": sh, "plan": plan, "check": txt,
                    "spots": _spots(S), "prompt": os.path.join(out, "prompt.txt"), "prompt_warnings": warns,
                    "check_frames": len(picks),
                    "next": "look at every sheet and the plan, fix what you see in the shot file, then run.load(path)"}

        return _start("build", {"solved": os.path.join(out, "solved.json"), "blend": blend,
                                "tasks": [{"type": "stills", "frames": picks, "dir": fdir, "width": 640}]}, out, finish)
    except Exception as e:
        return _failed(e)


def _built(path):
    """The solved shot plus its build, refusing a build that is older than the shot file."""
    d, S, res, out, txt = _solve(path)
    blend = _blend(out, d)
    if not os.path.exists(blend):
        raise RuntimeError("this shot has no build yet: run.build(path) first")
    if os.path.getmtime(blend) < os.path.getmtime(_abs(path)):
        raise RuntimeError("the shot file is newer than the build: run.build(path) first, so what is rendered matches the checked frames")
    return d, S, out, blend


def load(path, dof_preview=False):
    """Load the build of this shot file into the open Blender. Unsaved work there is copied to
    <project>/output/_safety/ first. A reload of the same shot keeps the playhead."""
    from . import live
    try:
        d, S, out, blend = _built(path)
        return {"status": "ok", "message": live.load(blend, dof_preview=dof_preview),
                "tell_the_user": "press space to play; the Blockout tab in the sidebar (N) has lens, f-stop and depth of field preview"}
    except Exception as e:
        return _error(e)


# ------------------------------------------------------------------ renders
def video(path, cinematic=False, width=1280, frames=None, shutter=None, pop=False, samples=None, steps=None):
    """Render the reference video in the background. Plain by default (reference.mp4); cinematic=True
    adds depth of field at the shot's f-stop, focus pulls and motion blur (reference_cinematic.mp4).
    frames=(first, last) renders a part to its own file, shutter=1.0 gives heavy motion blur (the default
    0.5 is a 180 degree shutter). pop=True makes the coloured items stand out (they emit their own colour, plus
    a contrast curve). samples and steps raise the quality of the depth of field and the motion blur."""
    try:
        d, S, out, blend = _built(path)
        name = "reference_cinematic.mp4" if cinematic else "reference.mp4"
        if frames:                                    # a partial render never replaces the full video
            name = f"{os.path.splitext(name)[0]}_f{int(frames[0])}-{int(frames[1])}.mp4"
        mp4 = os.path.join(out, name)
        vdir = os.path.join(out, "_vframes")
        shutil.rmtree(vdir, ignore_errors=True)
        task = {"type": "video", "dir": vdir, "width": int(width), "cinematic": bool(cinematic), "mp4": mp4}
        if frames:
            task["range"] = [int(frames[0]), int(frames[1])]
        if shutter:
            task["shutter"] = float(shutter)          # motion blur shutter: 0.5 = 180 degrees, 1.0 = 360
        if pop:
            task["pop"] = True
        for k_, v_ in (("samples", samples), ("steps", steps)):
            if v_:
                task[k_] = int(v_)
        if os.path.exists(mp4):
            os.remove(mp4)

        def finish(times):
            if not os.path.exists(mp4):
                raise RuntimeError(f"the video was not written: {mp4}")
            n = len(os.listdir(vdir)) if os.path.isdir(vdir) else 0
            shutil.rmtree(vdir, ignore_errors=True)
            return {"video": mp4, "frames": n, "megabytes": round(os.path.getsize(mp4) / 1e6, 1),
                    "next": "run.frames(path) pulls stills out of this video into a sheet: look at it before handing over"}

        return _start("cinematic video" if cinematic else "video", {"open": blend, "tasks": [task]}, out, finish)
    except Exception as e:
        return _failed(e)


def frames(path, cinematic=False):
    """Stills pulled out of the rendered video, at the same moments as the build's contact sheets
    (plus `check_at` in the shot file), laid out as video_sheet_N.jpg. This is the look at the
    video itself before it is handed over."""
    try:
        d, S, out, blend = _built(path)
        kind = "cinematic" if cinematic else "video"
        mp4 = os.path.join(out, "reference_cinematic.mp4" if cinematic else "reference.mp4")
        if not os.path.exists(mp4):
            raise RuntimeError(f"no video yet: run.video(path{', cinematic=True' if cinematic else ''}) first")
        if os.path.getmtime(mp4) < os.path.getmtime(blend):
            raise RuntimeError("the video is older than the build: render it again first")
        fdir = os.path.join(out, "_videoframes")
        shutil.rmtree(fdir, ignore_errors=True)
        picks = sorted({f for f, _ in sheets.check_frames(S)})
        w, h = S["res"]
        size = [int(round(1280 * w / max(w, h) / 2)) * 2, int(round(1280 * h / max(w, h) / 2)) * 2]

        def finish(times):
            for old in [f for f in os.listdir(out) if f.startswith(f"{kind}_sheet_")]:
                os.remove(os.path.join(out, old))
            sh = sheets.contact_sheets(S, fdir, out, prefix=f"{kind}_sheet")
            shutil.rmtree(fdir, ignore_errors=True)
            return {"sheets": sh, "from": mp4, "frames": len(picks)}

        return _start("video frames", {"tasks": [{"type": "video_frames", "mp4": mp4, "dir": fdir, "frames": picks,
                                                  "size": size}]}, out, finish)
    except Exception as e:
        return _failed(e)


def lens(path, shot=1, t=None, lenses=(24, 35, 50, 85), mode="match"):
    """Lens picker: the same moment at several focal lengths, side by side. mode "match" keeps the
    framing and moves the camera, "position" keeps the camera and changes the framing."""
    try:
        d, S, out, blend = _built(path)
        sh = S["shots"][int(shot) - 1]
        t = sh["start"] if t is None else float(t)
        f = min(max(int(round(t * S["fps"])) + 1, sh["f0"]), sh["f1"])
        i = f - sh["f0"]
        pos, quat, focal = sh["cam"]["pos"][i], sh["cam"]["quat"][i], sh["cam"]["focal"][i]
        subj = next((c for c in S["cast"] if c["id"] == sh["subject"]), None)
        if subj:
            b = subj["pos"][f - 1]
            pivot = (b[0], b[1], b[2] + subj["height"] * 0.8)
        else:
            pivot = geom.add(pos, geom.mul(sh["cam"]["fwd"][i], 4.0))
        solids = [s for s in S["solids"] if "thin" not in s["tags"]]
        fwd = sh["cam"]["fwd"][i]
        depth = max(geom.dot(geom.sub(pivot, pos), fwd), 0.3)     # subject plane along the view axis
        cams, blocked = [], []
        for L in [float(x) for x in lenses]:
            # same framing at the subject plane: slide the camera along its own view axis
            p = pos if mode == "position" else list(geom.sub(pos, geom.mul(fwd, depth * (L / focal - 1.0))))
            if any(_check.box_distance(p, s) < 0.05 for s in solids):
                blocked.append(L)
                continue
            cams.append({"lens": L, "pos": list(p), "quat": quat, "sensor_width": sh["sensor_width"]})
        if not cams:
            raise RuntimeError("every lens would put the camera inside the set: try mode='position'")
        ldir = os.path.join(out, "_lens")
        shutil.rmtree(ldir, ignore_errors=True)
        how = "same framing, camera moves" if mode == "match" else "same camera position"
        sheet = os.path.join(out, f"lens_s{int(shot)}_{t:.2f}s.jpg")

        def finish(times):
            p = sheets.lens_sheet(ldir, [c["lens"] for c in cams], focal, sheet,
                                  f"{d['name']}  shot {int(shot)} at {t:.2f} s  {geom.SENSOR_WORDS[sh['sensor']]}  ({how})")
            shutil.rmtree(ldir, ignore_errors=True)
            return {"lens_sheet": p, "skipped_inside_the_set": [f"{int(b)} mm" for b in blocked]}

        return _start("lens sheet", {"open": blend, "tasks": [{"type": "lens", "dir": ldir, "width": 960, "frame": f,
                                                                "cams": cams}]}, out, finish)
    except Exception as e:
        return _failed(e)


def plate(path, shot=1, t=None, width=1920, keep=(), checker=False):
    """Location plate: a grey still of the set alone (people, vehicles and props removed) through the
    shot camera at time t. keep = cast ids that stay; moving set pieces always stay."""
    try:
        d, S, out, blend = _built(path)
        if t is None:
            sh = S["shots"][int(shot) - 1]
            t = sh["start"]
        else:
            t = float(t)
            sh = next((s for s in S["shots"] if s["start"] <= t < s["end"]), S["shots"][-1])
        f = min(max(int(round(t * S["fps"])) + 1, sh["f0"]), sh["f1"])
        ids = {c["id"] for c in d["cast"]}
        unknown = [k for k in keep if k not in ids]
        if unknown:
            raise RuntimeError("keep: no cast id " + ", ".join(unknown))
        kept = sorted(set(keep) | {c["id"] for c in d["cast"] if c.get("set_piece")})
        png = os.path.join(out, f"plate_s{sh['index']}_{t:.2f}s.png")

        def finish(times):
            if not os.path.exists(png):
                raise RuntimeError(f"the plate was not written: {png}")
            return {"plate": png, "shot": sh["index"], "time": t, "frame": f, "kept": kept}

        return _start("plate", {"open": blend, "tasks": [{"type": "plate", "path": png, "width": int(width), "frame": f,
                                                           "keep": kept, "checker": bool(checker)}]}, out, finish)
    except Exception as e:
        return _failed(e)


# ------------------------------------------------------------------ information
def templates():
    """Everything a shot file can name."""
    return {"camera moves": list(solve.TEMPLATES), "layers": sorted(solve.LAYERS),
            "eases": list(geom.EASES) + ["[x1, y1, x2, y2]"], "shot sizes": list(solve.SIZES),
            "camera heights": ["eye"] + list(solve.HEIGHTS) + ["metres"], "kits": list(kits.KITS),
            "lenses": list(geom.LENS_SET), "sensors": list(geom.SENSORS),
            "pill colours (always with black stripes)": list(solve.PILL_COLOURS), "prop colours": list(solve.PALETTE)}


def status():
    """What is open in Blender: playhead, lens and f-stop per camera, and what the user changed there."""
    from . import live
    running = _job["proc"] is not None and _job["proc"].poll() is None
    return {"status": live.status(), "changed_in_blender": live.changed_cameras(),
            "job_running": _job["what"] if running else None}


def doctor():
    """A quick look at the setup, for the first run."""
    out = {"status": "ok", "blender": bpy.app.version_string, "blender_ok": bpy.app.version >= MIN_BLENDER,
           "open_file": bpy.data.filepath or "(not saved yet)", "unsaved_changes": bool(bpy.data.is_dirty),
           "python": sys.version.split()[0], "library": os.path.dirname(os.path.abspath(__file__)),
           "video_encoder": bool(getattr(bpy.app, "ffmpeg", None) and bpy.app.ffmpeg.supported)}
    try:
        import OpenImageIO
        out["image_library"] = OpenImageIO.__version__
    except Exception as e:
        out["image_library"] = f"missing: {e}"
    return out
