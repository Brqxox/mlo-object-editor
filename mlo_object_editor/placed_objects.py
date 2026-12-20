# SPDX-FileCopyrightText: 2026 Brqxox
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read and edit placed objects in CodeWalker YTYP and YMAP XML."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from math import isfinite, sqrt
from pathlib import Path
from shutil import copyfile
from xml.etree import ElementTree as ET


_MLO_ARCHETYPE = "CMloArchetypeDef"
_MLO_INSTANCE = "CMloInstanceDef"
_ENTITY = "CEntityDef"
_EXTERNAL_LOD_PARENT = 1 << 3
_NO_PARENT = -1


@dataclass(frozen=True)
class PlacementKey:
    """Indices into the original XML, including unedited records."""

    archetype_index: int | None
    entity_index: int
    entity_set_index: int | None = None


@dataclass(frozen=True)
class Placement:
    key: PlacementKey
    asset_name: str
    position: tuple[float, float, float]
    rotation: tuple[float, float, float, float]
    scale: tuple[float, float, float]
    type: str
    container_name: str

    @property
    def is_local(self):
        """YTYP transforms are relative to the MLO. YMAP transforms are world-space."""
        return self.key.archetype_index is not None


@dataclass(frozen=True)
class ArchetypeAsset:
    name: str
    asset_name: str
    type: str
    asset_type: str
    physics_dictionary: str
    drawable_dictionary: str
    bounds_min: tuple[float, float, float]
    bounds_max: tuple[float, float, float]


def _value(element, name, default):
    child = element.find(name)
    return child.get("value", child.text or default) if child is not None else default


def _int(value):
    value = str(value).strip()
    return int(value, 16) if value.lower().startswith("0x") else int(value)


def _vector(element, name, axes, fallback):
    child = element.find(name)
    coordinates = fallback if child is None else tuple(float(child.get(axis, original)) for axis, original in zip(axes, fallback))
    if not all(map(isfinite, coordinates)):
        raise ValueError(f"Non-finite coordinates in {name}.")
    return coordinates


def _text(element, name):
    return (element.findtext(name) or "").strip()


def _document(path):
    try:
        document = ET.parse(path)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid CodeWalker XML in {Path(path).name}: {exc}") from exc
    if document.getroot().tag not in {"CMapData", "CMapTypes"}:
        raise ValueError(f"Expected CodeWalker YTYP or YMAP XML in {Path(path).name}.")
    return document


def _placement(entity, key, container_name):
    entity_type = entity.get("type", _ENTITY)
    position = _vector(entity, "position", "xyz", (0.0, 0.0, 0.0))
    x, y, z, w = _vector(entity, "rotation", "xyzw", (0.0, 0.0, 0.0, 1.0))
    length = sqrt(x*x + y*y + z*z + w*w)
    if length <= 0 or not isfinite(length):
        raise ValueError("Invalid rotation on a placed object.")
    # CodeWalker stores ordinary entities with the inverse rotation. YMAP MLO
    # instances already use the Blender-facing orientation.
    sign = 1 if entity_type == _MLO_INSTANCE else -1
    rotation = (sign*x/length, sign*y/length, sign*z/length, w/length)
    scale_xy = float(_value(entity, "scaleXY", 1.0))
    scale_z = float(_value(entity, "scaleZ", 1.0))
    if not all(map(isfinite, (scale_xy, scale_z))):
        raise ValueError("Invalid scale on a placed object.")
    return Placement(key, _text(entity, "archetypeName"), position, rotation,
                     (scale_xy, scale_xy, scale_z), entity_type, container_name)


def _scope_lists(root):
    if root.tag == "CMapData":
        yield None, None, root
        return
    for archetype_index, archetype in enumerate(root.findall("archetypes/Item")):
        if archetype.get("type") == _MLO_ARCHETYPE:
            yield archetype_index, None, archetype
            for set_index, entity_set in enumerate(archetype.findall("entitySets/Item")):
                yield archetype_index, set_index, entity_set


def read_placements(path):
    """Return all supported placed objects, including YMAP MLO instance origins.

    Rotations use Blender-facing XYZW order. In Blender, construct a quaternion
    with ``Quaternion((w, x, y, z))``. Entity-set contents are returned as their
    own placements even if that entity set is disabled on an instance.
    """
    root = _document(path).getroot()
    archetypes = root.findall("archetypes/Item")
    records = []
    for archetype_index, set_index, container in _scope_lists(root):
        owner = root if archetype_index is None else archetypes[archetype_index]
        owner_name = _text(owner, "name")
        for index, entity in enumerate(container.findall("entities/Item")):
            if entity.get("type", _ENTITY) in {_ENTITY, _MLO_INSTANCE}:
                records.append(_placement(entity, PlacementKey(archetype_index, index, set_index), owner_name))
    return records


def read_archetype_assets(path):
    """Return YTYP archetypes for resolving placement names to drawable names."""
    root = _document(path).getroot()
    if root.tag != "CMapTypes":
        raise ValueError(f"Expected YTYP XML when reading archetypes from {Path(path).name}.")
    assets = {}
    for archetype in root.findall("archetypes/Item"):
        name = _text(archetype, "name")
        if not name:
            continue
        assets[name.casefold()] = ArchetypeAsset(
            name, _text(archetype, "assetName") or name, archetype.get("type", ""),
            _text(archetype, "assetType"), _text(archetype, "physicsDictionary"),
            _text(archetype, "drawableDictionary"),
            _vector(archetype, "bbMin", "xyz", (0.0, 0.0, 0.0)),
            _vector(archetype, "bbMax", "xyz", (0.0, 0.0, 0.0)),
        )
    return assets


def _array_values(array):
    if array is None:
        return []
    if len(array):
        return [_int(child.get("value", child.text or "")) for child in array]
    return [_int(word) for word in (array.text or "").split()]


def _write_array(array, values):
    if array is not None:
        array[:] = []
        array.text = " ".join(map(str, values)) or None


def _write_int(record, tag, value):
    item = record.find(tag)
    if item is None:
        item = ET.SubElement(record, tag)
    if item.text and "value" not in item.attrib:
        item.text = str(value)
    else:
        item.set("value", str(value))


def _validate_ytype_set(container, count, removed):
    locations = container.find("locations")
    values = _array_values(locations)
    if len(values) != count:
        raise ValueError("MLO entity-set locations do not match the number of placements.")
    _write_array(locations, [location for index, location in enumerate(values) if index not in removed])


def _update_mlo_attachments(container, old_to_new, count):
    for item in (*container.findall("rooms/Item"), *container.findall("portals/Item")):
        attached = item.find("attachedObjects")
        indices = _array_values(attached)
        if any(index < 0 or index >= count for index in indices):
            raise ValueError("An MLO room or portal references a missing placement.")
        _write_array(attached, [old_to_new[index] for index in indices if index in old_to_new])


def _update_entity_indices(records, removed, old_to_new, is_map):
    """Preserve valid local indices while leaving cross-map pointers unchanged."""
    parents = [_int(_value(entity, "parentIndex", _NO_PARENT)) for entity in records]
    child_counts = [_int(_value(entity, "numChildren", 0)) for entity in records]
    external = [is_map and _int(_value(entity, "flags", 0)) & _EXTERNAL_LOD_PARENT for entity in records]
    local_counts = Counter(parent for parent, is_external in zip(parents, external) if parent >= 0 and not is_external)
    if any(child_counts[index] or local_counts.get(index) or parents[index] >= 0 for index in removed):
        raise ValueError("This object belongs to an LOD hierarchy. Edit the related placements together in CodeWalker.")

    for index, entity in enumerate(records):
        if index in removed:
            continue
        if is_map and old_to_new[index] != index and child_counts[index] > local_counts.get(index, 0):
            raise ValueError("This deletion would shift an LOD parent used by a different YMAP.")
        if external[index] or parents[index] < 0:
            continue
        new_parent = old_to_new.get(parents[index])
        if new_parent is None:
            raise ValueError("This placement file contains an invalid local LOD parent.")
        if new_parent != parents[index]:
            _write_int(entity, "parentIndex", new_parent)


def remove_placements(source, destination, keys):
    """Remove independent placements without modifying the source XML.

    A placement's streamed drawable and physics dictionary remain available to
    other instances. MLO instance origins and members of LOD chains cannot be
    deleted through this helper. Export the result to its original asset name.
    """
    source, destination = Path(source), Path(destination)
    if source.resolve() == destination.resolve():
        raise ValueError("Choose a separate path for the edited placement XML.")
    selected = defaultdict(set)
    for key in set(keys):
        selected[key.archetype_index, key.entity_set_index].add(key.entity_index)
    if not selected:
        copyfile(source, destination)
        return 0

    document = _document(source)
    root = document.getroot()
    containers = {(archetype, entity_set): owner for archetype, entity_set, owner in _scope_lists(root)}
    is_map = root.tag == "CMapData"
    for scope, removed in selected.items():
        container = containers.get(scope)
        entities = container.find("entities") if container is not None else None
        records = list(entities) if entities is not None else []
        for index in removed:
            if index < 0 or index >= len(records):
                raise ValueError("A selected object no longer exists in the original placement data.")
            if records[index].tag != "Item" or records[index].get("type", _ENTITY) != _ENTITY:
                raise ValueError("Only ordinary prop placements can be removed with this command.")

        kept = [index for index in range(len(records)) if index not in removed]
        old_to_new = {index: new_index for new_index, index in enumerate(kept)}
        _update_entity_indices(records, removed, old_to_new, is_map)
        if not is_map:
            if scope[1] is None:
                _update_mlo_attachments(container, old_to_new, len(records))
            else:
                _validate_ytype_set(container, len(records), removed)
        entities[:] = [records[index] for index in kept]

    document.write(destination, encoding="utf-8", xml_declaration=True)
    return sum(map(len, selected.values()))
