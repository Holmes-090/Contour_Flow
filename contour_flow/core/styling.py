# SPDX-License-Identifier: GPL-2.0-or-later
"""Default symbology and labels for output contour layers.

Everything here is ordinary QGIS styling: a categorized renderer on
``is_major`` (thin minor / thick major lines) and native labeling on
``value``. Users can change all of it in Layer Properties. Nothing is baked
into the geometry or attributes.
"""

from qgis.core import (
    QgsCategorizedSymbolRenderer,
    QgsLineSymbol,
    QgsPalLayerSettings,
    QgsRendererCategory,
    QgsRuleBasedLabeling,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayerSimpleLabeling,
    Qgis,
)
from qgis.PyQt.QtGui import QColor

from .contouring import CONTOUR_FIELD, MAJOR_FIELD
from .options import LABELS_ALL, LABELS_MAJOR, LABELS_NONE, halo_color


def _line_symbol(color, width_mm, line_style="solid"):
    return QgsLineSymbol.createSimple({
        "line_color": color, "line_width": str(width_mm), "line_width_unit": "MM",
        "line_style": line_style, "capstyle": "round" if line_style == "solid" else "flat", "joinstyle": "round",
    })


def _category(value, symbol, label, visible, labelled):
    """Renderer category for one class.

    A hidden class is an unticked category, so the user can tick it again in
    the layer tree. QGIS does not label features that the renderer skips, so
    when a hidden class must still be labelled its symbol is made transparent
    instead. Ticking such a class in the layer tree does not bring the lines
    back (the symbol stays transparent); the legend says so. Features are
    never removed either way.
    """
    if visible:
        return QgsRendererCategory(value, symbol, label)
    if labelled:
        symbol.setOpacity(0.0)
        return QgsRendererCategory(value, symbol, f"{label}: lines transparent so labels show (raise opacity to show)")
    return QgsRendererCategory(value, symbol, label, False)


def _label_settings(style, decimals):
    settings = QgsPalLayerSettings()
    settings.fieldName = CONTOUR_FIELD
    settings.isExpression = False
    settings.formatNumbers = True
    settings.decimals = decimals
    settings.plusSign = False
    settings.placement = Qgis.LabelPlacement.Curved
    try:
        line_settings = settings.lineSettings()
        line_settings.setPlacementFlags(Qgis.LabelLinePlacementFlag.OnLine)
        settings.setLineSettings(line_settings)
    except (AttributeError, TypeError):  # older flag API: keep QGIS's default line placement
        pass

    text_format = QgsTextFormat()
    text_format.setColor(QColor(style.label_color))
    text_format.setSize(style.label_size)
    if style.label_halo:
        buffer = QgsTextBufferSettings()
        buffer.setEnabled(True)
        buffer.setColor(QColor(halo_color(style.label_color)))
        buffer.setSize(0.8)
        text_format.setBuffer(buffer)
    settings.setFormat(text_format)
    return settings


def apply_arrow_style(layer, color="#1f5fbf"):
    """Blue straight arrows using QGIS's own Arrow symbol layer (editable in Layer Properties)."""
    from qgis.core import QgsArrowSymbolLayer, QgsSingleSymbolRenderer

    arrow = QgsArrowSymbolLayer.create({
        "arrow_width": "0.5", "arrow_width_unit": "MM",
        "arrow_start_width": "0.5", "arrow_start_width_unit": "MM",
        "head_length": "2.2", "head_length_unit": "MM",
        "head_thickness": "1.5", "head_thickness_unit": "MM",
        "arrow_type": "0", "head_type": "0", "is_curved": "0", "is_repeated": "0",
    })
    arrow.subSymbol().setColor(QColor(color))
    symbol = QgsLineSymbol()
    symbol.changeSymbolLayer(0, arrow)
    layer.setRenderer(QgsSingleSymbolRenderer(symbol))
    layer.triggerRepaint()


def apply_style(layer, style, label_mode, decimals):
    """Apply a ``ContourStyle`` and optional labels to a contour ``layer``."""
    minor = _line_symbol(style.minor_color, style.minor_width, style.minor_line)
    major = _line_symbol(style.major_color, style.major_width, style.major_line)
    layer.setRenderer(QgsCategorizedSymbolRenderer(MAJOR_FIELD, [
        _category(0, minor, "Minor contour", style.show_minor, label_mode == LABELS_ALL),
        _category(1, major, "Major contour", style.show_major, label_mode != LABELS_NONE),
    ]))

    if label_mode == LABELS_ALL:
        layer.setLabeling(QgsVectorLayerSimpleLabeling(_label_settings(style, decimals)))
        layer.setLabelsEnabled(True)
    elif label_mode == LABELS_MAJOR:
        root = QgsRuleBasedLabeling.Rule(None)
        rule = QgsRuleBasedLabeling.Rule(_label_settings(style, decimals))
        rule.setFilterExpression(f'"{MAJOR_FIELD}" = 1')
        rule.setDescription("Major contours")
        root.appendChild(rule)
        layer.setLabeling(QgsRuleBasedLabeling(root))
        layer.setLabelsEnabled(True)
    else:
        layer.setLabelsEnabled(False)
    layer.triggerRepaint()
