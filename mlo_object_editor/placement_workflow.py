# SPDX-FileCopyrightText: 2026 Brqxox
# SPDX-License-Identifier: GPL-3.0-or-later

# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Brqxox

"""Display and select independent YTYP and YMAP placements in Blender."""

from collections import defaultdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy
from mathutils import Matrix, Quaternion

from . import sollumz_io
from .placed_objects import read_archetype_assets, read_placements


_FILE = "mlo_placement_file"
_SOURCE = "mlo_placement_source"
_GROUP = "mlo_placement_group"
_ARCHETYPE = "mlo_placement_archetype"
_ENTITY = "mlo_placement_entity"
_ENTITY_SET = "mlo_placement_entity_set"
_MARKER = "mlo_placement_marker"


def placement_key(obj):
    """Get a proxy's stable original file, archetype, entity and entity-set indices."""
    if obj is None or not obj.get(_FILE):
        return None
    archetype = obj[_ARCHETYPE]
    entity_set = obj[_ENTITY_SET]
    return obj[_FILE], None if archetype < 0 else archetype, obj[_ENTITY], None if entity_set < 0 else entity_set


def selected_placements(context):
    return {key for obj in context.selected_objects
            if obj.visible_get() and (key := placement_key(obj)) is not None}


def hide_placements(context):
    """Hide display proxies when switching back to work on a drawable."""
    for obj in context.view_layer.objects:
        if obj.get(_FILE):
            obj.select_set(False)
            obj.hide_set(True)


def _resolve_placement_asset(source, value):
    from .workflow import WorkflowError, resolve_stream_file

    if value:
        suffix = Path(value).suffix.casefold()
        if suffix in {".ytyp", ".ymap"}:
            return resolve_stream_file(source, value, suffix)
        raise WorkflowError("Choose a .ytyp or .ymap file in the resource stream folder.")
    files = sorted((source / "stream").rglob("*.ytyp"))
    if len(files) != 1:
        raise WorkflowError("Choose the .ytyp or .ymap containing the placements to edit.")
    return resolve_stream_file(source, str(files[0]), ".ytyp")


def _placement_scope(placements, group, suffix):
    from .workflow import WorkflowError

    if suffix == ".ymap":
        return placements, ""

    scopes = {entry.key.archetype_index: entry.container_name for entry in placements}
    choices = [f"{name or 'Unnamed MLO'} ({index})" for index, name in scopes.items()]
    if group:
        matching = [index for index, name in scopes.items() if group.casefold() == name.casefold()]
        if not matching and group.isdecimal() and int(group) in scopes:
            matching = [int(group)]
    else:
        matching = list(scopes)
    if len(matching) != 1:
        detail = ", ".join(choices)
        raise WorkflowError(f"Choose one MLO group by name or number. Available groups are {detail or 'none'}.")
    index = matching[0]
    canonical = scopes[index] if choices and list(scopes.values()).count(scopes[index]) == 1 else str(index)
    return [entry for entry in placements if entry.key.archetype_index == index], canonical


def _asset_stem(value):
    return value.strip().replace("\\", "/").rsplit("/", 1)[-1].casefold().removesuffix(".ydr")


def _drawable_index(stream):
    grouped = defaultdict(list)
    for asset in stream.rglob("*.ydr"):
        if asset.resolve().is_relative_to(stream):
            grouped[asset.stem.casefold()].append(asset)
    return {name: paths[0] for name, paths in grouped.items() if len(paths) == 1}


def _read_archetypes(core, stream, directory, asset, xml):
    from .workflow import WorkflowError, _convert

    if asset.suffix.casefold() == ".ytyp":
        sources = [xml]
    else:
        sources = []
        for number, candidate in enumerate(sorted(stream.rglob("*.ytyp"))):
            if not candidate.resolve().is_relative_to(stream):
                continue
            candidate_xml = directory / f"archetypes-{number}.ytyp.xml"
            try:
                _convert(core, "Export", candidate, candidate_xml, names=stream)
            except WorkflowError:
                continue
            sources.append(candidate_xml)

    variants = defaultdict(set)
    for source in sources:
        try:
            definitions = read_archetype_assets(source)
        except ValueError:
            if source == xml:
                raise
            continue
        for name, definition in definitions.items():
            variants[name].add(definition)
    return {name: next(iter(entries)) for name, entries in variants.items() if len(entries) == 1}


def _drawable_parts(context, asset, core):
    from .workflow import WorkflowError, drawable_models, import_drawable_or_bounds

    original = set(context.scene.objects)
    try:
        root = import_drawable_or_bounds(asset, core)
        context.view_layer.update()
        inverse = root.matrix_world.inverted_safe()
        return [(model.data, inverse @ model.matrix_world) for model in drawable_models(root) if len(model.data.polygons)]
    except (WorkflowError, sollumz_io.SollumzIOError):
        return []
    finally:
        for obj in set(context.scene.objects) - original:
            bpy.data.objects.remove(obj, do_unlink=True)


def _marker_mesh(archetype):
    low, high = (-0.25,) * 3, (0.25,) * 3
    if archetype is not None and all(a < b for a, b in zip(archetype.bounds_min, archetype.bounds_max)):
        low, high = archetype.bounds_min, archetype.bounds_max
    x0, y0, z0 = low
    x1, y1, z1 = high
    vertices = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    polygons = [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4),
                (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    mesh = bpy.data.meshes.new("Placed object bounds")
    mesh.from_pydata(vertices, [], polygons)
    return mesh


def _create_proxies(context, source, asset, group, placements, archetypes, core, settings):
    from .workflow import WorkflowError

    stream = source / "stream"
    drawables = _drawable_index(stream)
    asset_parts = {}
    marker_parts = {}
    added = []
    shell = _asset_stem(settings.shell_file) if settings.shell_root is not None else ""
    try:
        for placement in placements:
            if placement.type != "CEntityDef" or not placement.asset_name:
                continue
            archetype = archetypes.get(placement.asset_name.casefold())
            name = _asset_stem(archetype.asset_name if archetype else placement.asset_name)
            if shell and name == shell:
                continue

            drawable = drawables.get(name)
            parts = []
            if drawable is not None:
                if drawable not in asset_parts:
                    asset_parts[drawable] = _drawable_parts(context, drawable, core)
                parts = asset_parts[drawable]

            marker = not parts
            if marker:
                if archetype not in marker_parts:
                    marker_parts[archetype] = _marker_mesh(archetype)
                parts = [(marker_parts[archetype], Matrix.Identity(4))]

            x, y, z, w = placement.rotation
            transform = Matrix.LocRotScale(placement.position, Quaternion((w, x, y, z)), placement.scale)
            for mesh, part_transform in parts:
                obj = bpy.data.objects.new(placement.asset_name, mesh)
                added.append(obj)
                obj[_FILE] = asset.relative_to(stream).as_posix()
                obj[_SOURCE] = str(source)
                obj[_GROUP] = group
                obj[_ARCHETYPE] = -1 if placement.key.archetype_index is None else placement.key.archetype_index
                obj[_ENTITY] = placement.key.entity_index
                obj[_ENTITY_SET] = -1 if placement.key.entity_set_index is None else placement.key.entity_set_index
                obj[_MARKER] = marker
                obj.display_type = "WIRE" if marker else "TEXTURED"
                obj.hide_render = True
                context.collection.objects.link(obj)
                obj.matrix_world = transform @ part_transform
        if not added:
            raise WorkflowError("No editable prop placements were found in the selected file and group.")
    except Exception:
        for obj in added:
            bpy.data.objects.remove(obj, do_unlink=True)
        raise
    return added


def load_placements(context, settings):
    """Load a resource's selectable proxies while retaining other groups in the scene."""
    from .workflow import WorkflowError, _backend, _convert, object_mode, resource_path

    source = resource_path(settings.resource_folder)
    if not settings.codewalker_folder:
        raise WorkflowError("Set the CodeWalker library folder to load YTYP or YMAP placements.")
    core = _backend(settings)
    asset = _resolve_placement_asset(source, settings.placement_file)
    stream = source / "stream"
    context.view_layer.update()
    with TemporaryDirectory(prefix="mlo-placements-") as working:
        directory = Path(working)
        xml = directory / (asset.name + ".xml")
        _convert(core, "Export", asset, xml, names=stream)
        records, group = _placement_scope(read_placements(xml), settings.placement_group.strip(), asset.suffix.casefold())
        relative = asset.relative_to(stream).as_posix()
        existing = [obj for obj in context.view_layer.objects
                    if obj.get(_SOURCE) == str(source) and obj.get(_FILE) == relative and obj.get(_GROUP) == group]
        if not existing:
            archetypes = _read_archetypes(core, stream, directory, asset, xml)
            object_mode(context)
            _create_proxies(context, source, asset, group, records, archetypes, core, settings)

    settings.resource_folder = str(source)
    settings.placement_file = relative
    settings.placement_group = group
    return show_placements(context, settings)


def show_placements(context, settings):
    """Show the chosen file's proxies in local MLO or world-map coordinates."""
    from .workflow import WorkflowError, frame_objects, object_mode, resource_path

    object_mode(context)
    source = resource_path(settings.resource_folder)
    asset = _resolve_placement_asset(source, settings.placement_file)
    relative = asset.relative_to(source / "stream").as_posix()
    group = settings.placement_group.strip().casefold() if asset.suffix.casefold() == ".ytyp" else ""
    context.view_layer.update()
    active = [obj for obj in context.view_layer.objects
              if obj.get(_SOURCE) == str(source) and obj.get(_FILE) == relative and str(obj.get(_GROUP)).casefold() == group]
    if not active:
        raise WorkflowError("Load the placements in this file and group before selecting props.")

    removed = {tuple(record) for record in json.loads(settings.placement_log or "[]")}
    visible = [obj for obj in active if placement_key(obj) not in removed]
    settings.placement_source = relative

    hide_placements(context)
    for obj in context.selected_objects:
        obj.select_set(False)
    shell = settings.shell_root
    if shell is not None:
        for obj in shell.children_recursive:
            if obj.type == "MESH" and obj.name in context.view_layer.objects:
                obj.hide_set(asset.suffix.casefold() == ".ymap" or obj.sollum_type.startswith("sollumz_bound"))
    collision = settings.collision_root
    if collision is not None:
        for obj in collision.children_recursive:
            if obj.type == "MESH" and obj.name in context.view_layer.objects:
                obj.hide_set(True)

    for obj in visible:
        obj.hide_set(False)
        obj.select_set(True)
    try:
        if visible:
            frame_objects(context)
    finally:
        # Loading a view should never select every prop for removal.
        for obj in visible:
            obj.select_set(False)
        context.view_layer.objects.active = None
    return visible
