# SPDX-License-Identifier: GPL-2.0-or-later
"""Capture README screenshots with real QGIS (no mock-ups).

Run with QGIS's Python, from the repository root::

    scripts\\run_with_qgis.bat scripts\\capture_screenshots.py

Writes to ``docs/images/``:

* ``dialog.png``: the real Contour Flow dialog set up for generic contours;
* ``dialog_groundwater.png``: with groundwater calculation, QA, flow arrows and
  source-point labels on;
* ``dialog_advanced.png``: all sections with Advanced settings open;
* ``groundwater_contours.png``: map of sample groundwater contours;
* ``groundwater_flow.png``: groundwater contours, flow arrows and source values;
* ``custom_style.png``: custom line styles, minor contours hidden;
* ``dem_contours.png``: contours from the sample DEM.

The contours are produced by the plugin's own workflow on ``sample_data/``.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
OUT = os.path.join(REPO, "docs", "images")

from qgis.core import QgsApplication  # noqa: E402


def render_map(layers, extent, path, size=(960, 680)):
    from qgis.core import QgsMapRendererParallelJob, QgsMapSettings
    from qgis.PyQt.QtCore import QSize
    from qgis.PyQt.QtGui import QColor

    settings = QgsMapSettings()
    settings.setLayers(layers)
    settings.setDestinationCrs(layers[0].crs())
    settings.setOutputSize(QSize(*size))
    settings.setBackgroundColor(QColor("white"))
    settings.setOutputDpi(120)
    settings.setExtent(extent)
    job = QgsMapRendererParallelJob(settings)
    job.start()
    job.waitForFinished()
    if not job.renderedImage().save(path):
        raise RuntimeError(f"could not save {path}")
    print(f"  {os.path.relpath(path, REPO)}")


def grab(widget, name):
    path = os.path.join(OUT, name)
    QgsApplication.processEvents()
    widget.grab().save(path)
    print(f"  {os.path.relpath(path, REPO)}")


def main():
    from dataclasses import replace

    from qgis.core import QgsProject

    from contour_flow.core import options as opt
    from contour_flow.core.workflow import ContourRequest, run_contour_workflow
    from contour_flow.ui.contour_dialog import ContourDialog

    os.makedirs(OUT, exist_ok=True)
    project = QgsProject.instance()
    if not project.read(os.path.join(REPO, "sample_data", "contour_flow_sample.qgs")):
        raise RuntimeError(project.error())
    layers = {layer.name(): layer for layer in project.mapLayers().values()}
    wells, site, dem = layers["sample_wells"], layers["site_boundary"], layers["sample_dem"]
    extent = site.extent().buffered(45)

    def choose(combo, data):
        combo.setCurrentIndex(combo.findData(data))

    # --- generic contours
    dialog = ContourDialog()
    dialog.point_layer_combo.setLayer(wells)
    choose(dialog.value_field_combo, "ground_elev")
    dialog.boundary_layer_combo.setLayer(site)
    choose(dialog.style_combo, opt.STYLE_TOPOGRAPHIC)
    dialog.resize(540, 1400)
    dialog.show()
    QgsApplication.processEvents()
    dialog._refresh_summary()
    grab(dialog, "dialog.png")

    # --- groundwater options
    choose(dialog.style_combo, opt.STYLE_NEUTRAL)
    choose(dialog.value_field_combo, "gw_elev")
    dialog.calculate_head_check.setChecked(True)
    dialog.flow_arrows_check.setChecked(True)
    dialog.source_labels_check.setChecked(True)
    dialog.resize(540, 1760)
    QgsApplication.processEvents()
    dialog._refresh_summary()
    grab(dialog, "dialog_groundwater.png")
    dialog.advanced_group.setCollapsed(False)
    dialog.resize(540, 2500)
    grab(dialog.scroll_contents, "dialog_advanced.png")
    dialog.cleanup()
    dialog.hide()

    # --- maps
    base = dict(point_layer=wells, value_field="gw_elev", boundary_layer=site)
    result = run_contour_workflow(ContourRequest(style_preset=opt.STYLE_GROUNDWATER, **base))
    project.addMapLayer(result.contour_layer)
    render_map([wells, result.contour_layer, site], extent, os.path.join(OUT, "groundwater_contours.png"))

    result = run_contour_workflow(ContourRequest(
        groundwater_qa=True, flow_arrows=True, smoothing_mode=opt.SMOOTH_LIGHT, style_preset=opt.STYLE_GROUNDWATER,
        source_labels=True, source_label_color=opt.SOURCE_LABEL_BLACK, **base))
    project.addMapLayers([result.contour_layer, result.arrow_layer, result.source_values_layer])
    render_map([result.source_values_layer, wells, result.arrow_layer, result.contour_layer, site], extent,
               os.path.join(OUT, "groundwater_flow.png"))

    style = replace(opt.preset_style(opt.STYLE_TOPOGRAPHIC), major_color="#8a1c1c", major_line="dash dot",
                    major_width=0.8, label_color="#8a1c1c", label_size=10.0, show_minor=False)
    result = run_contour_workflow(ContourRequest(
        point_layer=wells, value_field="ground_elev", boundary_layer=site, style=style, label_decimals=0))
    project.addMapLayer(result.contour_layer)
    render_map([wells, result.contour_layer, site], extent, os.path.join(OUT, "custom_style.png"))

    result = run_contour_workflow(ContourRequest(
        source_type="raster", raster_layer=dem, style_preset=opt.STYLE_TOPOGRAPHIC, label_decimals=1))
    project.addMapLayer(result.contour_layer)
    render_map([result.contour_layer, dem], dem.extent(), os.path.join(OUT, "dem_contours.png"))
    project.clear()


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    # Qt's offscreen platform only renders text if it is given a font folder.
    windows_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    if os.path.isdir(windows_fonts):
        os.environ.setdefault("QT_QPA_FONTDIR", windows_fonts)
    QgsApplication.setPrefixPath(os.environ["QGIS_PREFIX_PATH"], True)
    app = QgsApplication([], True)
    app.initQgis()
    from qgis.PyQt.QtGui import QFont

    app.setFont(QFont("Segoe UI", 9))
    sys.path.append(os.path.join(os.environ["QGIS_PREFIX_PATH"], "python", "plugins"))
    from processing.core.Processing import Processing

    Processing.initialize()
    code = 0
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        print(f"ERROR: {exc}")
        code = 1
    sys.stdout.flush()
    os._exit(code)
