"""Sidebar panel for the live Blender: View3D > N panel > Blockout.

Real focal lengths as buttons for the active camera, sensor presets, f-stops and the depth of field preview.
Registered for the session by live.load(); nothing is installed as an add-on.
"""
import bpy

LENSES = [14, 18, 24, 28, 35, 50, 65, 85, 100, 135, 200]
SENSORS = {"Full frame": 36.0, "Super 35": 24.89}
FSTOPS = [1.4, 2.0, 2.8, 4.0, 5.6, 8.0, 11.0]


class PILLBLOCKOUT_OT_set_lens(bpy.types.Operator):
    bl_idname = "pillblockout.set_lens"
    bl_label = "Set focal length"
    bl_description = "Set the active camera to this real focal length"
    bl_options = {"REGISTER", "UNDO"}
    mm: bpy.props.FloatProperty(default=35.0)
    key: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        cam = context.scene.camera
        if not cam:
            self.report({"WARNING"}, "No active camera")
            return {"CANCELLED"}
        cam.data.lens = self.mm
        if self.key or context.scene.pillblockout_key_lens:
            cam.data.keyframe_insert("lens", frame=context.scene.frame_current)
        return {"FINISHED"}


class PILLBLOCKOUT_OT_set_sensor(bpy.types.Operator):
    bl_idname = "pillblockout.set_sensor"
    bl_label = "Set sensor"
    bl_description = "Set the active camera's sensor width"
    bl_options = {"REGISTER", "UNDO"}
    width: bpy.props.FloatProperty(default=36.0)

    def execute(self, context):
        cam = context.scene.camera
        if cam:
            cam.data.sensor_fit = "AUTO"
            cam.data.sensor_width = self.width
        return {"FINISHED"}


class PILLBLOCKOUT_OT_set_fstop(bpy.types.Operator):
    bl_idname = "pillblockout.set_fstop"
    bl_label = "Set f-stop"
    bl_description = "Set the active camera's aperture and switch the depth of field preview on"
    bl_options = {"REGISTER", "UNDO"}
    f: bpy.props.FloatProperty(default=2.8)

    def execute(self, context):
        cam = context.scene.camera
        if not cam:
            return {"CANCELLED"}
        cam.data.dof.aperture_fstop = self.f
        from . import live
        live.dof(True)
        return {"FINISHED"}


class PILLBLOCKOUT_OT_dof(bpy.types.Operator):
    bl_idname = "pillblockout.dof"
    bl_label = "Depth of field preview"
    bl_description = "Show or hide depth of field in the viewport"

    def execute(self, context):
        from . import live
        cam = context.scene.camera
        self.report({"INFO"}, live.dof(not (cam and cam.data.dof.use_dof)))
        return {"FINISHED"}


class PILLBLOCKOUT_OT_fit(bpy.types.Operator):
    bl_idname = "pillblockout.fit"
    bl_label = "Fit view to frame"
    bl_description = "Look through the shot camera with the frame fitted to the view"

    def execute(self, context):
        from . import live
        self.report({"INFO"}, live.fit_view())
        return {"FINISHED"}


class PILLBLOCKOUT_PT_panel(bpy.types.Panel):
    bl_idname = "PILLBLOCKOUT_PT_panel"
    bl_label = "Blockout"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Blockout"

    def draw(self, context):
        layout = self.layout
        cam = context.scene.camera
        if not cam:
            layout.label(text="No active camera")
            return
        col = layout.column(align=True)
        col.label(text=f"{cam.name}")
        col.label(text=f"{cam.data.lens:.0f} mm on {cam.data.sensor_width:.1f} mm sensor")
        grid = layout.grid_flow(row_major=True, columns=4, even_columns=True, align=True)
        for mm in LENSES:
            op = grid.operator("pillblockout.set_lens", text=f"{mm}", depress=abs(cam.data.lens - mm) < 0.5)
            op.mm = float(mm)
        layout.prop(context.scene, "pillblockout_key_lens", text="Key the lens change at this frame")
        row = layout.row(align=True)
        for name, width in SENSORS.items():
            op = row.operator("pillblockout.set_sensor", text=name, depress=abs(cam.data.sensor_width - width) < 0.1)
            op.width = width
        layout.separator()
        layout.label(text=f"Aperture f/{cam.data.dof.aperture_fstop:g}")
        row = layout.row(align=True)
        for f in FSTOPS:
            op = row.operator("pillblockout.set_fstop", text=f"{f:g}", depress=abs(cam.data.dof.aperture_fstop - f) < 0.05)
            op.f = f
        layout.operator("pillblockout.dof", text="Depth of field preview", depress=cam.data.dof.use_dof)
        layout.separator()
        layout.operator("pillblockout.fit", text="Fit view to frame")


CLASSES = (PILLBLOCKOUT_OT_set_lens, PILLBLOCKOUT_OT_set_sensor, PILLBLOCKOUT_OT_set_fstop, PILLBLOCKOUT_OT_dof, PILLBLOCKOUT_OT_fit,
           PILLBLOCKOUT_PT_panel)


def register():
    unregister()
    bpy.types.Scene.pillblockout_key_lens = bpy.props.BoolProperty(default=False)
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        existing = getattr(bpy.types, c.__name__, None)
        try:
            bpy.utils.unregister_class(existing or c)
        except Exception:
            pass
