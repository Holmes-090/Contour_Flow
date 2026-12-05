# SPDX-License-Identifier: GPL-2.0-or-later
"""Main Contour Flow dialog.

The layout lives in ``contour_dialog.ui`` and is loaded at runtime with
``qgis.PyQt.uic.loadUiType``, so no generated ``ui_*.py`` file is committed.
This module holds the dialog's behaviour only:

* configuring the QGIS widgets (layer filters, file pickers, colors);
* one workflow for points and rasters; groundwater calculation, QA, flow
  arrows and source-point labels are options of it. Only the controls that
  apply are shown or enabled; technical ones are in **Advanced settings**;
* plain-language live validation that enables "Generate Contours";
* a concise summary computed with ``core.workflow.plan_contours``, which is
  the same planning step the run uses;
* running ``core.workflow.run_contour_workflow`` with a progress dialog and
  Cancel, then adding the returned layers to the project.

Message colors follow ``core.messages``: red = blocking error, amber =
warning, neutral = information.

No GIS processing happens here; that belongs in ``contour_flow.core``.
Layers are never cached by ID; every check reads the widgets' *current*
layers. The only external objects this dialog connects to are the current
point and boundary layers and the project's ``layersAdded`` signal;
``cleanup()`` releases those connections.
"""

import html
import os
import re
import traceback

from qgis.core import Qgis, QgsProcessingFeedback, QgsProject
from qgis.gui import QgsFileWidget
from qgis.PyQt import uic
from qgis.PyQt.QtCore import QCoreApplication, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QCursor, QPalette
from qgis.PyQt.QtWidgets import QApplication, QComboBox, QDialog, QProgressDialog

from ..core import ContourCancelled, ContourError
from ..core import groundwater as gw
from ..core import messages as msg
from ..core import options as opt
from ..core.input_validation import (
    DUPLICATE_LABELS,
    DUPLICATES_KEEP_FIRST,
    DUPLICATES_MEAN,
    DUPLICATES_STOP,
    FEATURES_ALL,
    FEATURES_SELECTED,
    TEXT_FIELD_NOTE,
    point_input_problem,
    raster_input_problem,
    value_field_choices,
)
from ..core.intervals import INTERVAL_AUTO, INTERVAL_FIXED
from ..core.sources import is_derived
from ..core.workflow import (
    SOURCE_POINTS,
    SOURCE_RASTER,
    ContourRequest,
    plan_contours,
    run_contour_workflow,
)
from ..utils.qgis_helpers import PLUGIN_NAME, log_message, plugin_version

#: Shown in the dialog's diagnostics row.
BUILD_STATUS = "experimental release"

#: Layer signals that trigger re-validation (point and boundary layers). Edits
#: refresh the (debounced) summary too, so its counts and errors stay current.
WATCHED_LAYER_SIGNALS = ("selectionChanged", "featureAdded", "featuresDeleted", "attributeValueChanged",
                         "geometryChanged")

#: The summary is refreshed automatically only below these sizes.
SUMMARY_AUTO_MAX_FEATURES = 100_000
SUMMARY_AUTO_MAX_CELLS = 50_000_000
SUMMARY_DELAY_MS = 600

#: First-run and common-problem messages (plain language).
MSG_NO_LAYERS = "Add a point layer with a numeric elevation field, or add an elevation raster."
MSG_NO_POINT_LAYERS = "The project has no point layers. Add one, or switch Source to Raster."
MSG_NO_RASTER_LAYERS = "The project has no raster layers. Add an elevation raster, or switch Source to Point layer."
MSG_NO_NUMERIC_FIELDS = "The selected point layer has no numeric or text fields to contour."

#: Text colors per severity on light and on dark window backgrounds.
SEVERITY_COLORS = {
    msg.ERROR: ("#b00020", "#ff8a80"),
    msg.WARNING: ("#8a5a00", "#ffc663"),
    msg.INFO: ("#5f6368", "#b8bdc4"),
}
MESSAGE_LEVELS = {
    msg.ERROR: Qgis.MessageLevel.Critical,
    msg.WARNING: Qgis.MessageLevel.Warning,
    msg.INFO: Qgis.MessageLevel.Info,
}

#: Name patterns used to preselect fields, tried in order (only when nothing is chosen yet).
FIELD_HINTS = {
    "value": (r"gw.?elev|head|water.?(level|elev)|^wl|wte|piezo|swl", r"elev|value|^z$|height|level"),
    "mp": (r"^mp|toc|casing|meas.*point|ref.?elev",),
    "dtw": (r"dtw|depth.?to.?water|^dtgw|^depth|^wl.?depth",),
    "ground": (r"ground|grade|surface|^gs|^dem|land",),
}

CUSTOM_COLOR = "custom"

#: Applied once when the first groundwater option is ticked, only to settings
#: the user has not changed; undone when the last one is unticked.
GROUNDWATER_DEFAULTS = {
    "style_combo": (opt.STYLE_NEUTRAL, opt.STYLE_GROUNDWATER),
    "smoothing_combo": (opt.SMOOTH_NONE, opt.SMOOTH_LIGHT),
}

FORM_CLASS, _ = uic.loadUiType(
    os.path.join(os.path.dirname(__file__), "contour_dialog.ui")
)


def _fill(combo, items, tooltips=None):
    for data, text in items:
        combo.addItem(text, data)
        if tooltips and data in tooltips:
            combo.setItemData(combo.count() - 1, tooltips[data], Qt.ItemDataRole.ToolTipRole)


def _select(combo, data):
    """Select the item holding ``data`` (no change if there is none)."""
    index = combo.findData(data)
    if index >= 0:
        combo.setCurrentIndex(index)


def _show(visible, *widgets):
    for widget in widgets:
        widget.setVisible(visible)


def _enable(enabled, *widgets):
    for widget in widgets:
        widget.setEnabled(enabled)


class ContourDialog(QDialog, FORM_CLASS):
    """Modeless main dialog. One instance is kept by the plugin and reused."""

    def __init__(self, parent=None, map_canvas=None, iface=None):
        super().__init__(parent)
        self.setupUi(self)
        self.iface = iface

        # Layers whose signals are connected: {"point": layer, "boundary": layer}.
        self._watched = {}
        self._running = False
        self._last_auto_cell_size = None
        self._selecting = False  # the user started QGIS's select tool from here
        self._touched = set()  # combos the user changed by hand
        self._applied_defaults = {}  # groundwater defaults in effect: combo name -> previous value

        self._summary_timer = QTimer(self)
        self._summary_timer.setSingleShot(True)
        self._summary_timer.setInterval(SUMMARY_DELAY_MS)
        self._summary_timer.timeout.connect(self._refresh_summary_if_cheap)

        self._configure_widgets(map_canvas)
        self._connect_signals()
        self._fill_diagnostics()

        # First run: if there are rasters but no point layers, start in Raster mode.
        if self.point_layer_combo.count() == 0 and self.raster_layer_combo.count() > 0:
            self.raster_mode_radio.setChecked(True)

        self._watch("point", self.point_layer_combo.currentLayer())
        self._watch("boundary", self.boundary_layer_combo.currentLayer())
        self._update_custom_extent_crs()
        self._on_inputs_changed()

    # ------------------------------------------------------------------ setup

    def _configure_widgets(self, map_canvas):
        self.point_layer_combo.setFilters(Qgis.LayerFilter.PointLayer)
        self.raster_layer_combo.setFilters(Qgis.LayerFilter.RasterLayer)
        self.boundary_layer_combo.setFilters(Qgis.LayerFilter.PolygonLayer)
        self.boundary_layer_combo.setAllowEmptyLayer(True, "None")
        self.boundary_layer_combo.setLayer(None)
        self._exclude_derived_layers()
        self.raster_band_combo.setLayer(self.raster_layer_combo.currentLayer())

        _fill(self.feature_mode_combo, [(FEATURES_ALL, "All features"), (FEATURES_SELECTED, "Selected features only")])
        for combo in (self.value_field_combo, self.mp_combo, self.dtw_combo):
            combo.setPlaceholderText("Choose a field")
        _fill(
            self.method_combo,
            [(m, opt.METHOD_LABELS[m]) for m in (opt.METHOD_TIN_LINEAR, opt.METHOD_TIN_CLOUGH_TOCHER, opt.METHOD_IDW)],
            opt.METHOD_TOOLTIPS,
        )
        _fill(self.extent_mode_combo, list(opt.EXTENT_LABELS.items()), opt.EXTENT_TOOLTIPS)
        _fill(self.interval_mode_combo, [(INTERVAL_AUTO, "Automatic"), (INTERVAL_FIXED, "Fixed")])
        self.major_every_spin.setValue(opt.MAJOR_EVERY_DEFAULT)
        _fill(self.smoothing_combo, list(opt.SMOOTH_LABELS.items()))
        self.smooth_iterations_spin.setMaximum(opt.SMOOTH_MAX_ITERATIONS)

        # Styling: the preset fills the controls.
        _fill(self.style_combo, list(opt.STYLE_LABELS.items()))
        for combo in (self.major_line_combo, self.minor_line_combo):
            _fill(combo, list(opt.LINE_STYLE_LABELS.items()))
        for spin in (self.major_width_spin, self.minor_width_spin):
            spin.setRange(opt.LINE_WIDTH_MIN_MM, opt.LINE_WIDTH_MAX_MM)
            spin.setSingleStep(0.05)
        self.label_size_spin.setRange(opt.LABEL_SIZE_MIN, opt.LABEL_SIZE_MAX)
        for button, title in (
            (self.major_color_button, "Major contour color"),
            (self.minor_color_button, "Minor contour color"),
            (self.label_color_button, "Label color"),
            (self.source_color_button, "Source-point label color"),
        ):
            button.setColorDialogTitle(title)
            button.setAllowOpacity(False)
        _fill(self.label_mode_combo, list(opt.LABEL_LABELS.items()))
        _select(self.label_mode_combo, opt.LABELS_MAJOR)
        self.label_decimals_spin.setMaximum(opt.LABEL_PRECISION_MAX)
        self._load_style(opt.preset_style(opt.STYLE_NEUTRAL))

        # Source-point labels
        _fill(self.source_color_combo, [*opt.SOURCE_LABEL_COLORS.items(), (CUSTOM_COLOR, "Custom...")])
        _select(self.source_color_combo, opt.SOURCE_LABEL_DEFAULTS[opt.STYLE_NEUTRAL])
        self.source_color_button.setColor(QColor(opt.SOURCE_LABEL_BLUE))
        self.source_decimals_spin.setRange(opt.SOURCE_DECIMALS_SAME, opt.LABEL_PRECISION_MAX)
        self.source_decimals_spin.setSpecialValueText("Same as contour labels")
        self.source_decimals_spin.setSuffix(" decimals")
        self.source_decimals_spin.setValue(opt.SOURCE_DECIMALS_SAME)

        # Output
        _fill(self.output_mode_combo, [
            (opt.OUTPUT_TEMPORARY, "Temporary layer"), (opt.OUTPUT_GEOPACKAGE, "GeoPackage"),
        ])
        _fill(self.surface_mode_combo, [
            (opt.SURFACE_NONE, "Do not add"),
            (opt.SURFACE_TEMPORARY, "Add as temporary raster"),
            (opt.SURFACE_GEOTIFF, "Save as GeoTIFF"),
        ])

        # Advanced settings: collapsed by default, every time the dialog is created.
        self.advanced_group.setSaveCollapsedState(False)
        self.advanced_group.setCollapsed(True)
        self.idw_power_spin.setValue(opt.IDW_POWER_DEFAULT)
        _fill(self.duplicate_mode_combo, [
            (mode, DUPLICATE_LABELS[mode]) for mode in (DUPLICATES_KEEP_FIRST, DUPLICATES_MEAN, DUPLICATES_STOP)
        ])
        _fill(self.boundary_mode_combo, [(opt.BOUNDARY_ALL, "All"), (opt.BOUNDARY_SELECTED, "Selected only")])
        _fill(self.arrow_scaling_combo, [(gw.ARROWS_UNIFORM, "Uniform"), (gw.ARROWS_SCALED, "Scaled by head slope")])
        _fill(self.arrow_support_combo, list(gw.ARROW_SUPPORT_LABELS.items()))
        self.arrow_count_spin.setValue(gw.ARROW_COUNT_DEFAULT)

        # Long item texts (e.g. "WL - text field, numeric values detected") must not widen the dialog.
        for combo in (
            self.value_field_combo, self.mp_combo, self.dtw_combo, self.gw_ground_combo, self.extent_mode_combo,
            self.arrow_scaling_combo, self.arrow_support_combo, self.duplicate_mode_combo, self.surface_mode_combo,
            self.major_line_combo, self.minor_line_combo,
        ):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)

        for widget, file_filter, title in (
            (self.geopackage_file_widget, "GeoPackage (*.gpkg)", "GeoPackage for contours"),
            (self.surface_file_widget, "GeoTIFF (*.tif)", "GeoTIFF for the interpolated surface"),
        ):
            widget.setStorageMode(QgsFileWidget.StorageMode.SaveFile)
            widget.setFilter(file_filter)
            widget.setDialogTitle(title)
            # Never replace files: GeoPackages get a new layer, GeoTIFFs a new name.
            widget.setConfirmOverwrite(False)

        if map_canvas is not None:
            self.custom_extent_widget.setMapCanvas(map_canvas)
        self._fill_fields(self.point_layer_combo.currentLayer())

    def _connect_signals(self):
        """Connect signals of widgets owned by this dialog (they die with it)."""
        changed = self._on_inputs_changed
        self.point_mode_radio.toggled.connect(changed)
        # Order matters: update the dependent widget first, then validate.
        self.point_layer_combo.layerChanged.connect(self._on_point_layer_changed)
        self.raster_layer_combo.layerChanged.connect(self.raster_band_combo.setLayer)
        self.raster_layer_combo.layerChanged.connect(changed)
        self.boundary_layer_combo.layerChanged.connect(self._on_boundary_layer_changed)
        self.cell_size_auto_check.toggled.connect(self._on_cell_size_auto_toggled)
        self.select_on_map_button.clicked.connect(self._on_select_on_map)
        self.clear_selection_button.clicked.connect(self._on_clear_selection)
        self.calculate_head_check.toggled.connect(self._on_calculate_toggled)
        self.gw_qa_check.toggled.connect(self._on_groundwater_toggled)
        self.flow_arrows_check.toggled.connect(self._on_groundwater_toggled)
        self.style_combo.currentIndexChanged.connect(self._on_preset_changed)
        for name in GROUNDWATER_DEFAULTS:  # "activated" is emitted for user choices only
            getattr(self, name).activated.connect(lambda _index, name=name: self._touched.add(name))
        self.source_color_combo.activated.connect(lambda _index: self._touched.add("source_color_combo"))

        for signal in (
            self.major_color_button.colorChanged, self.major_width_spin.valueChanged,
            self.major_line_combo.currentIndexChanged,
            self.minor_color_button.colorChanged, self.minor_width_spin.valueChanged,
            self.minor_line_combo.currentIndexChanged,
            self.label_color_button.colorChanged, self.label_size_spin.valueChanged, self.label_halo_check.toggled,
        ):
            signal.connect(self._on_style_edited)

        for signal in (
            self.value_field_combo.currentIndexChanged,
            self.mp_combo.currentIndexChanged,
            self.dtw_combo.currentIndexChanged,
            self.gw_ground_combo.currentIndexChanged,
            self.raster_band_combo.bandChanged,
            self.feature_mode_combo.currentIndexChanged,
            self.duplicate_mode_combo.currentIndexChanged,
            self.method_combo.currentIndexChanged,
            self.idw_power_spin.valueChanged,
            self.cell_size_spin.valueChanged,
            self.extent_mode_combo.currentIndexChanged,
            self.buffer_spin.valueChanged,
            self.custom_extent_widget.extentChanged,
            self.boundary_mode_combo.currentIndexChanged,
            self.interval_mode_combo.currentIndexChanged,
            self.target_count_spin.valueChanged,
            self.fixed_interval_spin.valueChanged,
            self.major_auto_check.toggled,
            self.major_every_spin.valueChanged,
            self.show_major_check.toggled,
            self.show_minor_check.toggled,
            self.smoothing_combo.currentIndexChanged,
            self.smooth_iterations_spin.valueChanged,
            self.smooth_offset_spin.valueChanged,
            self.label_mode_combo.currentIndexChanged,
            self.label_decimals_spin.valueChanged,
            self.source_labels_check.toggled,
            self.source_color_combo.currentIndexChanged,
            self.source_decimals_spin.valueChanged,
            self.output_mode_combo.currentIndexChanged,
            self.surface_mode_combo.currentIndexChanged,
            self.geopackage_file_widget.fileChanged,
            self.surface_file_widget.fileChanged,
            self.arrow_count_spin.valueChanged,
            self.arrow_scaling_combo.currentIndexChanged,
            self.arrow_length_spin.valueChanged,
            self.arrow_support_combo.currentIndexChanged,
            self.arrow_buffer_spin.valueChanged,
        ):
            signal.connect(changed)

        self.refresh_summary_button.clicked.connect(self._refresh_summary)
        self.generate_button.clicked.connect(self._on_generate_clicked)
        self.button_box.rejected.connect(self.reject)
        QgsProject.instance().layersAdded.connect(self._exclude_derived_layers)  # released in cleanup()

    def _fill_diagnostics(self):
        self.qgis_version_value.setText(Qgis.version().split("-")[0])
        self.plugin_version_value.setText(plugin_version())
        self.status_value.setText(BUILD_STATUS)

    # -------------------------------------------------- external layer tracking

    def _exclude_derived_layers(self, *_args):
        """Do not offer this plugin's source-value label layers as input."""
        derived = [layer for layer in QgsProject.instance().mapLayers().values() if is_derived(layer)]
        self.point_layer_combo.setExceptedLayerList(derived)

    def _on_point_layer_changed(self, layer):
        self._fill_fields(layer)
        if self._selecting and layer is not None and self.iface is not None:
            # The select tool works on the active layer: follow the new input layer.
            if self.iface.activeLayer() is self._watched.get("point"):
                self.iface.setActiveLayer(layer)
        self._watch("point", layer)
        self._update_custom_extent_crs()
        self._on_inputs_changed()

    def _on_boundary_layer_changed(self, layer):
        self._watch("boundary", layer)
        self._on_inputs_changed()

    def _on_fields_changed(self):
        self._fill_fields(self.point_layer_combo.currentLayer())
        self._on_inputs_changed()

    def _connections(self, role, layer):
        pairs = [(getattr(layer, name), self._on_inputs_changed) for name in WATCHED_LAYER_SIGNALS]
        if role == "point":
            pairs.append((layer.updatedFields, self._on_fields_changed))
        return pairs

    def _watch(self, role, layer):
        """Follow selection, feature and field changes of ``layer`` (one per role)."""
        self._unwatch(role)
        if layer is None:
            return
        for signal, slot in self._connections(role, layer):
            signal.connect(slot)
        self._watched[role] = layer

    def _unwatch(self, role):
        layer = self._watched.pop(role, None)
        if layer is None:
            return
        try:
            connections = self._connections(role, layer)
        except RuntimeError:  # the layer was already deleted, which also removed its connections
            return
        for signal, slot in connections:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):  # TypeError: already disconnected
                pass

    def cleanup(self):
        """Release connections to objects outside this dialog (unload/reload)."""
        self._summary_timer.stop()
        for role in list(self._watched):
            self._unwatch(role)
        try:
            QgsProject.instance().layersAdded.disconnect(self._exclude_derived_layers)
        except (RuntimeError, TypeError):
            pass

    def _fill_fields(self, layer):
        """Offer numeric and numeric-text fields; keep choices by name where possible."""
        valid = layer if layer is not None and layer.isValid() else None
        choices = value_field_choices(valid)
        # Preselect only numbers or text that looks numeric; plain text (IDs, names) must be chosen by hand.
        usable = [name for name, text, is_text in choices
                  if name.lower() not in ("fid", "ogc_fid", "objectid") and (not is_text or TEXT_FIELD_NOTE in text)]
        combos = (
            ("value", self.value_field_combo, False),
            ("mp", self.mp_combo, False),
            ("dtw", self.dtw_combo, False),
            ("ground", self.gw_ground_combo, True),
        )
        for key, combo, optional in combos:
            previous = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            if optional:
                combo.addItem("None", "")
            for name, text, _is_text in choices:
                combo.addItem(valid.fields().iconForField(valid.fields().lookupField(name)), text, name)
            choice = previous if previous and combo.findData(previous) >= 0 else None
            for pattern in FIELD_HINTS[key] if choice is None else ():
                choice = next((name for name in usable if re.search(pattern, name, re.IGNORECASE)), None)
                if choice is not None:
                    break
            if choice is None and not optional and usable:
                choice = usable[min(1, len(usable) - 1)] if key == "dtw" else usable[0]
            # No sensible field: leave the choice empty rather than picking plain text (IDs, names).
            combo.setCurrentIndex(combo.findData(choice) if choice is not None else (0 if optional else -1))
            combo.blockSignals(False)

    def _update_custom_extent_crs(self):
        layer = self._current_point_layer()
        if layer is None:
            return
        self.custom_extent_widget.setOutputCrs(layer.crs())
        self.custom_extent_widget.setOriginalExtent(layer.extent(), layer.crs())
        if not self.custom_extent_widget.isValid():
            self.custom_extent_widget.setCurrentExtent(layer.extent(), layer.crs())

    def _on_cell_size_auto_toggled(self, automatic):
        # Switching to manual starts from the automatic value, if one is known.
        if not automatic and self._last_auto_cell_size:
            self.cell_size_spin.setValue(self._last_auto_cell_size)
        self._on_inputs_changed()

    # -------------------------------------------------------------- selection

    def _on_select_on_map(self):
        """Hand over to QGIS's own Select Features tool for the current point layer."""
        layer = self._current_point_layer()
        if layer is None or self.iface is None:
            return
        self.iface.setActiveLayer(layer)
        self.iface.actionSelect().trigger()
        self._selecting = True
        text = f"Click or drag on the map to select points of '{layer.name()}' (Shift adds to the selection)."
        node = QgsProject.instance().layerTreeRoot().findLayer(layer.id())
        if node is not None and not node.isVisible():
            text += " The layer is switched off in the Layers panel; turn it on to see the points."
        self.message_bar.pushMessage(PLUGIN_NAME, text, level=Qgis.MessageLevel.Info, duration=8)

    def _on_clear_selection(self):
        layer = self._current_point_layer()
        if layer is not None:
            layer.removeSelection()

    # ------------------------------------------------------ groundwater options

    def _on_calculate_toggled(self, checked):
        # Calculated heads are worth checking; the user can untick QA again.
        if checked and not self.gw_qa_check.isChecked():
            self.gw_qa_check.setChecked(True)  # also calls _on_groundwater_toggled
        else:
            self._on_groundwater_toggled()

    def _on_groundwater_toggled(self, *_args):
        active = self.calculate_head_check.isChecked() or self.gw_qa_check.isChecked() \
            or self.flow_arrows_check.isChecked()
        for name, (untouched, default) in GROUNDWATER_DEFAULTS.items():
            combo = getattr(self, name)
            if active and name not in self._touched and name not in self._applied_defaults:
                if combo.currentData() == untouched:
                    self._applied_defaults[name] = untouched
                    _select(combo, default)
            elif not active and name in self._applied_defaults:
                previous = self._applied_defaults.pop(name)
                if name not in self._touched and combo.currentData() == default:
                    _select(combo, previous)
        self._on_inputs_changed()

    # ---------------------------------------------------------------- styling

    def _load_style(self, style):
        """Show ``style`` in the controls."""
        pairs = (
            (self.major_color_button, lambda: self.major_color_button.setColor(QColor(style.major_color))),
            (self.major_width_spin, lambda: self.major_width_spin.setValue(style.major_width)),
            (self.major_line_combo, lambda: _select(self.major_line_combo, style.major_line)),
            (self.minor_color_button, lambda: self.minor_color_button.setColor(QColor(style.minor_color))),
            (self.minor_width_spin, lambda: self.minor_width_spin.setValue(style.minor_width)),
            (self.minor_line_combo, lambda: _select(self.minor_line_combo, style.minor_line)),
            (self.label_color_button, lambda: self.label_color_button.setColor(QColor(style.label_color))),
            (self.label_size_spin, lambda: self.label_size_spin.setValue(style.label_size)),
            (self.label_halo_check, lambda: self.label_halo_check.setChecked(style.label_halo)),
        )
        for widget, apply in pairs:
            blocked = widget.blockSignals(True)
            apply()
            widget.blockSignals(blocked)

    def _current_style(self):
        return opt.ContourStyle(
            major_color=self.major_color_button.color().name(),
            major_width=round(self.major_width_spin.value(), 2),
            major_line=self.major_line_combo.currentData(),
            minor_color=self.minor_color_button.color().name(),
            minor_width=round(self.minor_width_spin.value(), 2),
            minor_line=self.minor_line_combo.currentData(),
            label_color=self.label_color_button.color().name(),
            label_size=round(self.label_size_spin.value(), 1),
            label_halo=self.label_halo_check.isChecked(),
            show_major=self.show_major_check.isChecked(),
            show_minor=self.show_minor_check.isChecked(),
        )

    def _on_preset_changed(self, *_args):
        preset = self.style_combo.currentData()
        if preset in opt.STYLE_PRESETS:
            self._load_style(opt.preset_style(preset))
            if "source_color_combo" not in self._touched:
                _select(self.source_color_combo, opt.SOURCE_LABEL_DEFAULTS[preset])
        self._on_inputs_changed()

    def _on_style_edited(self, *_args):
        """An edited control makes the preset "Custom" (or whichever preset it now equals)."""
        blocked = self.style_combo.blockSignals(True)
        _select(self.style_combo, opt.matching_preset(self._current_style()))
        self.style_combo.blockSignals(blocked)
        self._touched.add("style_combo")
        self._on_inputs_changed()

    def _source_label_color(self):
        choice = self.source_color_combo.currentData()
        return self.source_color_button.color().name() if choice == CUSTOM_COLOR else choice

    # ------------------------------------------------------ current choices

    def _is_point_mode(self):
        return self.point_mode_radio.isChecked()

    def _current_point_layer(self):
        layer = self.point_layer_combo.currentLayer()
        return layer if layer is not None and layer.isValid() else None

    def _current_raster_layer(self):
        layer = self.raster_layer_combo.currentLayer()
        return layer if layer is not None and layer.isValid() else None

    def _current_boundary_layer(self):
        layer = self.boundary_layer_combo.currentLayer()
        return layer if layer is not None and layer.isValid() else None

    def _build_request(self):
        point_mode = self._is_point_mode()
        return ContourRequest(
            source_type=SOURCE_POINTS if point_mode else SOURCE_RASTER,
            point_layer=self._current_point_layer(),
            value_field=self.value_field_combo.currentData() or "",
            selected_only=self.feature_mode_combo.currentData() == FEATURES_SELECTED,
            duplicate_mode=self.duplicate_mode_combo.currentData(),
            method=self.method_combo.currentData(),
            idw_power=self.idw_power_spin.value(),
            cell_size=0.0 if self.cell_size_auto_check.isChecked() else self.cell_size_spin.value(),
            extent_mode=self.extent_mode_combo.currentData(),
            buffer_distance=self.buffer_spin.value(),
            custom_extent=self.custom_extent_widget.outputExtent() if self.custom_extent_widget.isValid() else None,
            custom_extent_crs=self.custom_extent_widget.outputCrs(),
            raster_layer=self._current_raster_layer(),
            raster_band=self.raster_band_combo.currentBand(),
            boundary_layer=self._current_boundary_layer(),
            boundary_selected_only=self.boundary_mode_combo.currentData() == opt.BOUNDARY_SELECTED,
            interval_mode=self.interval_mode_combo.currentData(),
            target_count=self.target_count_spin.value(),
            fixed_interval=self.fixed_interval_spin.value(),
            major_every=opt.MAJOR_EVERY_AUTO if self.major_auto_check.isChecked() else self.major_every_spin.value(),
            smoothing_mode=self.smoothing_combo.currentData(),
            smooth_iterations=self.smooth_iterations_spin.value(),
            smooth_offset=self.smooth_offset_spin.value(),
            keep_unsmoothed=self.keep_unsmoothed_check.isChecked(),
            label_mode=self.label_mode_combo.currentData(),
            label_decimals=self.label_decimals_spin.value(),
            style_preset=self.style_combo.currentData(),
            style=self._current_style(),
            source_labels=point_mode and self.source_labels_check.isChecked(),
            source_label_color=self._source_label_color(),
            source_label_decimals=self.source_decimals_spin.value(),
            output_mode=self.output_mode_combo.currentData(),
            geopackage_path=self.geopackage_file_widget.filePath().strip(),
            output_name=self.output_name_edit.text(),
            surface_mode=self.surface_mode_combo.currentData() if point_mode else opt.SURFACE_NONE,
            surface_path=self.surface_file_widget.filePath().strip(),
            calculate_head=point_mode and self.calculate_head_check.isChecked(),
            mp_field=self.mp_combo.currentData() or "",
            dtw_field=self.dtw_combo.currentData() or "",
            groundwater_qa=point_mode and self.gw_qa_check.isChecked(),
            ground_field=self.gw_ground_combo.currentData() or "",
            flow_arrows=point_mode and self.flow_arrows_check.isChecked(),
            arrow_count=self.arrow_count_spin.value(),
            arrow_scaling=self.arrow_scaling_combo.currentData(),
            arrow_length=self.arrow_length_spin.value(),
            arrow_support=self.arrow_support_combo.currentData(),
            arrow_buffer=self.arrow_buffer_spin.value(),
        )

    # ------------------------------------------------- visibility/validation

    def _on_inputs_changed(self, *_args):
        if self._running:
            return
        self._update_visibility()
        self._validate()
        self._schedule_summary()

    def _update_visibility(self):
        point_mode = self._is_point_mode()
        _show(point_mode, self.point_input_widget, self.gw_values_group, self.interpolation_widget,
              self.source_labels_group, self.gw_interpretation_group, self.advanced_interpolation_group,
              self.surface_mode_caption, self.surface_mode_combo)
        self.raster_input_widget.setVisible(not point_mode)
        self.interpolation_group.setTitle("Interpolation" if point_mode else "Boundary (optional)")
        raster = self._current_raster_layer()
        _show(raster is not None and raster.bandCount() > 1, self.raster_band_caption, self.raster_band_combo)

        self.selection_widget.setVisible(self.feature_mode_combo.currentData() == FEATURES_SELECTED)
        layer = self._current_point_layer()
        self.select_on_map_button.setEnabled(layer is not None and self.iface is not None)
        self.clear_selection_button.setEnabled(layer is not None and layer.selectedFeatureCount() > 0)

        calculated = self.calculate_head_check.isChecked()
        self.gw_fields_widget.setVisible(calculated)
        _enable(not calculated, self.value_field_caption, self.value_field_combo)
        self.gw_ground_widget.setVisible(self.gw_qa_check.isChecked())

        method = self.method_combo.currentData()
        extent_mode = self.extent_mode_combo.currentData()
        self.method_combo.setToolTip(opt.METHOD_TOOLTIPS.get(method, ""))
        self.extent_mode_combo.setToolTip(opt.EXTENT_TOOLTIPS.get(extent_mode, ""))

        automatic = self.interval_mode_combo.currentData() == INTERVAL_AUTO
        _show(automatic, self.target_count_caption, self.target_count_spin)
        _show(not automatic, self.fixed_interval_caption, self.fixed_interval_spin)
        self.major_every_spin.setVisible(not self.major_auto_check.isChecked())

        _enable(self.label_mode_combo.currentData() != opt.LABELS_NONE, self.label_style_caption,
                self.label_color_button, self.label_size_spin, self.label_halo_check)
        self.source_labels_widget.setVisible(self.source_labels_check.isChecked())
        self.source_color_button.setVisible(self.source_color_combo.currentData() == CUSTOM_COLOR)

        geopackage = self.output_mode_combo.currentData() == opt.OUTPUT_GEOPACKAGE
        _show(geopackage, self.geopackage_caption, self.geopackage_file_widget)
        geotiff = point_mode and self.surface_mode_combo.currentData() == opt.SURFACE_GEOTIFF
        _show(geotiff, self.surface_file_caption, self.surface_file_widget)

        # Advanced
        _enable(method == opt.METHOD_IDW, self.idw_power_caption, self.idw_power_spin)
        _enable(not self.cell_size_auto_check.isChecked(), self.cell_size_caption, self.cell_size_spin)
        _enable(extent_mode == opt.EXTENT_BUFFERED_HULL, self.buffer_caption, self.buffer_spin)
        _enable(extent_mode == opt.EXTENT_CUSTOM, self.custom_extent_caption, self.custom_extent_widget)
        has_boundary = self._current_boundary_layer() is not None
        self.advanced_boundary_group.setEnabled(has_boundary)
        self.boundary_count_label.setVisible(
            has_boundary and self.boundary_mode_combo.currentData() == opt.BOUNDARY_SELECTED
        )
        smoothing = self.smoothing_combo.currentData()
        _enable(smoothing == opt.SMOOTH_CUSTOM, self.smooth_iterations_caption, self.smooth_iterations_spin,
                self.smooth_offset_caption, self.smooth_offset_spin)
        self.keep_unsmoothed_check.setEnabled(smoothing != opt.SMOOTH_NONE)
        self.advanced_arrows_group.setVisible(point_mode and self.flow_arrows_check.isChecked())
        _enable(self.arrow_support_combo.currentData() == gw.ARROWS_BUFFERED_HULL,
                self.arrow_buffer_caption, self.arrow_buffer_spin)

    def _update_counts(self):
        layer = self._current_point_layer()
        if layer is not None:
            self.selection_count_label.setText(
                f"{layer.selectedFeatureCount()} of {max(layer.featureCount(), 0)} selected"
            )
        boundary = self._current_boundary_layer()
        if boundary is not None:
            self.boundary_count_label.setText(
                f"{boundary.selectedFeatureCount()} of {boundary.featureCount()} polygons selected"
            )

    def _point_problem(self):
        if self.point_layer_combo.count() == 0:
            return MSG_NO_LAYERS if self.raster_layer_combo.count() == 0 else MSG_NO_POINT_LAYERS
        layer = self._current_point_layer()
        if layer is not None and self.value_field_combo.count() == 0:
            return MSG_NO_NUMERIC_FIELDS
        problem = point_input_problem(
            has_layer=layer is not None,
            field_name=self.value_field_combo.currentData() or "",
            field_is_numeric=True,  # only numeric and numeric-text fields are offered; values are checked later
            feature_mode=self.feature_mode_combo.currentData(),
            total_count=layer.featureCount() if layer is not None else 0,
            selected_count=layer.selectedFeatureCount() if layer is not None else 0,
        )
        if problem:
            return problem
        if self.calculate_head_check.isChecked() and self.mp_combo.currentData() == self.dtw_combo.currentData():
            return "Choose different fields for measuring-point elevation and depth to water."
        if self.method_combo.currentData() == opt.METHOD_IDW:
            problem = opt.idw_power_problem(self.idw_power_spin.value())
            if problem:
                return problem
        has_boundary = self._current_boundary_layer() is not None
        problem = opt.extent_problem(
            self.extent_mode_combo.currentData(),
            has_boundary,
            self.buffer_spin.value(),
            self.custom_extent_widget.isValid(),
        )
        if problem:
            return problem
        if self.flow_arrows_check.isChecked():
            support = self.arrow_support_combo.currentData()
            if support == gw.ARROWS_BOUNDARY and not has_boundary:
                return "Flow arrows 'within the boundary polygon' need a boundary layer (Clip to polygon)."
            if support == gw.ARROWS_BUFFERED_HULL and self.arrow_buffer_spin.value() <= 0:
                return "The arrow hull buffer must be greater than 0."
        if self.surface_mode_combo.currentData() == opt.SURFACE_GEOTIFF:
            return opt.output_path_problem(self.surface_file_widget.filePath().strip(), ".tif", "GeoTIFF")
        return None

    def _raster_problem(self):
        if self.raster_layer_combo.count() == 0:
            return MSG_NO_LAYERS if self.point_layer_combo.count() == 0 else MSG_NO_RASTER_LAYERS
        return raster_input_problem(self._current_raster_layer() is not None, self.raster_band_combo.currentBand())

    def _live_problem(self):
        """Cheap checks only. Data checks run in the summary and the run."""
        problem = self._point_problem() if self._is_point_mode() else self._raster_problem()
        if problem:
            return problem
        boundary = self._current_boundary_layer()
        problem = opt.boundary_problem(
            boundary is not None,
            self.boundary_mode_combo.currentData(),
            boundary.selectedFeatureCount() if boundary is not None else 0,
        )
        if problem:
            return problem
        if self.output_mode_combo.currentData() == opt.OUTPUT_GEOPACKAGE:
            return opt.output_path_problem(self.geopackage_file_widget.filePath().strip(), ".gpkg", "GeoPackage")
        return None

    def _validate(self, *_args):
        """Re-check the current inputs and update the UI. Returns True if valid."""
        self._update_counts()
        problem = self._live_problem()
        self.generate_button.setEnabled(problem is None and not self._running)
        self._set_status(problem or "Ready.", msg.ERROR if problem else None)
        return problem is None

    # --------------------------------------------------------------- severity

    def severity_color(self, severity):
        """Text color for ``severity``, readable on light and dark themes."""
        light, dark = SEVERITY_COLORS[severity]
        return dark if self.palette().color(QPalette.ColorRole.Window).lightness() < 128 else light

    def _colored(self, text, severity, prefix=""):
        body = html.escape(text)
        if prefix:
            body = f"<b>{prefix}</b> {body}"
        return f'<span style="color:{self.severity_color(severity)};">{body}</span>'

    def _set_status(self, text, severity=None):
        self.validation_label.setStyleSheet(f"color: {self.severity_color(severity)};" if severity else "")
        self.validation_label.setText(text)

    # ---------------------------------------------------------------- summary

    def _schedule_summary(self):
        self._summary_timer.start()

    def _summary_is_cheap(self):
        if self._is_point_mode():
            layer = self._current_point_layer()
            return layer is not None and 0 <= layer.featureCount() <= SUMMARY_AUTO_MAX_FEATURES
        layer = self._current_raster_layer()
        return layer is not None and layer.width() * layer.height() <= SUMMARY_AUTO_MAX_CELLS

    def _refresh_summary_if_cheap(self):
        if not self.isVisible():
            return  # refreshed again by showEvent
        if self._live_problem() or self._summary_is_cheap():
            self._refresh_summary()
        else:
            self.summary_label.setText("Large input: click <b>Refresh summary</b> to compute it.")

    def _refresh_summary(self):
        if self._running:
            return
        problem = self._live_problem()
        self.value_count_label.setText("")
        if problem:
            self.summary_label.setText(self._colored(problem, msg.ERROR))
            return
        try:
            plan = plan_contours(self._build_request())
        except Exception:  # noqa: BLE001 - never break the dialog over a preview
            log_message("Summary failed:\n" + traceback.format_exc(), Qgis.MessageLevel.Warning)
            self.summary_label.setText("The summary could not be computed (see the log).")
            return
        if plan.cell_size_auto and plan.cell_size:
            self._last_auto_cell_size = plan.cell_size
        stats = plan.value_stats
        if stats is not None:
            skipped = stats.null + stats.non_numeric + stats.skipped_geometries
            kind = "groundwater elevations" if plan.request.calculate_head else "values"
            self.value_count_label.setText(f"{stats.usable} usable {kind} / {skipped} skipped")
        parts = []
        for line in plan.summary_lines():
            key, _sep, value = line.partition(": ")
            parts.append(f"{html.escape(key)}: <b>{html.escape(value)}</b>" if value else html.escape(line))
        warnings = msg.with_severity(plan.warnings, msg.WARNING)
        parts += [self._colored(text, msg.ERROR, "Error:") for text in plan.errors]
        parts += [self._colored(text, msg.WARNING, "Warning:") for text in warnings]
        parts += [self._colored(text, msg.INFO, "Note:") for text in msg.with_severity(plan.warnings, msg.INFO)]
        self.summary_label.setText("<br>".join(parts) or "-")
        if plan.errors:
            # The run would stop with these errors; any change of input enables Generate again.
            self.generate_button.setEnabled(False)
            self._set_status("Contours cannot be generated yet: see the summary.", msg.ERROR)
        elif warnings:
            self._set_status(f"Ready, with {len(warnings)} warning(s): see the summary.", msg.WARNING)
        else:
            self._set_status("Ready.")

    # ---------------------------------------------------------------- events

    def showEvent(self, event):  # noqa: N802 - Qt override
        """Re-validate whenever the dialog is shown (inputs may have changed)."""
        super().showEvent(event)
        self._exclude_derived_layers()
        self._on_inputs_changed()

    def _set_running(self, running):
        self._running = running
        self.scroll_area.setEnabled(not running)
        self.generate_button.setEnabled(not running)

    def _on_generate_clicked(self):
        # Re-check first: something may have changed without a signal we follow.
        if not self._validate():
            return
        self.message_bar.clearWidgets()  # messages of an earlier run no longer apply
        request = self._build_request()

        feedback = QgsProcessingFeedback()
        progress = QProgressDialog("Starting...", "Cancel", 0, 100, self)
        progress.setWindowTitle(PLUGIN_NAME)
        # Application-modal: QGIS stays responsive enough to repaint and to
        # accept Cancel, but cannot start other work during the run.
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.canceled.connect(feedback.cancel)
        # Overall progress = finished stages + the running algorithm's own progress.
        stage_state = {"index": 0, "count": 1}

        def on_progress(value):
            done = stage_state["index"] * 100 + max(0.0, min(100.0, value))
            progress.setValue(int(done / stage_state["count"]))

        feedback.progressChanged.connect(on_progress)

        def on_stage(text, index, count):
            stage_state.update(index=index, count=count)
            progress.setLabelText(f"{text}... ({index + 1}/{count})")
            progress.setValue(int(index * 100 / count))
            QCoreApplication.processEvents()

        self._set_running(True)
        QApplication.setOverrideCursor(QCursor(Qt.CursorShape.WaitCursor))
        progress.show()
        try:
            result = run_contour_workflow(request, feedback=feedback, on_stage=on_stage)
        except ContourCancelled:
            self.message_bar.pushMessage(
                PLUGIN_NAME, "Cancelled. Nothing was added.", level=Qgis.MessageLevel.Info, duration=6
            )
            return
        except ContourError as exc:
            log_message(f"Contour generation stopped: {exc}", Qgis.MessageLevel.Critical)
            self.message_bar.pushMessage(
                "Cannot generate contours", str(exc), level=Qgis.MessageLevel.Critical, duration=0
            )
            return
        except Exception:  # noqa: BLE001 - unexpected bug: report, don't crash QGIS
            log_message("Unexpected error:\n" + traceback.format_exc(), Qgis.MessageLevel.Critical)
            self.message_bar.pushMessage(
                "Unexpected error",
                f"See the Log Messages panel, '{PLUGIN_NAME}' tab, for details.",
                level=Qgis.MessageLevel.Critical,
                duration=0,
            )
            return
        finally:
            QApplication.restoreOverrideCursor()
            progress.close()
            progress.deleteLater()
            self._set_running(False)
            self._on_inputs_changed()

        if feedback.isCanceled():
            log_message("Cancel came after the outputs were saved; they were kept.", Qgis.MessageLevel.Warning)
        project = QgsProject.instance()
        for layer in ([result.surface_layer] if result.surface_layer is not None else []) + result.extra_layers:
            project.addMapLayer(layer)
        project.addMapLayer(result.contour_layer)
        for layer in (result.arrow_layer, result.source_values_layer):
            if layer is not None:
                project.addMapLayer(layer)

        log_message("\n".join(["Contours generated."] + result.summary + result.warnings))
        self.message_bar.pushMessage(
            PLUGIN_NAME,
            f"Created '{result.contour_layer.name()}' with {result.contour_layer.featureCount()} line(s) "
            f"at interval {result.interval:g}"
            + (f" and '{result.arrow_layer.name()}' with {result.arrow_layer.featureCount()} arrow(s)"
               if result.arrow_layer is not None else "")
            + ". "
            + "".join(f"{line}. " for line in result.summary
                      if line.startswith("General groundwater flow direction"))
            + "Settings are in Layer Properties > Metadata.",
            level=Qgis.MessageLevel.Success,
            duration=10,
        )
        # Amber for warnings, blue for notes; red is kept for failed runs.
        for severity, title in ((msg.INFO, "Note"), (msg.WARNING, "Please check")):
            texts = msg.with_severity(result.warnings, severity)
            if texts:
                self.message_bar.pushMessage(
                    title, " ".join(texts), level=MESSAGE_LEVELS[severity],
                    duration=0 if severity == msg.WARNING else 15,
                )
