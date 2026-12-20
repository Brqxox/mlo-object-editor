# SPDX-FileCopyrightText: 2026 Brqxox
# SPDX-License-Identifier: GPL-3.0-or-later

"""Select and remove FiveM objects and walls in Blender."""

bl_info = {
    "name": "MLO Object Editor",
    "author": "Brqxox",
    "version": (2, 0, 0),
    "blender": (5, 3, 0),
    "location": "3D View > Sidebar > MLO Objects",
    "description": "Pick objects, preview their collisions, and export an edited FiveM resource",
    "category": "Import-Export",
}

import bpy
import bmesh
from bpy.app.handlers import persistent
from bpy_extras import view3d_utils
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
from bpy.types import Object, Operator, Panel, PropertyGroup, WorkSpaceTool
from mathutils.bvhtree import BVHTree

from . import placement_workflow, sollumz_io, workflow
from .object_pick import select_object_faces
from .pick import geometric_wall_faces
from .resource_export import export_resource
from .dividers import divider_at


_reviews = {}
_USER_ERRORS = (workflow.WorkflowError, sollumz_io.SollumzIOError, OSError, ValueError, ReferenceError, RuntimeError)


class MLOObjectSettings(PropertyGroup):
    resource_folder: StringProperty(name="Resource", subtype="DIR_PATH")
    shell_file: StringProperty(name="Drawable", subtype="FILE_PATH")
    collision_file: StringProperty(name="Collision", subtype="FILE_PATH")
    placement_file: StringProperty(name="YTYP or YMAP", subtype="FILE_PATH")
    placement_group: StringProperty(name="MLO Archetype", description="Leave blank when the YTYP contains one interior")
    placement_source: StringProperty(options={"HIDDEN"})
    placement_log: StringProperty(options={"HIDDEN"})
    triad_layout: BoolProperty(default=False, options={"HIDDEN"})
    selection_mode: EnumProperty(items=(("OBJECTS", "Objects", "Pick an entire mesh component"),
                                        ("WALLS", "Walls", "Pick the surfaces of a wall"),
                                        ("PLACED", "Placed", "Pick a map or interior instance")), default="OBJECTS")
    output_folder: StringProperty(name="Output Folder", subtype="DIR_PATH", description="New folder for the edited FiveM resource")
    codewalker_folder: StringProperty(name="CodeWalker Libraries", subtype="DIR_PATH")
    wall_depth: FloatProperty(name="Collision Distance", description="Maximum distance between a selected wall surface and a parallel collision surface", unit="LENGTH", min=0.01, max=0.75, default=0.18, precision=2)
    shell_root: PointerProperty(type=Object)
    collision_root: PointerProperty(type=Object)
    applied_cuts: IntProperty(default=0)
    collision_changed: BoolProperty(default=False)
    cut_log: StringProperty(options={"HIDDEN"})
    unverified_collision: BoolProperty(default=False)
    show_advanced: BoolProperty(default=False)


def _settings(context):
    return context.scene.mlo_object_settings


def _review(context):
    return _reviews.get(context.scene.as_pointer())


def _loaded(context):
    settings = _settings(context)
    return settings.shell_root is not None or bool(settings.placement_source)


class MLO_OBJECT_OT_load(Operator):
    bl_idname = "mlo_object.load"
    bl_label = "Load Resource"
    bl_description = "Open the selected drawable and its optional collision from a FiveM resource"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _settings(context).shell_root is None and _review(context) is None

    def execute(self, context):
        try:
            workflow.import_resource(context, _settings(context))
            _settings(context).selection_mode = "OBJECTS"
            workflow.select_geometry(context, _settings(context), frame=True)
        except _USER_ERRORS as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class MLO_OBJECT_OT_select(Operator):
    bl_idname = "mlo_object.select"
    bl_label = "Pick Geometry"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(items=(("OBJECTS", "Objects", "Pick entire mesh components"),
                              ("WALLS", "Walls", "Pick matching wall surfaces")), default="OBJECTS")

    @classmethod
    def poll(cls, context):
        return _settings(context).shell_root is not None

    def execute(self, context):
        settings = _settings(context)
        try:
            workflow.select_geometry(context, settings)
        except _USER_ERRORS as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        settings.selection_mode = self.mode
        _reviews.pop(context.scene.as_pointer(), None)
        return {"FINISHED"}


class MLO_OBJECT_OT_load_placed(Operator):
    bl_idname = "mlo_object.load_placed"
    bl_label = "Load Placed Objects"
    bl_description = "Show selectable instances from a YTYP or YMAP"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        settings = _settings(context)
        try:
            placement_workflow.load_placements(context, settings)
        except _USER_ERRORS as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        workflow.clear_preview(context.scene)
        settings.selection_mode = "PLACED"
        _reviews.pop(context.scene.as_pointer(), None)
        return {"FINISHED"}


class MLO_OBJECT_OT_back(Operator):
    bl_idname = "mlo_object.back"
    bl_label = "Back to Selection"
    bl_options = {"UNDO"}

    def execute(self, context):
        settings = _settings(context)
        try:
            if settings.selection_mode == "PLACED":
                workflow.clear_preview(context.scene)
            else:
                workflow.select_geometry(context, settings)
        except _USER_ERRORS as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        _reviews.pop(context.scene.as_pointer(), None)
        return {"FINISHED"}


class MLO_OBJECT_OT_pick_face(Operator):
    bl_idname = "mlo_object.pick_face"
    bl_label = "Pick Object or Wall"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls, context):
        return _settings(context).shell_root is not None and context.mode == "EDIT_MESH" and context.region and context.region.type == "WINDOW"

    def invoke(self, context, event):
        coordinate = event.mouse_region_x, event.mouse_region_y
        region = context.region
        view = context.space_data.region_3d
        origin = view3d_utils.region_2d_to_origin_3d(region, view, coordinate)
        direction = view3d_utils.region_2d_to_vector_3d(region, view, coordinate)
        settings = _settings(context)
        models = [obj for obj in workflow.drawable_models(settings.shell_root)
                  if obj in context.objects_in_mode_unique_data]
        closest = None
        for obj in models:
            obj.update_from_editmode()
            inverse = obj.matrix_world.inverted()
            mesh = bmesh.from_edit_mesh(obj.data)
            mesh.faces.ensure_lookup_table()
            mesh.faces.index_update()
            hit, _, index, _ = BVHTree.FromBMesh(mesh).ray_cast(inverse @ origin, inverse.to_3x3() @ direction)
            if hit is not None:
                distance = (obj.matrix_world @ hit - origin).length_squared
                if closest is None or distance < closest[0]:
                    closest = distance, obj, index
        if closest is None:
            return {"CANCELLED"}

        _, obj, index = closest
        coords = workflow._world_vertices(obj, obj.data)
        divider = divider_at(workflow._polygon_coords(obj.data.polygons[index], coords)) if settings.triad_layout else None
        if divider:
            faces = divider.render_faces(obj.data, coords)
        elif settings.selection_mode == "WALLS":
            faces = geometric_wall_faces(obj, index, settings.wall_depth)
        else:
            faces = select_object_faces(obj, index)
        if not faces:
            self.report({"INFO"}, "No selectable faces at that point.")
            return {"CANCELLED"}

        for model in models:
            mesh = bmesh.from_edit_mesh(model.data)
            if not event.shift:
                for face in mesh.faces:
                    face.select_set(False)
            if model == obj:
                mesh.faces.ensure_lookup_table()
                for face_id in faces:
                    mesh.faces[face_id].select_set(True)
                mesh.faces.active = mesh.faces[index]
            mesh.select_flush_mode()
            bmesh.update_edit_mesh(model.data, loop_triangles=False, destructive=False)
        return {"FINISHED"}


class MLO_OBJECT_WST_picker(WorkSpaceTool):
    bl_space_type = "VIEW_3D"
    bl_context_mode = "EDIT_MESH"
    bl_idname = "mlo_object.picker"
    bl_label = "Pick MLO Geometry"
    bl_description = "Click a piece to select it. Shift-click to add another"
    bl_icon = "ops.generic.select_box"
    bl_keymap = (
        ("mlo_object.pick_face", {"type": "LEFTMOUSE", "value": "PRESS"}, None),
        ("mlo_object.pick_face", {"type": "LEFTMOUSE", "value": "PRESS", "shift": True}, None),
    )


class MLO_OBJECT_OT_preview(Operator):
    bl_idname = "mlo_object.preview"
    bl_label = "Preview Cut"
    bl_description = "Show the collision surfaces or placed objects that will be removed"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _loaded(context)

    def execute(self, context):
        key = context.scene.as_pointer()
        _reviews.pop(key, None)
        try:
            _reviews[key] = workflow.plan_cut(context, _settings(context))
        except _USER_ERRORS as exc:
            if _settings(context).selection_mode != "PLACED":
                workflow.select_geometry(context, _settings(context))
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class MLO_OBJECT_OT_interior_view(Operator):
    bl_idname = "mlo_object.interior_view"
    bl_label = "Main Room View"
    bl_description = "Move the viewport inside the main room"

    @classmethod
    def poll(cls, context):
        return _settings(context).triad_layout and _settings(context).selection_mode != "PLACED" and context.area is not None and context.area.type == "VIEW_3D"

    def execute(self, context):
        workflow.main_room_view(context.space_data)
        return {"FINISHED"}


class MLO_OBJECT_OT_apply(Operator):
    bl_idname = "mlo_object.apply"
    bl_label = "Apply Cut"
    bl_description = "Remove the selected geometry or placed instances"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _loaded(context) and _review(context) is not None

    def invoke(self, context, event):
        plan = _review(context)
        if not plan.placed_keys and (plan.primitive_matches or not (plan.collision_faces or plan.collision_trimmed)):
            return context.window_manager.invoke_confirm(
                self, event, title="Apply with collision review pending?",
                message="Check the edited area for collision in FiveM.", icon="WARNING",
            )
        return self.execute(context)

    def execute(self, context):
        plan = _review(context)
        try:
            workflow.apply_cut(context, _settings(context), plan)
        except _USER_ERRORS as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        _reviews.pop(context.scene.as_pointer(), None)
        if plan.placed_keys:
            self.report({"INFO"}, f"Removed {len(plan.placed_keys)} placed objects.")
        else:
            self.report({"INFO"}, f"Removed {plan.render_faces} render faces and cut {plan.collision_faces + plan.collision_trimmed} collision faces.")
        return {"FINISHED"}


class MLO_OBJECT_OT_export(Operator):
    bl_idname = "mlo_object.export"
    bl_label = "Export FiveM Resource"
    bl_description = "Write the complete edited resource to a new folder"

    @classmethod
    def poll(cls, context):
        return _loaded(context) and _settings(context).applied_cuts > 0 and _review(context) is None

    def execute(self, context):
        try:
            destination = export_resource(context, _settings(context))
        except _USER_ERRORS as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Exported {destination}")
        return {"FINISHED"}


class MLO_OBJECT_PT_panel(Panel):
    bl_label = "MLO Object Editor"
    bl_idname = "MLO_OBJECT_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "MLO Objects"

    def draw(self, context):
        settings = _settings(context)
        layout = self.layout
        plan = _review(context)
        if not _loaded(context):
            layout.prop(settings, "resource_folder")
        if settings.shell_root is None:
            layout.prop(settings, "shell_file")
            layout.prop(settings, "collision_file")
            layout.operator("mlo_object.load", icon="IMPORT")
            if not sollumz_io.tool_status(native=not bool(settings.codewalker_folder))[0]:
                op = layout.operator("wm.url_open", text="Get Sollumz 2.9.1+", icon="URL")
                op.url = sollumz_io.SOLLUMZ_INSTALL_URL

        if plan is not None:
            if plan.placed_keys:
                layout.label(text=f"{len(plan.placed_keys):,} placed objects")
            else:
                layout.label(text=f"{plan.render_faces:,} render faces")
                if plan.collision_faces or plan.collision_trimmed:
                    layout.label(text=f"{plan.collision_faces + plan.collision_trimmed:,} collision faces affected")
                    layout.label(text="Orange shows collision to remove.")
                else:
                    layout.label(text="No separate collision matched.", icon="INFO")
                if plan.primitive_matches:
                    layout.label(text=f"{len(plan.primitive_matches)} bounds need review.", icon="ERROR")
            layout.operator("mlo_object.apply", icon="CHECKMARK")
            layout.operator("mlo_object.back", icon="LOOP_BACK")
        else:
            if settings.shell_root is not None:
                row = layout.row(align=True)
                row.operator("mlo_object.select", text="Pick Objects", icon="OBJECT_DATA").mode = "OBJECTS"
                row.operator("mlo_object.select", text="Pick Walls", icon="FACESEL").mode = "WALLS"
                if settings.triad_layout and settings.selection_mode != "PLACED":
                    layout.operator("mlo_object.interior_view", icon="VIEW_PERSPECTIVE")
            if _loaded(context):
                layout.label(text="Click a target. Shift-click to add.")
                layout.operator("mlo_object.preview", icon="HIDE_OFF")
            placements = layout.box()
            placements.prop(settings, "placement_file")
            placements.operator("mlo_object.load_placed", icon="OUTLINER_OB_MESH")

        if _loaded(context):
            layout.prop(settings, "output_folder", text="Output")
            layout.operator("mlo_object.export", icon="EXPORT")
            if settings.unverified_collision:
                layout.label(text="A cut needs a collision check.", icon="ERROR")

        layout.prop(settings, "show_advanced", text="Settings", toggle=True,
                    icon="TRIA_DOWN" if settings.show_advanced else "TRIA_RIGHT")
        if settings.show_advanced:
            layout.prop(settings, "wall_depth")
            layout.prop(settings, "codewalker_folder", text="CodeWalker")
            layout.prop(settings, "placement_group")
            if context.mode == "EDIT_MESH":
                layout.operator("wm.tool_set_by_id", text="Manual Face Select").name = "builtin.select_box"


_CLASSES = (MLOObjectSettings, MLO_OBJECT_OT_load, MLO_OBJECT_OT_select, MLO_OBJECT_OT_load_placed,
            MLO_OBJECT_OT_back, MLO_OBJECT_OT_pick_face, MLO_OBJECT_OT_preview, MLO_OBJECT_OT_interior_view,
            MLO_OBJECT_OT_apply, MLO_OBJECT_OT_export, MLO_OBJECT_PT_panel)


@persistent
def _reset_reviews(_):
    _reviews.clear()
    for scene in bpy.data.scenes:
        workflow.clear_preview(scene)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.mlo_object_settings = PointerProperty(type=MLOObjectSettings)
    bpy.utils.register_tool(MLO_OBJECT_WST_picker, after={"builtin.select_box"}, separator=True)
    for handlers in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        handlers.append(_reset_reviews)


def unregister():
    _reset_reviews(None)
    for handlers in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        handlers.remove(_reset_reviews)
    bpy.utils.unregister_tool(MLO_OBJECT_WST_picker)
    del bpy.types.Scene.mlo_object_settings
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
