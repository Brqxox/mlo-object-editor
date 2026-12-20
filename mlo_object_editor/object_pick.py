# SPDX-FileCopyrightText: 2026 Brqxox
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pick geometric objects and find their independently removable collision surfaces."""

from collections import defaultdict
from itertools import chain

from .matching import WallSelection, _bounds, _surface_normal


MINIMUM_COMPONENT_COVERAGE = 0.98
SEAM_DECIMALS = 6


def _edge(a, b):
    return (a, b) if a < b else (b, a)


def _face_neighbors(polygons, topology):
    """Join faces at their edges, including duplicated vertices along draw seams."""
    grouped_edges = defaultdict(list)
    for face_index, (points, vertices) in enumerate(zip(polygons, topology)):
        welded = tuple(tuple(round(axis, SEAM_DECIMALS) for axis in point) for point in points)
        for a, b, va, vb in zip(welded, (*welded[1:], welded[0]), vertices, (*vertices[1:], vertices[0])):
            if a != b:
                grouped_edges[_edge(a, b)].append((face_index, _edge(va, vb)))

    neighbors = [set() for _ in polygons]
    for links in grouped_edges.values():
        if len(links) == 2:
            a, b = links[0][0], links[1][0]
            neighbors[a].add(b)
            neighbors[b].add(a)
        elif len(links) > 2:
            # If several unrelated surfaces occupy one edge, use only their
            # original index topology to resolve which faces belong together.
            by_topology = defaultdict(list)
            for face, edge in links:
                by_topology[edge].append(face)
            for face, *others in by_topology.values():
                neighbors[face].update(others)
                for other in others:
                    neighbors[other].add(face)
    return neighbors


def _connected_faces(seed, neighbors):
    found = {seed}
    pending = [seed]
    while pending:
        for neighbor in neighbors[pending.pop()] - found:
            found.add(neighbor)
            pending.append(neighbor)
    return found


def _mesh_faces(obj, faces):
    matrix = obj.matrix_world
    points = [tuple(matrix @ vertex.co) for vertex in obj.data.vertices]
    topology = [tuple(face.vertices) for face in faces]
    polygons = [tuple(points[vertex] for vertex in vertices) for vertices in topology]
    return polygons, topology


def select_object_faces(obj, seed_index, *, whole_model=False):
    """Select a connected mesh object, welding draw seams for the pick only."""
    if obj.type != "MESH" or not 0 <= seed_index < len(obj.data.polygons):
        return set()
    if obj.data.polygons[seed_index].hide:
        return set()
    faces = [face for face in obj.data.polygons if not face.hide]
    if whole_model:
        return {face.index for face in faces}

    polygons, topology = _mesh_faces(obj, faces)
    seed = next(index for index, face in enumerate(faces) if face.index == seed_index)
    connected = _connected_faces(seed, _face_neighbors(polygons, topology))
    return {faces[index].index for index in connected}


def matching_component_faces(polygons, selected_polygons, distance_tolerance, *, vertex_indices=None):
    """Find full independent collision components matching a render selection.

    Both arguments are iterables of world-coordinate polygons. Return indices
    into the first input. Optional original vertex indices disambiguate edges
    where several surfaces share a position but have different topology.
    """
    selected = [tuple(tuple(point) for point in polygon) for polygon in selected_polygons]
    surfaces = WallSelection(selected, distance_tolerance, all_orientations=True)
    if not len(surfaces):
        return set()

    polygons = [tuple(tuple(point) for point in polygon) for polygon in polygons]
    if not polygons:
        return set()
    if vertex_indices is None:
        vertex_indices = polygons
    else:
        vertex_indices = list(vertex_indices)
    if len(polygons) != len(vertex_indices) or any(
        len(points) < 3 or len(points) != len(vertices) for points, vertices in zip(polygons, vertex_indices)
    ):
        raise ValueError("Collision face geometry and topology do not match.")

    limits = _bounds(chain.from_iterable(selected), distance_tolerance)
    candidates = {
        index for index, polygon in enumerate(polygons)
        if all(low <= value <= high for point in polygon for value, (low, high) in zip(point, limits))
    }
    if not candidates:
        return set()

    neighbors = _face_neighbors(polygons, vertex_indices)
    seen = set()
    matched = set()
    for index in candidates:
        if index in seen:
            continue
        component = _connected_faces(index, neighbors)
        seen.update(component)
        if not component <= candidates:
            continue
        # A degenerate triangle has no coverable area. Preserve a degenerate-only
        # component, but do not let a redundant triangle veto a complete match.
        surfaces_to_check = [polygons[face] for face in component if _surface_normal(polygons[face]) is not None]
        if surfaces_to_check and all(surfaces.coverage(polygon) >= MINIMUM_COMPONENT_COVERAGE
                                     for polygon in surfaces_to_check):
            matched.update(component)
    return matched


def match_collision_components(obj, selected_polygons, distance_tolerance):
    """Return matching face indices on a Blender collision mesh or primitive."""
    if obj.type != "MESH":
        return set()
    polygons, topology = _mesh_faces(obj, obj.data.polygons)
    return matching_component_faces(polygons, selected_polygons, distance_tolerance, vertex_indices=topology)
