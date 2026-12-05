# SPDX-License-Identifier: GPL-2.0-or-later
"""Tests for core.options, core.report and major classification (plain Python)."""

import os
import tempfile
import unittest
from dataclasses import replace

from contour_flow.core import options as o
from contour_flow.core.intervals import auto_major_every, is_major_level
from contour_flow.core.report import (
    DISCLAIMER,
    format_value,
    metadata_json,
    metadata_text,
    parse_metadata_json,
)


class IdwTests(unittest.TestCase):
    def test_default_ok(self):
        self.assertIsNone(o.idw_power_problem(o.IDW_POWER_DEFAULT))

    def test_bounds(self):
        self.assertIsNone(o.idw_power_problem(0.5))
        self.assertIsNone(o.idw_power_problem(99.99))
        self.assertIsNotNone(o.idw_power_problem(0))
        self.assertIsNotNone(o.idw_power_problem(-1))
        self.assertIsNotNone(o.idw_power_problem(100))
        self.assertIsNotNone(o.idw_power_problem(float("nan")))


class ExtentTests(unittest.TestCase):
    def test_simple_modes_ok(self):
        for mode in (o.EXTENT_POINTS, o.EXTENT_HULL):
            self.assertIsNone(o.extent_problem(mode, has_boundary=False))

    def test_buffer_required(self):
        self.assertIsNotNone(o.extent_problem(o.EXTENT_BUFFERED_HULL, False, buffer_distance=0))
        self.assertIsNone(o.extent_problem(o.EXTENT_BUFFERED_HULL, False, buffer_distance=10))

    def test_buffer_validation(self):
        self.assertIsNone(o.buffer_problem(0.001))
        for bad in (0, -5, float("inf"), None):
            self.assertIsNotNone(o.buffer_problem(bad))

    def test_boundary_mode_needs_boundary(self):
        self.assertIn("boundary", o.extent_problem(o.EXTENT_BOUNDARY, has_boundary=False))
        self.assertIsNone(o.extent_problem(o.EXTENT_BOUNDARY, has_boundary=True))

    def test_custom_needs_extent(self):
        self.assertIsNotNone(o.extent_problem(o.EXTENT_CUSTOM, False, custom_extent_valid=False))
        self.assertIsNone(o.extent_problem(o.EXTENT_CUSTOM, False, custom_extent_valid=True))

    def test_unknown_mode(self):
        self.assertIsNotNone(o.extent_problem("world", False))

    def test_every_mode_has_a_label_and_tooltip(self):
        self.assertEqual(set(o.EXTENT_LABELS), set(o.EXTENT_TOOLTIPS))


class BoundaryTests(unittest.TestCase):
    def test_no_boundary_is_fine(self):
        self.assertIsNone(o.boundary_problem(False, o.BOUNDARY_SELECTED, 0))

    def test_selected_without_selection(self):
        self.assertIn("Select one or more boundary polygons", o.boundary_problem(True, o.BOUNDARY_SELECTED, 0))

    def test_selected_with_selection(self):
        self.assertIsNone(o.boundary_problem(True, o.BOUNDARY_SELECTED, 2))
        self.assertIsNone(o.boundary_problem(True, o.BOUNDARY_ALL, 0))


class SmoothingTests(unittest.TestCase):
    def test_none(self):
        self.assertEqual(o.smoothing_parameters(o.SMOOTH_NONE), (None, None))

    def test_presets(self):
        self.assertEqual(o.smoothing_parameters(o.SMOOTH_LIGHT), ((3, 0.25, 1.0, 6.0), None))
        self.assertEqual(o.smoothing_parameters(o.SMOOTH_MEDIUM), ((3, 0.25, 1.5, 16.0), None))

    def test_fallbacks_get_milder(self):
        steps = o.smoothing_fallbacks((3, 0.25, 1.0, 6.0))
        self.assertEqual(steps, [(3, 0.25, 1.0, 6.0), (3, 0.25, 1.0, 3.0), (1, 0.25, 0.5, 1.5)])

    def test_custom_ok(self):
        self.assertEqual(o.smoothing_parameters(o.SMOOTH_CUSTOM, 3, 0.4), ((3, 0.4, 1.0, 6.0), None))

    def test_custom_invalid(self):
        for iterations, offset in [(0, 0.25), (6, 0.25), (2.5, 0.25), (2, 0), (2, 0.6)]:
            params, problem = o.smoothing_parameters(o.SMOOTH_CUSTOM, iterations, offset)
            self.assertIsNone(params)
            self.assertIsNotNone(problem, (iterations, offset))

    def test_unknown(self):
        self.assertIsNotNone(o.smoothing_parameters("heavy")[1])


class MajorAndLabelTests(unittest.TestCase):
    def test_major_every_four_quarter_interval(self):
        values = [100.0, 100.25, 100.5, 100.75, 101.0, 101.25]
        self.assertEqual([is_major_level(v, 0.25, 4) for v in values],
                         [True, False, False, False, True, False])

    def test_major_negative_and_float_noise(self):
        self.assertTrue(is_major_level(-1.0, 0.25, 4))
        self.assertTrue(is_major_level(0.1 * 30, 0.1, 10))  # 3.0000000000000004
        self.assertFalse(is_major_level(2.9, 0.1, 10))

    def test_major_every_one_means_all(self):
        self.assertTrue(all(is_major_level(v, 2, 1) for v in (2, 4, 6)))

    def test_major_invalid(self):
        with self.assertRaises(ValueError):
            is_major_level(1, 0, 4)
        self.assertIsNone(o.major_every_problem(o.MAJOR_EVERY_AUTO))  # 0 = automatic
        self.assertIsNotNone(o.major_every_problem(-1))
        self.assertIsNotNone(o.major_every_problem(2.5))
        self.assertIsNone(o.major_every_problem(5))

    def test_auto_major_every_gives_round_majors(self):
        for interval, every, major in [(0.25, 4, 1.0), (0.5, 2, 1.0), (1, 5, 5), (2, 5, 10), (2.5, 4, 10),
                                       (5, 2, 10), (0.1, 5, 0.5), (20, 5, 100), (0.05, 2, 0.1)]:
            self.assertEqual(auto_major_every(interval), every, interval)
            self.assertAlmostEqual(interval * auto_major_every(interval), major)

    def test_auto_major_every_unusual_interval(self):
        self.assertEqual(auto_major_every(0.3), 5)
        with self.assertRaises(ValueError):
            auto_major_every(0)

    def test_label_precision(self):
        self.assertIsNone(o.label_precision_problem(0))
        self.assertIsNone(o.label_precision_problem(6))
        for bad in (-1, 7, 1.5):
            self.assertIsNotNone(o.label_precision_problem(bad))

    def test_suggested_precision(self):
        self.assertEqual(o.suggested_label_precision(5), 0)
        self.assertEqual(o.suggested_label_precision(0.5), 1)
        self.assertEqual(o.suggested_label_precision(0.25), 2)
        self.assertEqual(o.suggested_label_precision(0.1), 1)

    def test_style_presets(self):
        for preset in o.STYLE_PRESETS:
            style = o.preset_style(preset)
            self.assertIsNone(o.style_problem(style), preset)
            self.assertLess(style.minor_width, style.major_width, preset)
            self.assertTrue(style.show_major and style.show_minor, preset)
        groundwater = o.preset_style(o.STYLE_GROUNDWATER)
        self.assertEqual({groundwater.major_color, groundwater.minor_color, groundwater.label_color}, {"#1f5fbf"})

    def test_matching_preset(self):
        for preset in o.STYLE_PRESETS:
            self.assertEqual(o.matching_preset(o.preset_style(preset)), preset)
        edited = replace(o.preset_style(o.STYLE_GROUNDWATER), major_width=0.9)
        self.assertEqual(o.matching_preset(edited), o.STYLE_CUSTOM)
        hidden = replace(o.preset_style(o.STYLE_GROUNDWATER), show_minor=False)
        self.assertEqual(o.matching_preset(hidden), o.STYLE_GROUNDWATER)  # visibility is not part of the look

    def test_style_problem(self):
        style = o.ContourStyle()
        for bad in (dict(major_color="red"), dict(minor_color="#12345"), dict(major_width=0), dict(minor_width=9),
                    dict(major_line="wavy"), dict(label_size=1)):
            self.assertIsNotNone(o.style_problem(replace(style, **bad)), bad)
        for line in o.LINE_STYLE_LABELS:
            self.assertIsNone(o.style_problem(replace(style, minor_line=line)))

    def test_halo_contrasts_with_text(self):
        self.assertEqual(o.halo_color("#ffffff"), "#333333")
        self.assertEqual(o.halo_color("#ffff00"), "#333333")
        for dark in ("#000000", "#1f5fbf", "#7a4a1f"):
            self.assertEqual(o.halo_color(dark), "#ffffff")


class PrecisionTests(unittest.TestCase):
    """Audit F10: refuse intervals the processing cannot resolve, instead of returning no lines."""

    def test_absolute_floor(self):
        from contour_flow.core.intervals import MIN_INTERVAL, precision_problem

        self.assertIsNone(precision_problem(0, 1e-4, MIN_INTERVAL))
        self.assertIsNotNone(precision_problem(0, 4e-6, 5e-7))
        self.assertIn("below what the processing resolves", precision_problem(0, 4e-6, 5e-7))

    def test_float32_floor_scales_with_the_values(self):
        from contour_flow.core.intervals import precision_problem

        self.assertIsNone(precision_problem(295, 305, 0.001))  # ordinary groundwater heads
        self.assertIsNone(precision_problem(4990, 5010, 0.01))
        self.assertIsNotNone(precision_problem(4990, 5010, 0.001))  # GDAL gave 9 of 10 lines here
        self.assertIsNone(precision_problem(4990, 5010, 0.001, float32=False))
        self.assertIsNotNone(precision_problem(-100005, -99995, 0.01))  # negative values count by size
        self.assertIn("32-bit", precision_problem(1e5, 1e5 + 1, 0.01))


class SourceLabelTests(unittest.TestCase):
    def test_bracket_expression_and_decimals(self):
        self.assertEqual(o.source_label_expression(2),
                         "'[' || format_number(\"value\", 2, 'en', true, false) || ']'")
        self.assertIn(", 0,", o.source_label_expression(0))

    def test_precision_follows_contour_labels(self):
        self.assertEqual(o.source_decimals(o.SOURCE_DECIMALS_SAME, 2), 2)
        self.assertEqual(o.source_decimals(0, 2), 0)
        self.assertEqual(o.source_decimals(3, 2), 3)

    def test_default_colors(self):
        self.assertEqual(o.SOURCE_LABEL_DEFAULTS[o.STYLE_GROUNDWATER], o.SOURCE_LABEL_BLUE)
        self.assertEqual(o.SOURCE_LABEL_DEFAULTS[o.STYLE_NEUTRAL], o.SOURCE_LABEL_BLACK)
        self.assertEqual(o.SOURCE_LABEL_DEFAULTS[o.STYLE_TOPOGRAPHIC], o.SOURCE_LABEL_BLACK)
        self.assertEqual(list(o.SOURCE_LABEL_COLORS.values()), ["Blue", "Black", "White"])
        self.assertTrue(all(o.is_color(c) for c in o.SOURCE_LABEL_COLORS))

    def test_identifier_field(self):
        self.assertEqual(o.identifier_field(["fid", "well_id", "gw_elev"]), "well_id")
        self.assertEqual(o.identifier_field(["gw_elev", "Name"]), "Name")
        self.assertEqual(o.identifier_field(["fid", "elev", "LocationID"]), "LocationID")
        self.assertEqual(o.identifier_field(["fid", "elev"], display_field="fid"), "")
        self.assertEqual(o.identifier_field(["elev", "label"], display_field="label"), "label")
        self.assertEqual(o.identifier_field(["width", "valid"]), "")  # "id" inside a word is not an identifier


class NamingTests(unittest.TestCase):
    def test_clean_layer_name(self):
        self.assertEqual(o.clean_layer_name("  My \t contours\n "), "My contours")
        self.assertEqual(o.clean_layer_name(None), "")

    def test_default_layer_name(self):
        self.assertEqual(o.default_layer_name("gw_elev", 0.25), "Contours gw_elev (0.25)")
        self.assertEqual(o.default_layer_name("DEM", 5, smoothed=True), "Contours DEM (5) smoothed")

    def test_unique_name(self):
        self.assertEqual(o.unique_name("c", []), "c")
        self.assertEqual(o.unique_name("c", ["C"]), "c_2")
        self.assertEqual(o.unique_name("c", ["c", "c_2", "C_3"]), "c_4")

    def test_unique_file_path(self):
        existing = {"/x/a.tif", "/x/a_2.tif"}
        self.assertEqual(o.unique_file_path("/x/b.tif", existing.__contains__), "/x/b.tif")
        self.assertEqual(o.unique_file_path("/x/a.tif", existing.__contains__), "/x/a_3.tif")

    def test_output_path_problem(self):
        with tempfile.TemporaryDirectory() as folder:
            good = os.path.join(folder, "out.gpkg")
            self.assertIsNone(o.output_path_problem(good, ".gpkg", "GeoPackage"))
            self.assertIn(".gpkg", o.output_path_problem(os.path.join(folder, "out.shp"), ".gpkg", "GeoPackage"))
            self.assertIn("does not exist", o.output_path_problem(os.path.join(folder, "missing", "o.gpkg"), ".gpkg", "GeoPackage"))
            self.assertIn("Choose", o.output_path_problem("", ".gpkg", "GeoPackage"))


class MetadataTests(unittest.TestCase):
    ITEMS = [("Input type", "points"), ("Cell size", 0.5), ("Smoothing", None),
             ("Keep unsmoothed", True), ("Extent", (1.0, 2.0))]

    def test_format_value(self):
        self.assertEqual(format_value(0.25), "0.25")
        self.assertEqual(format_value(None), "none")
        self.assertEqual(format_value(False), "no")
        self.assertEqual(format_value([1.5, "a"]), "1.5, a")

    def test_text(self):
        text = metadata_text(self.ITEMS, ["W1"])
        self.assertIn("Cell size: 0.5", text)
        self.assertIn("Smoothing: none", text)
        self.assertIn("- W1", text)
        self.assertTrue(text.endswith(DISCLAIMER))

    def test_json_roundtrip(self):
        items, warnings = parse_metadata_json(metadata_json(self.ITEMS, ["W1"]))
        self.assertEqual(items[0], ("Input type", "points"))
        self.assertEqual(items[1], ("Cell size", 0.5))
        self.assertEqual(items[4], ("Extent", [1.0, 2.0]))
        self.assertEqual(warnings, ["W1"])

    def test_json_non_finite(self):
        items, _ = parse_metadata_json(metadata_json([("x", float("inf"))]))
        self.assertEqual(items, [("x", "inf")])


if __name__ == "__main__":
    unittest.main()
