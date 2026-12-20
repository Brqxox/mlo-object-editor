# SPDX-FileCopyrightText: 2026 Brqxox
# SPDX-License-Identifier: GPL-3.0-or-later

"""Select a wall by following the clicked face across geometric seams."""

from collections import defaultdict
from itertools import product
from math import dist, floor

from .matching import WallSelection, _cross_3d, _dot, _subtract_vector, _wall_normal


SEAM_DISTANCE = 0.004
COPLANAR_DISTANCE = 0.008
PLANE_ALIGNMENT = 0.985
OPPOSITE_MINIMUM_DISTANCE = 0.015
OPPOSITE_MINIMUM_COVERAGE = 0.96
DEPTH_BAND = 0.02
NEIGHBOR_CELLS = tuple(product((-1, 0, 1), repeat=3))


def _seam_ids(points, faces):
    """Identify near-coincident mesh vertices even if they have separate indices."""
    groups = defaultdict(list)
    ids = {}
    vertices = {vertex for face in faces.values() for vertex in face.vertices}
    for index in sorted(vertices):
        point = points[index]
        cell = tuple(floor(value / SEAM_DISTANCE) for value in point)
        candidate = None
        closest = SEAM_DISTANCE
        for dx, dy, dz in NEIGHBOR_CELLS:
            nearby = cell[0] + dx, cell[1] + dy, cell[2] + dz
            for other in groups.get(nearby, ()):
                distance = dist(point, points[other])
                if distance <= closest:
                    candidate = other
                    closest = distance
        if candidate is None:
            groups[cell].append(index)
            candidate = index
        ids[index] = candidate
    return ids


def _planar_island(seed_index, faces, points):
    ids = _seam_ids(points, faces)
    faces_by_edge = defaultdict(list)
    edges_by_face = {}
    for index, face in faces.items():
        vertices = [ids[vertex] for vertex in face.vertices]
        edges = []
        for a, b in zip(vertices, vertices[1:] + vertices[:1]):
            if a != b:
                edge = (min(a, b), max(a, b))
                edges.append(edge)
                faces_by_edge[edge].append(index)
        edges_by_face[index] = edges

    selected = {seed_index}
    remaining = [seed_index]
    while remaining:
        index = remaining.pop()
        for edge in edges_by_face[index]:
            for neighbor in faces_by_edge.pop(edge, ()):
                if neighbor not in selected:
                    selected.add(neighbor)
                    remaining.append(neighbor)
    return selected


def _projected_area(points, normal):
    origin = points[0]
    crosses = (
        _cross_3d(_subtract_vector(a, origin), _subtract_vector(b, origin))
        for a, b in zip(points[1:], points[2:])
    )
    return abs(sum(_dot(cross, normal) for cross in crosses)) * 0.5


def _opposing_faces(front, back, points, normal, wall_depth):
    walls = WallSelection((tuple(points[i] for i in face.vertices) for face in front), wall_depth)
    bands = []
    for depth, face in sorted(back, key=lambda entry: entry[0]):
        vertices = tuple(points[i] for i in face.vertices)
        coverage = walls.coverage(vertices)
        if coverage < OPPOSITE_MINIMUM_COVERAGE:
            continue
        area = _projected_area(vertices, normal)
        if not bands or depth - bands[-1][0] > DEPTH_BAND:
            bands.append((depth, area, [face.index]))
        else:
            band_depth, band_area, indices = bands[-1]
            indices.append(face.index)
            bands[-1] = band_depth, band_area + area, indices

    if not bands:
        return set()
    # A thin trim fragment can sit ahead of the actual back surface. Prefer
    # the nearest depth with coverage comparable to the strongest candidate.
    minimum_area = max(area for _, area, _ in bands) * 0.5
    return set(next(indices for _, area, indices in bands if area >= minimum_area))


def geometric_wall_faces(obj, seed_index, wall_depth):
    """Return drawable polygon indices for a clicked wall and its opposing skin."""
    if obj.type != "MESH" or not 0 <= seed_index < len(obj.data.polygons):
        return set()

    matrix = obj.matrix_world
    points = [tuple(matrix @ vertex.co) for vertex in obj.data.vertices]
    polygons = obj.data.polygons
    seed = polygons[seed_index]
    seed_points = tuple(points[index] for index in seed.vertices)
    normal = _wall_normal(seed_points)
    if normal is None:
        return set()

    origin = seed_points[0]
    offsets = [_dot(_subtract_vector(point, origin), normal) for point in points]
    front = {seed_index: seed}
    back = []
    for face in polygons:
        if face.index == seed_index:
            continue
        distances = [offsets[index] for index in face.vertices]
        low, high = min(distances), max(distances)
        same_plane = low >= -COPLANAR_DISTANCE and high <= COPLANAR_DISTANCE
        behind = low >= -wall_depth and high <= -OPPOSITE_MINIMUM_DISTANCE
        if not same_plane and not behind:
            continue
        face_normal = _wall_normal(tuple(points[index] for index in face.vertices))
        if face_normal is None:
            continue
        alignment = _dot(normal, face_normal)
        if same_plane and alignment >= PLANE_ALIGNMENT:
            front[face.index] = face
        if behind and alignment <= -PLANE_ALIGNMENT:
            depth = -sum(distances) / len(distances)
            back.append((depth, face))

    selected = _planar_island(seed_index, front, points)
    if back:
        selected.update(_opposing_faces((front[index] for index in selected), back, points, normal, wall_depth))
    return selected
