# SPDX-FileCopyrightText: 2026 Brqxox
# SPDX-License-Identifier: GPL-3.0-or-later

"""Apply wall cuts to the original Triad shell collision records."""

from pathlib import Path
from shutil import copyfile
from xml.etree import ElementTree as ET

from .dividers import contains
from .object_pick import matching_component_faces
from .matching import MINIMUM_CUT_COVERAGE, WallSelection, _cross_3d, _dot, _subtract_vector


VERTEX_INDEX_LIMIT = 32768
BVH_POLYGON_LIMIT = 32768
POSITION_KEY_SCALE = 1_000_000
IDENTITY_TRANSFORM = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)


def _geometry(document):
    bounds = document.find("Bounds")
    children = bounds.findall("Children/Item") if bounds is not None else []
    if len(children) != 1 or bounds.get("type") != "Composite" or children[0].get("type") != "GeometryBVH":
        raise ValueError("Expected the Triad collision's single GeometryBVH bound.")
    geometry = children[0]
    transform = (geometry.findtext("CompositeTransform") or "").split()
    if tuple(map(float, transform)) != IDENTITY_TRANSFORM:
        raise ValueError("The Triad collision bound must have its original identity transform.")
    if geometry.find("VerticesShrunk") is not None:
        raise ValueError("The Triad collision XML has an unexpected secondary vertex array.")
    return geometry


def _read_array(element, convert, width):
    if element is None or not element.text:
        return []
    values = [
        tuple(convert(value.strip()) for value in row.split(","))
        for row in element.text.splitlines()
        if row.strip()
    ]
    if any(len(value) != width for value in values):
        raise ValueError("The Triad collision XML contains a malformed vertex array.")
    return values


def _append_array(element, rows):
    if rows:
        element.text = (element.text or "").rstrip() + "\n" + "\n".join("     " + row for row in rows) + "\n    "


def _position_key(point):
    return tuple(round(value * POSITION_KEY_SCALE) for value in point)


def _color_at(point, triangle, colors):
    first, second, third = triangle
    along_ab = _subtract_vector(second, first)
    along_ac = _subtract_vector(third, first)
    direction = _cross_3d(along_ab, along_ac)
    axis = max(range(3), key=lambda axis: abs(direction[axis]))
    offset = _subtract_vector(point, first)
    beta = _cross_3d(offset, along_ac)[axis] / direction[axis]
    gamma = _cross_3d(along_ab, offset)[axis] / direction[axis]
    alpha = 1.0 - beta - gamma
    return tuple(
        max(0, min(255, round(alpha * a + beta * b + gamma * c)))
        for a, b, c in zip(*colors)
    )


def _keep_after_cuts(triangle, selections):
    retained = [triangle]
    affected = False
    for selection in selections:
        if not retained:
            break
        remaining = []
        for piece in retained:
            coverage, outside, _ = selection.clip(piece)
            if coverage < MINIMUM_CUT_COVERAGE:
                remaining.append(piece)
                continue
            affected = True
            if coverage <= 1.0 - MINIMUM_CUT_COVERAGE:
                remaining.extend(outside)
        retained = remaining
    return retained if affected else None


def cut_collision_xml(source_xml, destination_xml, selections, *, removal_boxes=(), object_selections=()):
    """Save original collision XML with edited triangles and return the cut count."""
    source = Path(source_xml)
    destination = Path(destination_xml)
    if source.resolve() == destination.resolve():
        raise ValueError("Choose a separate output path for the original collision XML.")

    wall_selections = [WallSelection(polygons, tolerance) for polygons, tolerance in selections]
    walls = [selection for selection in wall_selections if selection]
    if not walls and not removal_boxes and not object_selections:
        copyfile(source, destination)
        return 0

    document = ET.parse(source)
    geometry = _geometry(document)
    center_element = geometry.find("GeometryCenter")
    vertex_element = geometry.find("Vertices")
    color_element = geometry.find("VertexColours")
    polygon_element = geometry.find("Polygons")
    local_vertices = _read_array(vertex_element, float, 3)
    colors = _read_array(color_element, int, 4)
    if center_element is None or not local_vertices or polygon_element is None:
        raise ValueError("The Triad collision XML is missing geometry data.")
    if colors and len(colors) != len(local_vertices):
        raise ValueError("Triad collision vertex colors do not align with the vertices.")
    if any(channel < 0 or channel > 255 for color in colors for channel in color):
        raise ValueError("The Triad collision XML contains a color outside the RGBA byte range.")

    center = tuple(float(center_element.attrib[axis]) for axis in "xyz")
    world_vertices = [tuple(value + origin for value, origin in zip(point, center)) for point in local_vertices]
    vertex_lookup = {}
    for index, point in enumerate(world_vertices):
        color = colors[index] if colors else None
        vertex_lookup.setdefault((_position_key(point), color), index)

    original_count = len(world_vertices)
    output_polygons = []
    changed_count = 0
    indices_by_polygon = []
    for polygon in polygon_element:
        if polygon.tag != "Triangle":
            raise ValueError(f"Unexpected collision polygon type {polygon.tag} in the Triad shell.")
        indices = tuple(int(polygon.attrib[f"v{i}"]) for i in range(1, 4))
        if any(index < 0 or index >= original_count for index in indices):
            raise ValueError("The Triad collision XML contains an out-of-range triangle index.")
        indices_by_polygon.append(indices)
    triangles = [tuple(world_vertices[index] for index in indices) for indices in indices_by_polygon]
    object_faces = set()
    for selected_polygons, tolerance in object_selections:
        object_faces.update(matching_component_faces(triangles, selected_polygons, tolerance,
                                                      vertex_indices=indices_by_polygon))
    for index, (polygon, indices, triangle) in enumerate(zip(polygon_element, indices_by_polygon, triangles)):
        if index in object_faces or any(contains(triangle, box) for box in removal_boxes):
            changed_count += 1
            continue
        retained = _keep_after_cuts(triangle, walls)
        if retained is None:
            output_polygons.append(polygon)
            continue
        changed_count += 1
        if not retained:
            continue

        flags = tuple(polygon.get(f"f{i}", "0") for i in range(1, 4))
        original_corners = dict(zip(triangle, zip(indices, flags)))
        triangle_colors = tuple(colors[index] for index in indices) if colors else ()

        def corner_at(point):
            if point in original_corners:
                return original_corners[point]
            if not flags[0] == flags[1] == flags[2]:
                raise ValueError("A clipped Triad collision triangle has mixed vertex flags.")
            color = _color_at(point, triangle, triangle_colors) if triangle_colors else None
            key = _position_key(point), color
            if key not in vertex_lookup:
                if len(world_vertices) >= VERTEX_INDEX_LIMIT:
                    raise ValueError("These cuts exceed the collision vertex limit. Export fewer walls in one edit.")
                vertex_lookup[key] = len(world_vertices)
                world_vertices.append(point)
                if triangle_colors:
                    colors.append(color)
            return vertex_lookup[key], flags[0]

        for piece in retained:
            # The matcher returns convex pieces in the original triangle's winding.
            corners = [corner_at(point) for point in piece]
            for second, third in zip(corners[1:], corners[2:]):
                fan = corners[0], second, third
                v1, v2, v3 = (world_vertices[vertex] for vertex, _ in fan)
                normal = _cross_3d(_subtract_vector(v2, v1), _subtract_vector(v3, v1))
                if _dot(normal, normal) <= 1e-16:
                    continue
                attributes = polygon.attrib.copy()
                for corner, (vertex, flag) in enumerate(fan, 1):
                    attributes[f"v{corner}"] = str(vertex)
                    attributes[f"f{corner}"] = flag
                replacement = ET.Element("Triangle", attributes)
                replacement.tail = polygon.tail
                output_polygons.append(replacement)

    if not changed_count:
        copyfile(source, destination)
        return 0
    if len(output_polygons) > BVH_POLYGON_LIMIT:
        raise ValueError("These cuts exceed the collision BVH polygon limit.")

    _append_array(vertex_element, [
        ", ".join(format(value - origin, ".9g") for value, origin in zip(point, center))
        for point in world_vertices[original_count:]
    ])
    if colors:
        _append_array(color_element, [", ".join(map(str, color)) for color in colors[original_count:]])
    # CodeWalker rebuilds triangle adjacency and the BVH from the saved indices.
    polygon_element[:] = output_polygons
    document.write(destination, encoding="utf-8", xml_declaration=True)
    return changed_count
