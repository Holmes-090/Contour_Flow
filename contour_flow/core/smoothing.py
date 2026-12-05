# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional, scale-aware smoothing of contour lines.

1. Simplify (Douglas-Peucker, ``native:simplifygeometries``): removes the
   one-vertex-per-cell noise of GDAL contours.
2. Densify (``native:densifygeometriesgivenaninterval``): bounds the segment
   length, and so how far step 3 can move a line.
3. Chaikin corner cutting (``native:smoothgeometry``).
4. Validate: invalid geometries, and crossings between lines of different
   value. If there are any, the next milder setting is used.

Lines are smoothed *before* clipping, so the clip edge stays exact for any
boundary shape.

Smoothing changes contour geometry only. Source values and the surface
raster are untouched. It is cosmetic, and it can move lines slightly away
from the interpolated values, which is why it is off by default and
recorded in the metadata. Smoothing never makes contours more accurate.
"""

from qgis.core import QgsGeometry, QgsSpatialIndex

from ..utils.qgis_helpers import result_vector_layer, run_algorithm
from . import ContourCancelled

SMOOTH_ALGORITHM = "native:smoothgeometry"
SIMPLIFY_ALGORITHM = "native:simplifygeometries"
DENSIFY_ALGORITHM = "native:densifygeometriesgivenaninterval"

#: Displacement (Hausdorff distance, the costly part) is measured only below
#: this many vertices. Crossings and validity are ALWAYS checked: about 4 s for
#: 1.7 million vertices on the development machine.
DISPLACEMENT_MAX_VERTICES = 400_000


def simplify_lines(lines, tolerance, context, feedback):
    """Douglas-Peucker simplification (QGIS "Simplify"), the first smoothing step."""
    result = run_algorithm(
        SIMPLIFY_ALGORITHM,
        {"INPUT": lines, "METHOD": 0, "TOLERANCE": tolerance, "OUTPUT": "memory:"},
        context,
        feedback,
    )
    return result_vector_layer(result["OUTPUT"], lines.name())


def densify_lines(lines, interval, context, feedback):
    """Add vertices so no segment is longer than ``interval`` (QGIS "Densify by interval")."""
    result = run_algorithm(
        DENSIFY_ALGORITHM, {"INPUT": lines, "INTERVAL": interval, "OUTPUT": "memory:"}, context, feedback
    )
    return result_vector_layer(result["OUTPUT"], lines.name())


def vertex_count(lines):
    return sum(f.geometry().constGet().nCoordinates() for f in lines.getFeatures() if not f.geometry().isNull())


def max_displacement(smoothed, original):
    """Largest Hausdorff distance between each smoothed line and its original, or ``None``.

    Features are paired in order (the QGIS algorithms keep feature order).
    """
    if smoothed.featureCount() != original.featureCount():
        return None
    pairs = list(zip(smoothed.getFeatures(), original.getFeatures()))
    if vertex_count(smoothed) > DISPLACEMENT_MAX_VERTICES:
        return None
    worst = 0.0
    for new, old in pairs:
        if new.geometry().isNull() or old.geometry().isNull():
            continue
        worst = max(worst, new.geometry().hausdorffDistance(old.geometry()))
    return worst


def smooth_validated(lines, cell_size, steps, context, feedback):
    """Scale-aware smoothing with validation. Returns ``(lines, applied, rejected)``.

    ``steps`` are ``(iterations, offset, simplify_cells, segment_cells)`` from
    the chosen setting to milder ones. The first result without invalid
    geometries or crossings of different levels is kept. If every step has
    problems, the unsmoothed lines are returned with ``applied = None``.
    ``rejected`` lists ``(step, invalid, crossings)`` for rejected steps.
    Every result is checked, whatever its size: a smoothed result is never
    returned unchecked.
    """
    rejected = []
    for step in steps:
        iterations, offset, simplify, segment = step
        result = lines
        if simplify > 0:
            result = simplify_lines(result, simplify * cell_size, context, feedback)
        if segment > 0:
            result = densify_lines(result, segment * cell_size, context, feedback)
        result = smooth_lines(result, iterations, offset, context, feedback)
        invalid, crossings = geometry_problems(result, feedback=feedback)
        if feedback is not None and feedback.isCanceled():
            raise ContourCancelled("Cancelled.")  # an interrupted check proves nothing
        if not invalid and not crossings:
            return result, step, rejected
        rejected.append((step, invalid, crossings))
    return lines, None, rejected


def geometry_problems(lines, value_field="value", feedback=None):
    """Return ``(invalid_count, crossing_pairs)`` for a contour layer.

    A crossing is two lines with *different* contour values that intersect;
    contours of a continuous surface never do, so any crossing means the
    geometry was distorted (e.g. by smoothing).
    """
    features = {f.id(): f for f in lines.getFeatures()}
    invalid = sum(1 for f in features.values() if not f.geometry().isGeosValid())
    index = QgsSpatialIndex()
    for feature in features.values():
        index.addFeature(feature)
    crossings = 0
    for fid, feature in features.items():
        if feedback is not None and feedback.isCanceled():
            break
        geometry = feature.geometry()
        engine = QgsGeometry.createGeometryEngine(geometry.constGet())
        engine.prepareGeometry()
        for other_id in index.intersects(geometry.boundingBox()):
            if other_id <= fid:
                continue
            other = features[other_id]
            if other[value_field] != feature[value_field] and engine.intersects(other.geometry().constGet()):
                crossings += 1
    return invalid, crossings


def smooth_lines(lines, iterations, offset, context, feedback):
    """Return a smoothed memory copy of ``lines``."""
    result = run_algorithm(
        SMOOTH_ALGORITHM,
        {"INPUT": lines, "ITERATIONS": iterations, "OFFSET": offset, "MAX_ANGLE": 180.0, "OUTPUT": "memory:"},
        context,
        feedback,
    )
    return result_vector_layer(result["OUTPUT"], lines.name())
