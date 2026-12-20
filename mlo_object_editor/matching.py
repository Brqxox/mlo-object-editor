# SPDX-FileCopyrightText: 2026 Brqxox
# SPDX-License-Identifier: GPL-3.0-or-later

"""Measure how much of a collision face is covered by selected drawable walls."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import product
from math import floor, isfinite, sqrt


EPSILON = 1e-8
MINIMUM_CUT_COVERAGE = 0.0001
MAX_VERTICAL_NORMAL = 0.40
MIN_PLANE_ALIGNMENT = 0.98
CELL_SIZE = 2.0
MAX_CELLS = 4096


def _subtract_vector(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _cross_3d(a, b):
    ax, ay, az = a
    bx, by, bz = b
    return ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx


def _surface_normal(points):
    if len(points) < 3:
        return None

    area_vector = [0.0, 0.0, 0.0]
    origin = points[0]
    for a, b in zip(points[1:], points[2:]):
        triangle_vector = _cross_3d(_subtract_vector(a, origin), _subtract_vector(b, origin))
        for axis, value in enumerate(triangle_vector):
            area_vector[axis] += value

    length = sqrt(_dot(area_vector, area_vector))
    if length <= EPSILON:
        return None
    return tuple(value / length for value in area_vector)


def _wall_normal(points):
    normal = _surface_normal(points)
    return normal if normal is not None and abs(normal[2]) <= MAX_VERTICAL_NORMAL else None


def _cross_2d(a, b, point):
    return (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0])


def _signed_area(points):
    return sum(_cross_2d(points[0], a, b) for a, b in zip(points[1:], points[2:])) * 0.5


def _triangulation(points):
    """Return indices of counterclockwise triangles in a simple polygon."""
    area = _signed_area(points)
    if abs(area) <= EPSILON:
        return ()
    indices = list(range(len(points)))
    if area < 0:
        indices.reverse()

    triangles = []
    while len(indices) > 3:
        for offset, middle in enumerate(indices):
            previous = indices[offset - 1]
            following = indices[(offset + 1) % len(indices)]
            a, b, c = points[previous], points[middle], points[following]
            turn = _cross_2d(a, b, c)
            if abs(turn) <= EPSILON:
                indices.pop(offset)
                break
            if turn < 0:
                continue
            if any(
                _cross_2d(a, b, points[i]) >= -EPSILON
                and _cross_2d(b, c, points[i]) >= -EPSILON
                and _cross_2d(c, a, points[i]) >= -EPSILON
                for i in indices
                if i not in (previous, middle, following)
            ):
                continue
            triangles.append((previous, middle, following))
            indices.pop(offset)
            break
        else:
            return ()

    if _signed_area([points[i] for i in indices]) > EPSILON:
        triangles.append(tuple(indices))
    return triangles


def _bounds(points, padding=0.0):
    return tuple((min(axis) - padding, max(axis) + padding) for axis in zip(*points))


def _intersects(first, second):
    return all(low <= other_high and other_low <= high for (low, high), (other_low, other_high) in zip(first, second))


def _cells(bounds):
    ranges = [range(floor(low / CELL_SIZE), floor(high / CELL_SIZE) + 1) for low, high in bounds]
    if len(ranges[0]) * len(ranges[1]) * len(ranges[2]) > MAX_CELLS:
        return None
    return product(*ranges)


def _split(points, distance):
    """Split a polygon at a line or plane described by a signed distance."""
    inside = []
    outside = []
    previous = points[-1]
    previous_distance = distance(previous)
    for current in points:
        current_distance = distance(current)
        if previous_distance * current_distance < 0:
            weight = previous_distance / (previous_distance - current_distance)
            crossing = tuple(a + (b - a) * weight for a, b in zip(previous, current))
            inside.append(crossing)
            outside.append(crossing)
        if current_distance >= 0:
            inside.append(current)
        if current_distance <= 0:
            outside.append(current)
        previous = current
        previous_distance = current_distance
    return inside, outside


def _remove_overlap(piece, cutter):
    """Partition a convex piece into its exterior and intersection with the cutter."""
    remainder = []
    interior = piece
    for a, b in zip(cutter, cutter[1:] + cutter[:1]):
        if a == b:
            continue
        interior, outside = _split(interior, lambda point: _cross_2d(a, b, point))
        if len(interior) < 3 or _signed_area(interior) <= EPSILON:
            # The cutter misses this piece. Keep it whole for subsequent cuts.
            return [piece], None
        if len(outside) >= 3 and _signed_area(outside) > EPSILON:
            remainder.append(outside)
    return remainder, interior


def _distinct_vertices(points):
    vertices = [points[0]]
    for point in points[1:]:
        edge = _subtract_vector(point, vertices[-1])
        if _dot(edge, edge) > EPSILON ** 2:
            vertices.append(point)
    if len(vertices) > 1:
        closing_edge = _subtract_vector(vertices[-1], vertices[0])
        if _dot(closing_edge, closing_edge) <= EPSILON ** 2:
            vertices.pop()
    return vertices


@dataclass
class _Wall:
    normal: tuple
    triangles: list
    bounds: tuple


class WallSelection:
    """Find projected coverage against selected surfaces, in world units."""

    def __init__(self, polygons, distance_tolerance, *, all_orientations=False):
        if not isfinite(distance_tolerance) or distance_tolerance <= 0:
            raise ValueError("Wall matching distance must be positive")

        self.distance_tolerance = distance_tolerance
        self._surface_normal = _surface_normal if all_orientations else _wall_normal
        self._walls = []
        self._grid = defaultdict(list)
        self._large_walls = []

        for polygon in polygons:
            points = tuple(tuple(point) for point in polygon)
            normal = self._surface_normal(points)
            if normal is None:
                continue
            dropped_axis = max(range(3), key=lambda axis: abs(normal[axis]))
            projected = [point[:dropped_axis] + point[dropped_axis + 1:] for point in points]
            triangles = [tuple(points[i] for i in indices) for indices in _triangulation(projected)]
            if not triangles:
                continue

            wall_bounds = _bounds(points, distance_tolerance)
            wall_index = len(self._walls)
            self._walls.append(_Wall(normal, triangles, wall_bounds))
            cells = _cells(wall_bounds)
            if cells is None:
                self._large_walls.append(wall_index)
            else:
                for cell in cells:
                    self._grid[cell].append(wall_index)

    def __len__(self):
        return len(self._walls)

    def _nearby(self, bounds):
        cells = _cells(bounds)
        if cells is None:
            return self._walls
        candidate_indices = set(self._large_walls)
        for cell in cells:
            candidate_indices.update(self._grid.get(cell, ()))
        return [self._walls[index] for index in sorted(candidate_indices)]

    def coverage(self, polygon):
        """Return a fraction of a collision face covered by the selected walls."""
        return self._measure(polygon, keep_pieces=False)[0]

    def clip(self, polygon):
        """Return (coverage, retained pieces, overlapping pieces) in world space.

        Untouched polygons are returned as supplied. Affected pieces are convex
        and follow the collision polygon's original winding.
        """
        return self._measure(polygon, keep_pieces=True)

    def _measure(self, polygon, keep_pieces):
        if not self._walls and not keep_pieces:
            return 0.0, (), ()
        points = tuple(tuple(point) for point in polygon)
        untouched = 0.0, (points,) if keep_pieces else (), ()
        normal = self._surface_normal(points)
        if not self._walls or normal is None:
            return untouched

        face_bounds = _bounds(points)
        nearby_walls = self._nearby(face_bounds)
        if not nearby_walls:
            return untouched

        reference = (0.0, 0.0, 1.0) if abs(normal[2]) < 0.9 else (1.0, 0.0, 0.0)
        tangent = _cross_3d(reference, normal)
        tangent_length = sqrt(_dot(tangent, tangent))
        u = tuple(value / tangent_length for value in tangent)
        v = _cross_3d(normal, u)
        origin = points[0]

        def project(point):
            offset = _subtract_vector(point, origin)
            return _dot(offset, u), _dot(offset, v)

        projected_face = [project(point) for point in points]
        uncovered = [tuple(projected_face[i] for i in triangle) for triangle in _triangulation(projected_face)]
        full_area = sum(_signed_area(piece) for piece in uncovered)
        if full_area <= EPSILON:
            return untouched

        covered = []
        tolerance = self.distance_tolerance
        for wall in nearby_walls:
            if not _intersects(face_bounds, wall.bounds) or abs(_dot(normal, wall.normal)) < MIN_PLANE_ALIGNMENT:
                continue
            for triangle in wall.triangles:
                clipped, _ = _split(triangle, lambda point: tolerance + _dot(_subtract_vector(point, origin), normal))
                if len(clipped) < 3:
                    continue
                clipped, _ = _split(clipped, lambda point: tolerance - _dot(_subtract_vector(point, origin), normal))
                if len(clipped) < 3:
                    continue
                cutter = [project(point) for point in clipped]
                cutter_area = _signed_area(cutter)
                if abs(cutter_area) <= EPSILON:
                    continue
                if cutter_area < 0:
                    cutter.reverse()
                cutter_bounds = _bounds(cutter)

                # Subtract from the uncovered region so overlapping render faces
                # cannot count the same collision surface more than once.
                remaining = []
                for piece in uncovered:
                    if _intersects(_bounds(piece), cutter_bounds):
                        outside, overlap = _remove_overlap(piece, cutter)
                        remaining.extend(outside)
                        if keep_pieces and overlap is not None:
                            covered.append(overlap)
                    else:
                        remaining.append(piece)
                uncovered = remaining
                if not uncovered:
                    break
            if not uncovered:
                break

        remaining_area = sum(_signed_area(piece) for piece in uncovered)
        coverage = min(1.0, max(0.0, 1.0 - remaining_area / full_area))
        if not keep_pieces:
            return coverage, (), ()
        if not covered:
            return untouched

        original_vertices = dict(zip(projected_face, points))

        def lift(piece):
            vertices = []
            for point in _distinct_vertices(piece):
                original = original_vertices.get(point)
                if original is not None:
                    vertices.append(original)
                else:
                    x, y = point
                    vertices.append(tuple(start + a * x + b * y for start, a, b in zip(origin, u, v)))
            return tuple(vertices)

        return coverage, tuple(lift(piece) for piece in uncovered), tuple(lift(piece) for piece in covered)
