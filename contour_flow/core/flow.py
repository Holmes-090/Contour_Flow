# SPDX-License-Identifier: GPL-2.0-or-later
"""Groundwater flow-direction arrows from the interpolated head surface.

Method (deterministic, documented in the layer metadata):

1. Seed points on a regular grid over the *support area* (convex hull of the
   wells by default), spaced for about the requested number of arrows.
2. At each seed, the head gradient is estimated by **central finite
   differences** of the interpolated surface raster, sampled at +/- d in x
   and y (``QgsRasterDataProvider.sample``). The sampling distance d also
   smooths the direction over that scale.
3. Flow direction is -grad(h): the direction of steepest *decrease* of
   hydraulic head. Azimuth is clockwise from grid north.
   Azimuths need a CRS whose effective horizontal CRS is a projected map grid
   (``direction_support``; bound and compound CRSs are resolved first).
   Geographic, geocentric, local engineering and unknown CRSs have no
   defensible grid north: azimuth and direction are left empty.
   The ``gradient`` field is the head change per map unit (e.g. head units
   per metre). It equals the dimensionless hydraulic gradient only when heads
   use the same length unit, which the plugin cannot confirm, so no
   dimensionless gradient is reported.
4. A seed gets an arrow only if all four samples have values (i.e. the
   surface is supported there) and the arrow lies inside the support area.

Arrows are an interpretation of the interpolated surface's gradient, not
measured flow; no velocities or fluxes are computed.
"""

import math

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsUnitTypes,
    QgsVectorLayer,
)

from . import groundwater as gw

#: Horizontal CRS types with a map grid, so "grid north" is defined.
GRID_CRS_TYPES = (Qgis.CrsType.Projected, Qgis.CrsType.DerivedProjected)
_UNSUPPORTED_REASONS = {
    Qgis.CrsType.Geographic2d: "is geographic: degrees of longitude and latitude differ in length",
    Qgis.CrsType.Geographic3d: "is geographic: degrees of longitude and latitude differ in length",
    Qgis.CrsType.Geocentric: "is geocentric (Earth-centred X/Y/Z), not a map grid",
    Qgis.CrsType.Engineering: "is a local engineering CRS, whose orientation to north is not known",
}


def is_angular(crs):
    """True when ``crs`` measures in degrees (or another angle), bound or compound CRSs included.

    ``isGeographic()`` is False for a geographic CRS wrapped in a bound CRS, so
    the map units decide.
    """
    if crs is None or not crs.isValid():
        return False
    return crs.isGeographic() or QgsUnitTypes.unitType(crs.mapUnits()) == Qgis.DistanceUnitType.Geographic


def effective_horizontal_crs(crs):
    """The CRS that actually defines the horizontal coordinates of ``crs``, or an invalid CRS.

    * A compound CRS resolves to its horizontal component (``horizontalCrs()``).
    * A bound CRS (a CRS "bound" to WGS 84 by a datum transformation, e.g. WKT
      ``BOUNDCRS[SOURCECRS[...]...]``) describes its coordinates with its source
      CRS. QGIS 3.44 has no accessor for that source and ``horizontalCrs()``
      returns the bound CRS itself, so the source is resolved through PROJ's own
      export: ``toProj()`` writes the source definition (plus ``+towgs84``) and
      ``fromProj()`` reads it back as an ordinary projected or geographic CRS.
      This is used only to classify the coordinates, never to transform data.
      If the source cannot be resolved, an invalid CRS is returned, which
      suppresses directions.
    """
    current = crs
    for _step in range(4):  # compound -> bound -> source: a few levels at most
        if current is None or not current.isValid():
            break
        horizontal = current.horizontalCrs()
        if not horizontal.isValid():
            break
        if horizontal.type() != Qgis.CrsType.Bound:
            return horizontal
        definition = horizontal.toProj()
        source = QgsCoordinateReferenceSystem.fromProj(definition) if definition else QgsCoordinateReferenceSystem()
        if not source.isValid() or source.type() == Qgis.CrsType.Bound or source == horizontal:
            break
        current = source
    return QgsCoordinateReferenceSystem()


def direction_support(crs):
    """Can arrows get a compass/grid-north direction in ``crs``? Returns ``(supported, reason)``.

    The single test used for azimuths, the gradient field, the general
    direction, the planning warning, the summary and the metadata. Only a valid
    CRS whose effective horizontal CRS (see ``effective_horizontal_crs``) is a
    projected map grid qualifies: an ordinary projected CRS, a bound CRS whose
    source is projected, a compound CRS whose horizontal part is (or is bound
    to) a projected CRS. Geographic (also bound or compound), geocentric,
    engineering and unknown CRSs do not. ``reason`` explains a refusal ("" when
    supported).
    """
    if crs is None or not crs.isValid():
        return False, "is not known"
    horizontal = effective_horizontal_crs(crs)
    if not horizontal.isValid():
        if is_angular(crs):  # e.g. a geographic CRS bound to WGS 84, which PROJ keeps bound
            return False, _UNSUPPORTED_REASONS[Qgis.CrsType.Geographic2d]
        return False, "has no horizontal CRS that can be identified as a projected map grid"
    kind = horizontal.type()
    if kind in GRID_CRS_TYPES:
        return True, ""
    return False, _UNSUPPORTED_REASONS.get(kind, f"is not a projected map grid ({kind.name})")


def grid_unit(crs):
    """Name of the map grid's length unit (e.g. "meters"), or "" if it is not a known length."""
    if not direction_support(crs)[0]:
        return ""
    unit = effective_horizontal_crs(crs).mapUnits()
    return QgsUnitTypes.toString(unit) if QgsUnitTypes.unitType(unit) == Qgis.DistanceUnitType.Standard else ""


FLOW_METHOD = (
    "Central finite differences of the interpolated head raster "
    "(flow = -grad h, direction of steepest head decrease)"
)


def _sampler(surface_layer):
    provider = surface_layer.dataProvider()

    def sample(x, y):
        value, ok = provider.sample(QgsPointXY(x, y), 1)
        if not ok or value is None or not math.isfinite(value):
            return None
        return value

    return sample


def build_flow_arrows(surface_layer, support, crs, cell_size, target_count, scaling, arrow_length, name):
    """Create the arrow layer. Returns ``(layer, info)``.

    ``support`` is a polygon QgsGeometry in the surface CRS; ``arrow_length``
    0 means automatic (60 % of the arrow spacing).
    """
    area = support.area()
    spacing = gw.arrow_spacing(area, max(1, target_count))
    base_length = arrow_length if arrow_length > 0 else 0.6 * spacing
    step = max(2.0 * cell_size, 0.15 * spacing)
    sample = _sampler(surface_layer)
    box = support.boundingBox()

    arrows = []
    for x, y in gw.arrow_seeds(box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum(), spacing):
        if not support.contains(QgsGeometry.fromPointXY(QgsPointXY(x, y))):
            continue
        gradient = gw.central_gradient(sample, x, y, step)
        if gradient is None:
            continue
        azimuth, magnitude = gw.flow_vector(*gradient)
        if magnitude <= 1e-12:
            continue  # flat surface: no defined direction
        arrows.append((x, y, azimuth, magnitude, sample(x, y)))

    lengths = gw.arrow_lengths([a[3] for a in arrows], base_length, scaling)
    layer = QgsVectorLayer(
        "LineString?field=azimuth:double&field=gradient:double&field=head:double&index=yes", name, "memory"
    )
    layer.setCrs(crs)
    planar, crs_reason = direction_support(crs)  # grid north is defined
    unit = grid_unit(crs)
    metric = bool(unit)
    features, kept = [], []
    for (x, y, azimuth, magnitude, head), length in zip(arrows, lengths):
        (x0, y0), (x1, y1) = gw.arrow_segment(x, y, azimuth, length)
        line = QgsGeometry.fromPolylineXY([QgsPointXY(x0, y0), QgsPointXY(x1, y1)])
        if not support.contains(line):
            continue  # keep whole arrows inside the supported area
        feature = QgsFeature(layer.fields())
        feature.setGeometry(line)
        feature.setAttributes([round(azimuth, 1) if planar else None, magnitude if metric else None, head])
        features.append(feature)
        kept.append((azimuth, magnitude))
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    info = {
        "count": len(kept),
        "spacing": spacing,
        "step": step,
        "length": base_length,
        "planar": planar,
        "crs_reason": crs_reason,
        "unit": unit,
        "direction": gw.generalized_direction([a for a, _m in kept]) if planar else None,
        "gradient": gw.gradient_summary([m for _a, m in kept]) if metric else None,  # head units per map unit
    }
    return layer, info
