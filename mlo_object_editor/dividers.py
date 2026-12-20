# SPDX-FileCopyrightText: 2026 Brqxox
# SPDX-License-Identifier: GPL-3.0-or-later

"""The detached divider assemblies around the Triad main room."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Divider:
    render_box: tuple
    collision_box: tuple

    def render_faces(self, mesh, coords):
        return {polygon.index for polygon in mesh.polygons
                if contains((coords[i] for i in polygon.vertices), self.render_box)}


def contains(points, box):
    return all(all(low <= value <= high for value, (low, high) in zip(point, box)) for point in points)


def _box(x_min, x_max, y_min, y_max, z_min):
    return ((x_min, x_max), (y_min, y_max), (z_min, -1.90))


# Each box contains one complete assembly in the drawable and the original YBN.
_ASSEMBLY_EXTENTS = (
    (-4.62973, -2.43031, -.12187, .08756, -3.79452),
    (-2.31992, -.12055, -.11951, .08992, -3.79512),
    (.00565, 2.20474, -.12234, .08709, -3.79573),
    (2.33746, 4.53655, -.11289, .09654, -3.79634),
    (.11808, .32761, 2.74926, 4.94789, -3.7944),
    (-4.63158, -2.4328, -5.11629, -4.90692, -3.79599),
    (2.30268, 4.50181, -5.11503, -4.9055, -3.79781),
    (2.32193, 2.56936, -7.32202, -5.12327, -3.79795),
    (-4.66172, -2.46230, -10.15949, -9.94959, -3.79747),
    (2.30361, 4.50271, -10.11069, -9.90093, -3.79929),
)
_ASSEMBLY_BOXES = tuple(_box(*extent) for extent in _ASSEMBLY_EXTENTS)
DIVIDERS = tuple(Divider(box, box) for box in _ASSEMBLY_BOXES)


def divider_at(points):
    points = tuple(points)
    return next((divider for divider in DIVIDERS if contains(points, divider.render_box)), None)
