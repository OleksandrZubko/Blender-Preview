"""Tools for the open Blender: load a build, fit the view, preview depth of field, play, report.

These run inside Blender, through the Blender MCP. `run.load()` is the usual way in.

Rule built in: nothing is loaded over unsaved work without a safety copy first.
"""
import bpy
import json
import os
import time


# ------------------------------------------------------------------ basics
def meta(scene=None):
    scene = scene or bpy.context.scene
    return json.loads(scene["blockout"]) if "blockout" in scene else None


def shot_cameras(scene=None):
    scene = scene or bpy.context.scene
    cams = [o for o in scene.objects if o.type == "CAMERA" and "bo_shot" in o]
    return sorted(cams, key=lambda o: o["bo_shot"])


def _views():
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                yield win, area, region, area.spaces.active


def safety_dir(blend):
    """Safety copies sit beside the shot folders: <output>/_safety/."""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(blend))), "_safety")


# ------------------------------------------------------------------ loading
def load(blend, panel=True, dof_preview=False):
    """Open a built scene in the open Blender without touching the window layout.
    Whatever is open is first copied to <output>/_safety/ when it is unsaved or changed.
    Reloading the same shot after notes keeps the playhead where it was."""
    blend = os.path.abspath(os.path.expanduser(blend))
    if not os.path.exists(blend):
        return f"no such file: {blend}"
    was = bpy.context.scene.frame_current if os.path.abspath(bpy.data.filepath) == blend else None
    saved = None
    if bpy.data.is_dirty or not bpy.data.filepath:
        sdir = safety_dir(blend)
        os.makedirs(sdir, exist_ok=True)
        base = os.path.splitext(os.path.basename(bpy.data.filepath))[0] if bpy.data.filepath else "unsaved"
        saved = os.path.join(sdir, f"{time.strftime('%Y%m%d_%H%M%S')}_{base}.blend")
        bpy.ops.wm.save_as_mainfile(filepath=saved, copy=True, check_existing=False)
    bpy.ops.wm.open_mainfile(filepath=blend, load_ui=False)
    fit_view()
    if was:
        bpy.context.scene.frame_set(min(was, bpy.context.scene.frame_end))
    if dof_preview:
        dof(True)
    if panel:
        from . import panel as _panel
        _panel.register()
    m = meta()
    msg = f"loaded {os.path.basename(blend)}: {len(m['shots'])} shot(s), {m['duration']} s at {m['fps']} fps"
    return msg + (f"; what was open before was copied to {saved}" if saved else "; what was open before had no unsaved changes")


def fit_view():
    """Every 3D view: look through the shot camera, flat solid shading, frame fitted to the output aspect."""
    scene = bpy.context.scene
    n = 0
    for win, area, region, space in _views():
        sh = space.shading
        sh.type = "SOLID"
        sh.light = "STUDIO"
        sh.color_type = "MATERIAL"
        sh.show_shadows = False
        sh.show_cavity = False
        sh.show_object_outline = False
        sh.show_specular_highlight = False
        sh.use_dof = False
        sh.background_type = "WORLD"
        space.overlay.show_overlays = True
        space.overlay.show_floor = False
        space.overlay.show_axis_x = space.overlay.show_axis_y = False
        space.overlay.show_relationship_lines = False
        space.overlay.show_extras = False            # hides camera and empty gizmos in the frame
        space.region_3d.view_perspective = "CAMERA"
        space.lock_camera = False
        try:
            with bpy.context.temp_override(window=win, area=area, region=region):
                bpy.ops.view3d.view_center_camera()
        except Exception:
            pass
        n += 1
    for cam in shot_cameras(scene):
        cam.data.passepartout_alpha = 1.0
        cam.data.show_passepartout = True
    scene.frame_set(scene.frame_start)
    return f"fitted {n} view(s) to {scene.render.resolution_x}x{scene.render.resolution_y}"


def dof(on=True, fstop=None):
    """Depth of field preview in the viewport, through the shot cameras. Preview only: the plain
    reference video never has it, the cinematic render always has."""
    scene = bpy.context.scene
    for cam in shot_cameras(scene):
        cam.data.dof.use_dof = bool(on)
        if fstop:
            cam.data.dof.aperture_fstop = float(fstop)
    n = 0
    for win, area, region, space in _views():
        space.shading.use_dof = bool(on)
        area.tag_redraw()
        n += 1
    stops = ", ".join(f"{c.name} f/{c.data.dof.aperture_fstop:g}" for c in shot_cameras(scene))
    return f"depth of field preview {'on' if on else 'off'} in {n} view(s): {stops}"


def play(on=True):
    """Start or stop viewport playback from the first frame."""
    scene = bpy.context.scene
    playing = bpy.context.screen.is_animation_playing if bpy.context.screen else False
    if on and not playing:
        scene.frame_set(scene.frame_start)
    if bool(on) != bool(playing):
        for win, area, region, space in _views():
            with bpy.context.temp_override(window=win, area=area, region=region):
                bpy.ops.screen.animation_play()
            break
    return "playing" if on else "stopped"


def screenshot(path):
    """Capture the first 3D view as it is on screen."""
    path = os.path.abspath(os.path.expanduser(path))
    for win, area, region, space in _views():
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.screen.screenshot_area(filepath=path)
        return path
    return "no 3D view"


def changed_cameras(scene=None):
    """Lens and f-stop the user changed in Blender since the build: [{shot, lens, fstop}]."""
    out = []
    for c in shot_cameras(scene):
        lens, fstop = c.data.lens, c.data.dof.aperture_fstop
        if abs(lens - c.get("bo_lens", lens)) >= 0.05 or abs(fstop - c.get("bo_fstop", fstop)) >= 0.01:
            out.append({"shot": int(c["bo_shot"]), "lens": round(lens, 2), "fstop": round(fstop, 2)})
    return out


def status():
    scene = bpy.context.scene
    m = meta(scene)
    if not m:
        return "this file was not built by blockout"
    cues = [f"{mk.frame}: {mk.name}" for mk in sorted(scene.timeline_markers, key=lambda x: x.frame)]
    fps = scene.render.fps
    changed = {c["shot"] for c in changed_cameras(scene)}
    cams = "; ".join(f"{c.name}: {c.data.lens:g} mm, f/{c.data.dof.aperture_fstop:g}, sensor {c.data.sensor_width:g} mm"
                     + ("  (changed in Blender: write it back to the shot file)" if int(c["bo_shot"]) in changed else "")
                     for c in shot_cameras(scene))
    return (f"{m['name']}: {m['duration']} s, {m['fps']} fps, {m['res'][0]}x{m['res'][1]}, camera {scene.camera.name if scene.camera else None}, "
            f"playhead frame {scene.frame_current} ({(scene.frame_current - 1) / fps:.2f} s)\n"
            f"cameras: {cams}\nmarkers: " + "; ".join(cues))
