# SPDX-FileCopyrightText: 2026 Brqxox
# SPDX-License-Identifier: GPL-3.0-or-later

"""Import and export MLO shell and collision assets through Sollumz."""

from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy


SOLLUMZ_INSTALL_URL = "https://github.com/Sollumz/Sollumz/releases/latest"

_ROOT_TYPES = {
    ".ydr": "sollumz_drawable",
    ".ybn": "sollumz_bound_composite",
}


class SollumzIOError(RuntimeError):
    """An asset operation failed with a message suitable for the Blender panel."""


def _export_operator_class():
    return bpy.types.Operator.bl_rna_get_subclass_py("SOLLUMZ_OT_export_assets")


def _asset_target(native):
    from szio.gta5 import AssetFormat, AssetTarget, AssetVersion

    asset_format = AssetFormat.NATIVE if native else AssetFormat.CWXML
    return AssetTarget(asset_format, AssetVersion.GEN8)


def tool_status(*, native=True):
    """Return whether Sollumz can read and write the requested format."""
    import_operator = bpy.types.Operator.bl_rna_get_subclass_py("SOLLUMZ_OT_import_assets")
    if import_operator is None or _export_operator_class() is None:
        return False, "Enable Sollumz 2.9.1 or newer and install its required dependencies."

    try:
        from szio.gta5 import is_provider_available

        available = is_provider_available(_asset_target(native))
    except (ImportError, RuntimeError):
        return False, "Sollumz could not load its format dependencies. Check its Blender preferences."

    if native and not available:
        return False, "Native assets need PyMateria. Review and install it through Sollumz preferences."
    if not available:
        return False, "Sollumz's CodeWalker XML support is unavailable. Check its Blender preferences."
    return True, "Sollumz is ready."


def _asset_extension(path):
    name = path.name.lower().removesuffix(".xml")
    extension = Path(name).suffix
    if extension not in _ROOT_TYPES:
        raise SollumzIOError(f"Choose a .ydr or .ybn asset, or its CodeWalker XML. Got {path.name}.")
    return extension


def _require_format(native):
    ready, message = tool_status(native=native)
    if not ready:
        raise SollumzIOError(message)
    if bpy.context.mode != "OBJECT":
        raise SollumzIOError("Switch to Object Mode before loading or exporting the MLO.")


def asset_roots(objects):
    """Find the top-level shell drawables and collision composites in objects."""
    return [
        obj for obj in objects
        if obj.parent is None and getattr(obj, "sollum_type", None) in _ROOT_TYPES.values()
    ]


def import_asset(path):
    """Import one asset and return its newly linked scene objects."""
    path = Path(path).resolve()
    extension = _asset_extension(path)
    if not path.is_file():
        raise SollumzIOError(f"Asset file could not be found at {path}.")
    _require_format(path.suffix.lower() != ".xml")

    scene = bpy.context.scene
    existing = set(scene.objects)
    try:
        result = bpy.ops.sollumz.import_assets(
            "EXEC_DEFAULT",
            directory=str(path.parent),
            files=[{"name": path.name}],
            use_custom_settings=True,
            import_as_asset=False,
            textures_mode="PACK",
        )
        created = [obj for obj in scene.objects if obj not in existing]
        roots = asset_roots(created)
        if "FINISHED" in result and len(roots) == 1 and roots[0].sollum_type == _ROOT_TYPES[extension]:
            return created
    except Exception as exc:
        for obj in [obj for obj in scene.objects if obj not in existing]:
            bpy.data.objects.remove(obj, do_unlink=True)
        raise SollumzIOError(f"Sollumz could not import {path.name}. {exc}") from exc

    for obj in created:
        bpy.data.objects.remove(obj, do_unlink=True)
    raise SollumzIOError(f"Sollumz did not load a usable root from {path.name}. Check the Sollumz Info Log.")


def export_assets(assets, directory):
    """Stage (root, filename) pairs, then write their files into a working directory.

    The filename selects Native (.ydr/.ybn) or CodeWalker XML (.ydr.xml/.ybn.xml).
    Names come from the supplied filenames even when Blender renames duplicates.
    The caller owns the working directory and publishes it after the export succeeds.
    """
    assets = [(obj, Path(name)) for obj, name in assets]
    if not assets:
        raise SollumzIOError("There are no shell or collision objects to export.")

    directory = Path(directory).resolve()
    names = set()
    for root, filename in assets:
        extension = _asset_extension(filename)
        if filename.parent != Path(".") or filename.drive:
            raise SollumzIOError(f"Pass an asset filename without a directory. Got {filename}.")
        if filename.name.casefold() in names:
            raise SollumzIOError(f"The filename {filename.name} appears twice in this export.")
        names.add(filename.name.casefold())
        if root is None or getattr(root, "sollum_type", None) != _ROOT_TYPES[extension]:
            raise SollumzIOError(f"Select a Sollumz {extension[1:].upper()} root for {filename.name}.")
        if root.name not in bpy.context.view_layer.objects:
            raise SollumzIOError(f"The asset root for {filename.name} is excluded from the current view layer.")
        _require_format(filename.suffix.lower() != ".xml")

    try:
        directory.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".mlo-export-", dir=directory) as temporary:
            staging = Path(temporary)
            primary_names = {}
            for root, filename in assets:
                _export_to_stage(root, filename, staging)
                primary_names[filename.name.lower()] = filename.name

            # Sollumz also writes any companion texture files needed by the asset.
            for source in sorted(staging.rglob("*")):
                if source.is_file():
                    relative = source.relative_to(staging)
                    destination = directory / primary_names.get(str(relative), relative)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    source.replace(destination)
    except OSError as exc:
        raise SollumzIOError(f"Could not write the staged assets to {directory}. {exc}") from exc

    return [directory / filename for _, filename in assets]


def _export_to_stage(root, filename, staging):
    extension = _asset_extension(filename)
    native = filename.suffix.lower() != ".xml"
    asset_name = filename.name.lower().removesuffix(".xml").removesuffix(extension)
    addon_package = _export_operator_class().__module__.rsplit(".", 1)[0]
    try:
        # Use the type-specific exporters so hidden roots do not need to be selected.
        settings_module = import_module(f"{addon_package}.iecontext")
        asset_type = extension[1:]
        exporter = import_module(f"{addon_package}.{asset_type}.{asset_type}export")
        build_asset = getattr(exporter, f"export_{asset_type}")
        settings = settings_module.ExportSettings(targets=(_asset_target(native),))
        with settings_module.export_context_scope(settings_module.ExportContext(asset_name, settings)):
            bundle = build_asset(root)
        if not bundle.is_valid():
            raise SollumzIOError(f"Sollumz could not build {filename.name}. Check Blender's system console.")
        if extension == ".ydr":
            bundle.main_asset.name = asset_name
        bundle.save(staging, settings.targets)

        primary = staging / filename.name.lower()
        if not primary.is_file() or primary.stat().st_size < 16:
            raise SollumzIOError(f"Sollumz did not write a complete {filename.name}.")
        if native:
            with primary.open("rb") as asset:
                if asset.read(4) != b"RSC7":
                    raise SollumzIOError(f"{filename.name} is not a GTA V Legacy resource.")
    except SollumzIOError:
        raise
    except Exception as exc:
        raise SollumzIOError(f"Sollumz could not export {filename.name}. {exc}") from exc
