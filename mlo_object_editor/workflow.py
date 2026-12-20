# SPDX-FileCopyrightText: 2026 Brqxox
# SPDX-License-Identifier: GPL-3.0-or-later

"""Blender geometry and resource workflow for MLO Object Editor."""

from dataclasses import dataclass, field
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import bmesh
import bpy
from mathutils import Vector

from .dividers import contains, divider_at
from .matching import MINIMUM_CUT_COVERAGE, WallSelection
from . import placement_workflow, sollumz_io
from .object_pick import match_collision_components, matching_component_faces


SHELL_FILE = "sc_triad_shell.ydr"
COLLISION_FILE = "sc_triad_shell_col.ybn"
PREVIEW_TAG = "mlo_object_editor_preview"
TRIANGLE_TYPES = {"sollumz_bound_geometry", "sollumz_bound_poly_triangle"}
LOD_NAMES = ("very_high", "high", "medium", "low", "very_low")


class WorkflowError(RuntimeError):
    pass


def object_mode(context):
    if context.mode != "OBJECT":
        if context.mode != "EDIT_MESH":
            raise WorkflowError("Switch to Object Mode or Mesh Edit Mode first.")
        bpy.ops.object.mode_set(mode="OBJECT")


def _path(value):
    return Path(bpy.path.abspath(value)).resolve()


def resource_path(value):
    if not value:
        raise WorkflowError("Choose the FiveM resource folder containing its manifest and stream folder.")
    folder = _path(value)
    if folder.name.lower() == "stream":
        folder = folder.parent
    if not (folder / "stream").is_dir() or not any((folder / name).is_file() for name in ("fxmanifest.lua", "__resource.lua")):
        raise WorkflowError(f"No FiveM manifest and stream folder in {folder}.")
    return folder


def resolve_stream_file(folder, value, suffix):
    stream = folder / "stream"
    candidate = Path(bpy.path.abspath(value))
    if not candidate.is_absolute():
        candidate = stream / candidate
    candidate = candidate.resolve()
    if not candidate.is_relative_to(stream) or candidate.suffix.casefold() != suffix or not candidate.is_file():
        raise WorkflowError(f"Choose a {suffix} file inside {stream}.")
    return candidate


def _convert(core_folder, action, source, destination, *, names=None):
    helper = Path(__file__).with_name("codewalker.ps1")
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if not powershell or not helper.is_file():
        raise WorkflowError("The Windows CodeWalker converter is unavailable.")
    args = [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(helper),
            "-CoreDirectory", str(core_folder), "-Action", action, "-InputPath", str(source),
            "-OutputPath", str(destination)]
    if names is not None:
        args.extend(("-NamesDirectory", str(names)))
    try:
        done = subprocess.run(args, capture_output=True, timeout=120, check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                              text=True, errors="replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WorkflowError(f"CodeWalker could not convert {source.name}. {exc}") from exc
    if done.returncode or not destination.is_file():
        detail = (done.stderr or done.stdout).strip().splitlines()
        raise WorkflowError(f"CodeWalker could not convert {source.name}. {' '.join(detail[-4:])}")


def _backend(settings):
    if not settings.codewalker_folder:
        ready, message = sollumz_io.tool_status()
        if not ready:
            raise WorkflowError(message)
        return None
    ready, message = sollumz_io.tool_status(native=False)
    if not ready:
        raise WorkflowError(message)
    core = _path(settings.codewalker_folder)
    if not (core / "CodeWalker.Core.dll").is_file():
        raise WorkflowError("Choose the folder containing CodeWalker.Core.dll and its SharpDX DLLs.")
    return core


def import_resource(context, settings):
    object_mode(context)
    source = resource_path(settings.resource_folder)
    core = _backend(settings)
    original_objects = set(context.scene.objects)
    stream = source / "stream"
    drawable = settings.shell_file
    if not drawable:
        files = sorted(stream.rglob("*.ydr"))
        inferred = [path for path in files if path.stem.casefold().endswith("_shell")]
        if len(inferred) != 1 and len(files) != 1:
            raise WorkflowError("Choose the .ydr asset to edit, or use Load Placed Objects to open a map file.")
        drawable = str((inferred if len(inferred) == 1 else files)[0])
    shell = resolve_stream_file(source, drawable, ".ydr")
    collision_name = settings.collision_file
    if not collision_name:
        collision_name = next((str(path) for path in (shell.with_name(shell.stem + "_col.ybn"), shell.with_suffix(".ybn")) if path.is_file()), "")
    collision = resolve_stream_file(source, collision_name, ".ybn") if collision_name else None
    roots = []
    try:
        for asset in (shell, collision):
            roots.append(import_drawable_or_bounds(asset, core) if asset is not None else None)
        if not drawable_models(roots[0]):
            raise WorkflowError("The imported drawable does not contain an editable mesh.")
    except Exception:
        for obj in set(context.scene.objects) - original_objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        raise
    settings.shell_root, settings.collision_root = roots
    settings.shell_file = str(shell.relative_to(stream))
    settings.collision_file = str(collision.relative_to(stream)) if collision is not None else ""
    settings.triad_layout = shell.name.casefold() == SHELL_FILE and collision is not None and collision.name.casefold() == COLLISION_FILE
    settings.resource_folder = str(source)
    settings.applied_cuts = int(bool(settings.placement_log))
    settings.collision_changed = False
    settings.cut_log = ""
    settings.unverified_collision = False
    for obj in drawable_models(roots[0]):
        for polygon in obj.data.polygons:
            polygon.select = False
        for elements in (obj.data.vertices, obj.data.edges):
            for element in elements:
                element.select = False
    return roots


def import_drawable_or_bounds(asset, core):
    if core is None:
        return sollumz_io.asset_roots(sollumz_io.import_asset(asset))[0]
    with TemporaryDirectory(prefix="mlo-import-") as working:
        xml = Path(working) / (asset.name + ".xml")
        _convert(core, "Export", asset, xml)
        return sollumz_io.asset_roots(sollumz_io.import_asset(xml))[0]


def drawable_models(shell):
    if shell is None:
        return []
    return [obj for obj in shell.children_recursive
            if obj.type == "MESH" and obj.sollum_type == "sollumz_drawable_model"]


def collision_meshes(shell, collision):
    return [obj for root in (shell, collision) if root is not None for obj in root.children_recursive
            if obj.type == "MESH" and obj.sollum_type in TRIANGLE_TYPES]


def select_geometry(context, settings, *, frame=False):
    object_mode(context)
    clear_preview(context.scene)
    placement_workflow.hide_placements(context)
    models = drawable_models(settings.shell_root)
    if not models:
        raise WorkflowError("Load a drawable to pick its geometry.")
    for obj in context.selected_objects:
        obj.select_set(False)
    for root in (settings.collision_root, settings.shell_root):
        if root is not None:
            for obj in root.children_recursive:
                if obj.type == "MESH":
                    obj.hide_set(obj.sollum_type.startswith("sollumz_bound"))
    for obj in models:
        obj.select_set(True)
    context.view_layer.objects.active = models[0]
    if frame and context.area and context.area.type == "VIEW_3D":
        if settings.triad_layout:
            main_room_view(context.space_data)
        else:
            frame_objects(context)
    context.tool_settings.mesh_select_mode = (False, False, True)
    bpy.ops.object.mode_set(mode="EDIT")
    if context.area and context.area.type == "VIEW_3D":
        bpy.ops.wm.tool_set_by_id(name="mlo_object.picker")


def frame_objects(context):
    if context.area and context.area.type == "VIEW_3D":
        window = next(region for region in context.area.regions if region.type == "WINDOW")
        with context.temp_override(region=window):
            bpy.ops.view3d.view_selected(use_all_regions=False)


def main_room_view(space):
    space.clip_start = 0.03
    space.region_3d.view_location = (0.0, -0.5, -2.15)
    space.region_3d.view_rotation = Vector((0.0, 1.0, 0.02)).to_track_quat("-Z", "Y")
    space.region_3d.view_distance = 5.0
    space.region_3d.view_perspective = "PERSP"


def _world_vertices(obj, mesh):
    transform = obj.matrix_world
    return [tuple(transform @ vert.co) for vert in mesh.vertices]


def _polygon_coords(polygon, coords):
    return tuple(coords[index] for index in polygon.vertices)


@dataclass
class FaceEdit:
    original: tuple
    remaining: tuple = ()


@dataclass
class CutPlan:
    render_faces: int = 0
    collision_faces: int = 0
    collision_trimmed: int = 0
    edits: dict = field(default_factory=dict)
    removed_collision: list = field(default_factory=list)
    primitive_matches: list = field(default_factory=list)
    wall_polygons: list = field(default_factory=list)
    wall_depth: float = 0.0
    removal_boxes: list = field(default_factory=list)
    object_polygons: list = field(default_factory=list)
    placed_keys: set = field(default_factory=set)
    whole_objects: set = field(default_factory=set)


def clear_preview(scene):
    for obj in list(scene.objects):
        if obj.get(PREVIEW_TAG):
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if not mesh.users:
                bpy.data.meshes.remove(mesh)


def _show_preview(context, polygons, *, name="Collision to remove"):
    if not polygons:
        return
    vertices, faces = [], []
    for polygon in polygons:
        start = len(vertices)
        vertices.extend(polygon)
        faces.append(tuple(range(start, len(vertices))))

    material = bpy.data.materials.get("MLO Object Editor Preview")
    if material is None:
        material = bpy.data.materials.new("MLO Object Editor Preview")
        material.diffuse_color = (1.0, 0.22, 0.025, 1.0)
    mesh = bpy.data.meshes.new("Collision cut preview")
    mesh.from_pydata(vertices, [], faces)
    mesh.materials.append(material)
    overlay = bpy.data.objects.new(name, mesh)
    overlay[PREVIEW_TAG] = True
    overlay.color = material.diffuse_color
    overlay.show_in_front = True
    overlay.hide_select = True
    overlay.hide_render = True
    context.collection.objects.link(overlay)
    if context.area and context.area.type == "VIEW_3D":
        shading = context.space_data.shading
        shading.type = "SOLID"
        shading.color_type = "OBJECT"
        shading.show_xray = False


def plan_cut(context, settings):
    object_mode(context)
    clear_preview(context.scene)
    if settings.selection_mode == "PLACED":
        return _plan_placements(context)

    plan = CutPlan(wall_depth=settings.wall_depth)
    models = drawable_models(settings.shell_root)
    for obj in models:
        coords = _world_vertices(obj, obj.data)
        chosen = {face.index: FaceEdit(_polygon_coords(face, coords))
                  for face in obj.data.polygons if face.select and not face.hide}
        if not chosen:
            continue
        plan.edits[obj, obj.data] = chosen
        plan.render_faces += len(chosen)
        complete_dividers = set()
        if settings.triad_layout:
            candidates = {divider_at(edit.original) for edit in chosen.values()}
            for divider in candidates - {None}:
                faces = divider.render_faces(obj.data, coords)
                if faces <= chosen.keys():
                    complete_dividers.update(faces)
                    plan.removal_boxes.append(divider.collision_box)
        surfaces = plan.wall_polygons if settings.selection_mode == "WALLS" else plan.object_polygons
        surfaces.extend(edit.original for index, edit in chosen.items() if index not in complete_dividers)

    if not plan.render_faces:
        raise WorkflowError("Pick the objects or wall faces to remove, then preview the cut.")
    walls = WallSelection(plan.wall_polygons, settings.wall_depth)
    if not len(walls) and not (plan.removal_boxes or plan.object_polygons):
        raise WorkflowError("Select at least one vertical wall face, or switch to Pick Objects.")

    for obj in models:
        if len(plan.edits.get((obj, obj.data), ())) == len(obj.data.polygons) and len(models) > 1:
            plan.whole_objects.add(obj)
            continue
        for level in LOD_NAMES:
            mesh = getattr(obj.sz_lods, level).mesh
            if mesh is not None and mesh != obj.data:
                _match_mesh(plan, walls, obj, mesh, collision=False)

    if models and all(obj in plan.whole_objects or len(plan.edits.get((obj, obj.data), ())) == len(obj.data.polygons)
                      for obj in models):
        raise WorkflowError("This would empty the drawable. Use Load Placed Objects to remove a whole placed instance.")

    for obj in collision_meshes(settings.shell_root, settings.collision_root):
        _match_mesh(plan, walls, obj, obj.data, collision=True)

    object_surfaces = WallSelection(plan.object_polygons, settings.wall_depth, all_orientations=True)
    for root in (settings.shell_root, settings.collision_root):
        if root is None:
            continue
        for obj in root.children_recursive:
            kind = obj.sollum_type
            if obj.type != "MESH" or not kind.startswith("sollumz_bound") or kind in TRIANGLE_TYPES:
                continue
            coords = _world_vertices(obj, obj.data)
            polygons = [_polygon_coords(face, coords) for face in obj.data.polygons]
            if polygons and len(match_collision_components(obj, plan.object_polygons, settings.wall_depth)) == len(polygons):
                plan.whole_objects.add(obj)
                plan.collision_faces += len(polygons)
                plan.removed_collision.extend(polygons)
            elif any(max(walls.coverage(poly), object_surfaces.coverage(poly)) > 0.01 for poly in polygons):
                plan.primitive_matches.append(obj.name)

    _show_preview(context, plan.removed_collision)
    return plan


def _plan_placements(context):
    keys = placement_workflow.selected_placements(context)
    if not keys:
        raise WorkflowError("Click a placed object to select it, then preview the cut.")
    faces = []
    for obj in context.visible_objects:
        if placement_workflow.placement_key(obj) in keys:
            coords = _world_vertices(obj, obj.data)
            faces.extend(_polygon_coords(face, coords) for face in obj.data.polygons)
    _show_preview(context, faces, name="Placed objects to remove")
    return CutPlan(placed_keys=keys)


def _match_mesh(plan, walls, obj, mesh, *, collision):
    coords = _world_vertices(obj, mesh)
    polygons = [_polygon_coords(polygon, coords) for polygon in mesh.polygons]
    object_faces = matching_component_faces(polygons, plan.object_polygons, plan.wall_depth,
                                            vertex_indices=(tuple(face.vertices) for face in mesh.polygons))
    edits = {}
    for index, original in enumerate(polygons):
        if index in object_faces or any(contains(original, box) for box in plan.removal_boxes):
            coverage, remaining, removed = 1.0, (), (original,)
        else:
            coverage, remaining, removed = walls.clip(original)
        if coverage < MINIMUM_CUT_COVERAGE:
            continue
        if coverage > 1.0 - MINIMUM_CUT_COVERAGE:
            remaining, removed = (), (original,)
        edits[index] = FaceEdit(original, remaining)
        if collision:
            plan.collision_faces += not remaining
            plan.collision_trimmed += bool(remaining)
            plan.removed_collision.extend(removed)
        else:
            plan.render_faces += 1
    if edits:
        plan.edits[obj, mesh] = edits
        if collision and len(edits) == len(mesh.polygons) and not any(edit.remaining for edit in edits.values()):
            plan.whole_objects.add(obj)


def apply_cut(context, settings, plan):
    object_mode(context)
    if plan.placed_keys:
        queued = {tuple(key) for key in json.loads(settings.placement_log or "[]")}
        queued.update(plan.placed_keys)
        for obj in context.visible_objects:
            if placement_workflow.placement_key(obj) in plan.placed_keys:
                obj.hide_set(True)
                obj.select_set(False)
        clear_preview(context.scene)
        settings.placement_log = json.dumps(sorted(queued, key=repr))
        settings.applied_cuts += 1
        return

    cut_log = json.loads(settings.cut_log or "[]")
    cut_log.append((plan.wall_polygons, plan.wall_depth, plan.removal_boxes, plan.object_polygons))
    prepared = []
    try:
        for (obj, mesh), edits in plan.edits.items():
            if obj in plan.whole_objects:
                continue
            current = _world_vertices(obj, mesh)
            if any(index >= len(mesh.polygons) or _polygon_coords(mesh.polygons[index], current) != edit.original
                   for index, edit in edits.items()):
                raise WorkflowError("The mesh changed after the preview. Preview the cut again.")
            if len(edits) == len(mesh.polygons) and not any(edit.remaining for edit in edits.values()):
                raise WorkflowError(f"The selection would empty a detail level of {obj.name}. Adjust the selection or remove its placement.")
            bm = bmesh.new()
            prepared.append((bm, mesh))
            bm.from_mesh(mesh)
            bm.faces.ensure_lookup_table()
            inverse = obj.matrix_world.inverted()
            doomed = [bm.faces[index] for index in edits]
            trimmed = []
            for source_face, edit in zip(doomed, edits.values()):
                if edit.remaining:
                    trimmed.extend(_retain_cut_face(bm, source_face, inverse, edit.remaining))
            bmesh.ops.delete(bm, geom=doomed, context="FACES")
            if trimmed:
                bmesh.ops.triangulate(bm, faces=trimmed)
            bm.normal_update()
        for bm, mesh in prepared:
            bm.to_mesh(mesh)
            mesh.update()
    finally:
        for bm, _ in prepared:
            bm.free()

    external = set(settings.collision_root.children_recursive) if settings.collision_root is not None else set()
    if any(obj in external for obj, _ in plan.edits) or plan.whole_objects & external:
        settings.collision_changed = True
    empty_bounds = {obj.parent for obj in plan.whole_objects if obj.parent is not None
                    and obj.parent.sollum_type == "sollumz_bound_geometrybvh"
                    and all(child in plan.whole_objects for child in obj.parent.children)}
    for obj in plan.whole_objects | empty_bounds:
        bpy.data.objects.remove(obj, do_unlink=True)
    clear_preview(context.scene)
    settings.cut_log = json.dumps(cut_log, separators=(",", ":"))
    settings.applied_cuts += 1
    settings.unverified_collision |= not (plan.collision_faces or plan.collision_trimmed) or bool(plan.primitive_matches)


def _retain_cut_face(bm, source, inverse, pieces):
    def key(co):
        return tuple(round(axis, 6) for axis in co)

    vertices = {key(vert.co): vert for vert in source.verts}
    faces = []
    for piece in pieces:
        corners = []
        for world in piece:
            local = inverse @ Vector(world)
            rounded = key(local)
            if rounded not in vertices:
                vert = bm.verts.new(local)
                vert.copy_from_face_interp(source)
                vertices[rounded] = vert
            corners.append(vertices[rounded])
        corners = tuple(dict.fromkeys(corners))
        if len(corners) < 3:
            continue
        face = bm.faces.new(corners, source)
        face.material_index = source.material_index
        face.smooth = source.smooth
        for loop in face.loops:
            loop.copy_from_face_interp(source)
        faces.append(face)
    return faces
