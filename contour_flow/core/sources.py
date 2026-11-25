# SPDX-License-Identifier: GPL-2.0-or-later
"""Derived "source values" layer: the point values that drive the contours.

The values are shown as bracketed labels such as ``[124.24]`` on a separate
point layer, so the user's own layer (its labels, style and attributes) is
never touched. The layer holds exactly the points handed to the
interpolation: skipped and unselected points are not in it, and where
duplicates were merged it holds the merged value.

The points themselves are drawn without a marker (null renderer). It is an
ordinary QGIS layer: style it, save it or remove it like any other.
"""

from qgis.core import (
    Qgis,
    QgsFeature,
    QgsGeometry,
    QgsNullSymbolRenderer,
    QgsPalLayerSettings,
    QgsPointXY,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtGui import QColor

from .options import halo_color, source_label_expression

VALUE_FIELD = "value"
ID_FIELD = "source_id"

#: Marks layers made by this plugin, so the dialog does not offer them as input.
DERIVED_PROPERTY = "contour_flow/derived"
DERIVED_SOURCE_VALUES = "source_values"


def build_source_values_layer(points, identifiers, crs, name):
    """Memory point layer with ``source_id`` and ``value`` for every used point."""
    layer = QgsVectorLayer(f"Point?field={ID_FIELD}:string&field={VALUE_FIELD}:double&index=yes", name, "memory")
    layer.setCrs(crs)
    features = []
    for x, y, value in points:
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
        feature.setAttributes([identifiers.get((x, y), ""), value])
        features.append(feature)
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    mark_derived(layer)
    return layer


def mark_derived(layer):
    layer.setCustomProperty(DERIVED_PROPERTY, DERIVED_SOURCE_VALUES)


def is_derived(layer):
    return bool(layer.customProperty(DERIVED_PROPERTY))


def apply_source_label_style(layer, color, decimals, size=8.0):
    """Bracketed value labels only; no point marker."""
    settings = QgsPalLayerSettings()
    settings.isExpression = True
    settings.fieldName = source_label_expression(decimals, VALUE_FIELD)
    settings.placement = Qgis.LabelPlacement.OrderedPositionsAroundPoint
    settings.dist = 1.6
    settings.distUnits = Qgis.RenderUnit.Millimeters
    # Every used value should be visible: overlaps are allowed when there is no free position.
    placement = settings.placementSettings()
    placement.setOverlapHandling(Qgis.LabelOverlapHandling.AllowOverlapIfRequired)
    settings.setPlacementSettings(placement)

    text_format = QgsTextFormat()
    text_format.setColor(QColor(color))
    text_format.setSize(size)
    halo = QgsTextBufferSettings()
    halo.setEnabled(True)
    halo.setColor(QColor(halo_color(color)))
    halo.setSize(0.7)
    text_format.setBuffer(halo)
    settings.setFormat(text_format)

    layer.setRenderer(QgsNullSymbolRenderer())
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)
    layer.triggerRepaint()
