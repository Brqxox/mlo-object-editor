# SPDX-FileCopyrightText: 2026 Brqxox
# SPDX-License-Identifier: GPL-3.0-or-later

"""Write a complete edited FiveM resource through a private staging directory."""

import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import sollumz_io
from .placed_objects import PlacementKey, remove_placements
from .triad_collision import cut_collision_xml


_LOCAL_EDITOR_ITEMS = {
    ".git", ".mlo-wall-editor", ".mlo-object-editor", "mlo_wall_editor", "mlo_object_editor",
    "Open Triad Wall Editor.cmd", "Open MLO Object Editor.cmd", "TRIAD WALL EDITOR.md",
    "TriadWallEditor.zip", "MLOObjectEditor.zip",
}


def export_resource(context, settings):
    from .workflow import WorkflowError, _backend, _path, object_mode, resource_path

    object_mode(context)
    if not settings.applied_cuts:
        raise WorkflowError("Apply a cut before exporting.")
    source = resource_path(settings.resource_folder)
    if settings.output_folder:
        destination = _path(settings.output_folder)
    else:
        basename = source.name + "_edited"
        destination = source.with_name(basename)
        suffix = 2
        while destination.exists():
            destination = source.with_name(f"{basename}_{suffix}")
            suffix += 1
    if destination == source or source in destination.parents or destination.exists():
        raise WorkflowError("Choose a new output folder outside the source resource.")

    core = _backend(settings)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".mlo-export-", dir=destination.parent) as temporary:
        working = Path(temporary)
        staged = working / "resource"
        shutil.copytree(source, staged, symlinks=True, ignore=lambda _, names: _LOCAL_EDITOR_ITEMS & set(names))
        if settings.cut_log:
            _export_geometry(settings, source / "stream", staged / "stream", working, core)
        if settings.placement_log:
            _export_placements(settings, source / "stream", staged / "stream", working, core)
        staged.rename(destination)
    return destination


def _write_asset(root, destination, working, core):
    from .workflow import _convert

    if core is None:
        sollumz_io.export_assets([(root, destination.name)], destination.parent)
        return
    xml, = sollumz_io.export_assets([(root, destination.name + ".xml")], working)
    destination.unlink()
    _convert(core, "Import", xml, destination)


def _export_geometry(settings, source_stream, stream, working, core):
    from .workflow import WorkflowError, _convert

    _write_asset(settings.shell_root, stream / settings.shell_file, working / "shell", core)
    if not (settings.collision_changed and settings.collision_file):
        return
    collision = stream / settings.collision_file
    if not (core and settings.triad_layout):
        _write_asset(settings.collision_root, collision, working / "collision", core)
        return

    # Preserve original Triad collision records that Blender merges on import.
    source_xml = working / "collision-original" / (collision.name + ".xml")
    edited_xml = working / (collision.name + ".xml")
    _convert(core, "Export", source_stream / settings.collision_file, source_xml)
    log = json.loads(settings.cut_log)
    selections = [entry[:2] for entry in log]
    removal_boxes = [box for entry in log if len(entry) > 2 for box in entry[2]]
    objects = [(entry[3], entry[1]) for entry in log if len(entry) > 3 and entry[3]]
    if not cut_collision_xml(source_xml, edited_xml, selections, removal_boxes=removal_boxes, object_selections=objects):
        raise WorkflowError("The collision preview did not match the source YBN. Check the selected geometry before exporting.")
    collision.unlink()
    _convert(core, "Import", edited_xml, collision)


def _export_placements(settings, source_stream, stream, working, core):
    from .workflow import WorkflowError, _convert

    if core is None:
        raise WorkflowError("Set the CodeWalker folder to export placed objects.")
    queued = {}
    for relative, archetype, entity, entity_set in json.loads(settings.placement_log):
        queued.setdefault(relative, []).append(PlacementKey(archetype, entity, entity_set))
    for index, (relative, keys) in enumerate(queued.items()):
        source = (source_stream / relative).resolve()
        if not source.is_relative_to(source_stream) or source.suffix.casefold() not in {".ytyp", ".ymap"}:
            raise WorkflowError("A queued placement file is outside the resource stream folder.")
        folder = working / f"placements-{index}"
        original_xml = folder / "original" / (source.name + ".xml")
        edited_xml = folder / (source.name + ".xml")
        _convert(core, "Export", source, original_xml, names=source_stream)
        if remove_placements(original_xml, edited_xml, keys) != len(keys):
            raise WorkflowError(f"Some of the selected placements could not be removed from {source.name}.")
        destination = stream / relative
        destination.unlink()
        _convert(core, "Import", edited_xml, destination)
