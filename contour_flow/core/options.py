# SPDX-License-Identifier: GPL-2.0-or-later
"""User-facing options: constants, labels, defaults and validators.

Pure Python, no ``qgis`` import, so it can be unit-tested anywhere. Every
``*_problem`` function returns a plain-language sentence, or ``None`` when
the value is usable.
"""

import math
import os
import re
from dataclasses import dataclass, replace

# ------------------------------------------------------------ interpolation

METHOD_TIN_LINEAR = "tin_linear"
METHOD_TIN_CLOUGH_TOCHER = "tin_clough_tocher"
METHOD_IDW = "idw"
METHOD_LABELS = {
    METHOD_TIN_LINEAR: "TIN Linear",
    METHOD_TIN_CLOUGH_TOCHER: "TIN Clough–Tocher",
    METHOD_IDW: "IDW",
}
METHOD_TOOLTIPS = {
    METHOD_TIN_LINEAR: "Triangulates the points and interpolates linearly within each triangle "
    "(piecewise-linear surface). No values outside the points' convex hull.",
    METHOD_TIN_CLOUGH_TOCHER: "Smoother (cubic) surface on the same triangulation as TIN Linear. "
    "May slightly over- or undershoot the data.",
    METHOD_IDW: "Inverse distance weighting: nearby points have more influence. Fills the whole extent, "
    "so review results outside the measured area carefully.",
}

#: IDW distance coefficient (power). QGIS accepts 0 to 99.99.
IDW_POWER_DEFAULT = 2.0
IDW_POWER_MAX = 99.99


def idw_power_problem(power):
    if not (isinstance(power, (int, float)) and math.isfinite(power)) or power <= 0:
        return "The IDW power must be a number greater than 0."
    if power > IDW_POWER_MAX:
        return f"The IDW power can be at most {IDW_POWER_MAX:g}."
    return None


# ------------------------------------------------------------------- extent

EXTENT_POINTS = "points"
EXTENT_HULL = "hull"
EXTENT_BUFFERED_HULL = "buffered_hull"
EXTENT_BOUNDARY = "boundary"
EXTENT_CUSTOM = "custom"
EXTENT_LABELS = {
    EXTENT_POINTS: "Point network (bounding box)",
    EXTENT_HULL: "Point network (convex hull)",
    EXTENT_BUFFERED_HULL: "Point network + buffer",
    EXTENT_BOUNDARY: "Boundary polygon",
    EXTENT_CUSTOM: "Custom extent",
}
EXTENT_TOOLTIPS = {
    EXTENT_POINTS: "Interpolate over the rectangle around the points. TIN has values only inside the points' hull.",
    EXTENT_HULL: "Interpolate and keep contours only inside the points' convex hull: the area the data supports.",
    EXTENT_BUFFERED_HULL: "The convex hull plus a distance (set in Advanced settings). Beyond the hull IDW "
    "extrapolates and TIN has no values.",
    EXTENT_BOUNDARY: "Interpolate over the whole boundary polygon. Beyond the points' hull IDW extrapolates "
    "(with a warning) and TIN has no values, so TIN contours still stop at the hull.",
    EXTENT_CUSTOM: "A rectangle you set in Advanced settings.",
}


def buffer_problem(distance):
    if not (isinstance(distance, (int, float)) and math.isfinite(distance)) or distance <= 0:
        return "The hull buffer distance must be greater than 0."
    return None


def extent_problem(mode, has_boundary, buffer_distance=0.0, custom_extent_valid=False):
    """Check that the chosen extent mode has what it needs."""
    if mode not in EXTENT_LABELS:
        return f"Unknown extent mode: {mode!r}."
    if mode == EXTENT_BUFFERED_HULL:
        return buffer_problem(buffer_distance)
    if mode == EXTENT_BOUNDARY and not has_boundary:
        return "Extent 'Boundary polygon' needs a boundary layer."
    if mode == EXTENT_CUSTOM and not custom_extent_valid:
        return "Set a custom extent."
    return None


# ----------------------------------------------------------------- boundary

BOUNDARY_ALL = "all"
BOUNDARY_SELECTED = "selected"


def boundary_problem(has_boundary, feature_mode, selected_count):
    if not has_boundary:
        return None
    if feature_mode == BOUNDARY_SELECTED and selected_count == 0:
        return "Select one or more boundary polygons in QGIS, or set Boundary features to All (Advanced settings)."
    return None


# ---------------------------------------------------------------- smoothing

SMOOTH_NONE = "none"
SMOOTH_LIGHT = "light"
SMOOTH_MEDIUM = "medium"
SMOOTH_CUSTOM = "custom"
SMOOTH_LABELS = {
    SMOOTH_NONE: "None",
    SMOOTH_LIGHT: "Light",
    SMOOTH_MEDIUM: "Medium",
    SMOOTH_CUSTOM: "Custom",
}
#: Kept below the algorithm's maximum (10) to avoid heavy distortion.
SMOOTH_MAX_ITERATIONS = 5
SMOOTH_MAX_OFFSET = 0.5

#: Scale-aware smoothing:
#: ``(iterations, offset, simplify tolerance in cells, max segment length in cells)``.
#:
#: Contour lines from GDAL have a vertex in every grid cell, so Chaikin
#: smoothing alone only rounds cell-sized stair steps. The pipeline therefore
#: (1) simplifies with Douglas-Peucker at about one cell, which removes that
#: vertex noise while staying within one cell of the line; (2) densifies so no
#: segment is longer than a few cells, which bounds how far corner cutting can
#: move a line; (3) applies Chaikin corner cutting. Results are checked for
#: invalid geometries and for crossings of different levels; if any are found
#: the next milder step is used (see ``smoothing_fallbacks``).
SMOOTH_PRESETS = {SMOOTH_LIGHT: (3, 0.25, 1.0, 6.0), SMOOTH_MEDIUM: (3, 0.25, 1.5, 16.0)}
SMOOTH_CUSTOM_SIMPLIFY_CELLS = 1.0
SMOOTH_CUSTOM_SEGMENT_CELLS = 6.0


def smoothing_parameters(mode, iterations=1, offset=0.25):
    """Return ``(parameters or None, problem)`` for a smoothing mode."""
    if mode == SMOOTH_NONE:
        return None, None
    if mode in SMOOTH_PRESETS:
        return SMOOTH_PRESETS[mode], None
    if mode != SMOOTH_CUSTOM:
        return None, f"Unknown smoothing mode: {mode!r}."
    if not (isinstance(iterations, int) and 1 <= iterations <= SMOOTH_MAX_ITERATIONS):
        return None, f"Smoothing iterations must be a whole number from 1 to {SMOOTH_MAX_ITERATIONS}."
    if not (isinstance(offset, (int, float)) and 0 < offset <= SMOOTH_MAX_OFFSET):
        return None, f"Smoothing offset must be greater than 0 and at most {SMOOTH_MAX_OFFSET:g}."
    return (iterations, float(offset), SMOOTH_CUSTOM_SIMPLIFY_CELLS, SMOOTH_CUSTOM_SEGMENT_CELLS), None


def smoothing_fallbacks(params):
    """The chosen settings followed by progressively milder ones (never empty)."""
    iterations, offset, simplify, segment = params
    steps = [params, (iterations, offset, simplify, segment / 2), (1, offset, simplify / 2, segment / 4)]
    unique = []
    for step in steps:
        if step not in unique:
            unique.append(step)
    return unique


# ------------------------------------------------------- major/labels/style

#: 0 = automatic (see intervals.auto_major_every).
MAJOR_EVERY_AUTO = 0
MAJOR_EVERY_DEFAULT = 5
MAJOR_EVERY_MAX = 1000


def major_every_problem(major_every):
    if major_every == MAJOR_EVERY_AUTO:
        return None
    if not (isinstance(major_every, int) and 1 <= major_every <= MAJOR_EVERY_MAX):
        return f"'Major contour every' must be a whole number from 1 to {MAJOR_EVERY_MAX}."
    return None


LABELS_NONE = "none"
LABELS_MAJOR = "major"
LABELS_ALL = "all"
LABEL_LABELS = {
    LABELS_NONE: "Off",
    LABELS_MAJOR: "Major only",
    LABELS_ALL: "All",
}
LABEL_PRECISION_MAX = 6


def label_precision_problem(decimals):
    if not (isinstance(decimals, int) and 0 <= decimals <= LABEL_PRECISION_MAX):
        return f"Label precision must be a whole number from 0 to {LABEL_PRECISION_MAX}."
    return None


def suggested_label_precision(interval):
    """Decimals needed to show every level of ``interval`` exactly (max 6)."""
    for decimals in range(LABEL_PRECISION_MAX + 1):
        if abs(round(interval, decimals) - interval) < 1e-9 * max(1.0, abs(interval)):
            return decimals
    return LABEL_PRECISION_MAX


#: Line styles: QGIS simple-line pen styles.
LINE_STYLE_LABELS = {"solid": "Solid", "dash": "Dashed", "dot": "Dotted", "dash dot": "Dash-dot"}
LINE_WIDTH_MIN_MM, LINE_WIDTH_MAX_MM = 0.05, 5.0
LABEL_SIZE_MIN, LABEL_SIZE_MAX = 4.0, 40.0

STYLE_NEUTRAL = "neutral"
STYLE_TOPOGRAPHIC = "topographic"
STYLE_GROUNDWATER = "groundwater"
STYLE_CUSTOM = "custom"


@dataclass(frozen=True)
class ContourStyle:
    """Editable contour style (colors ``#rrggbb``, widths in millimetres, label size in points)."""

    major_color: str = "#000000"
    major_width: float = 0.6
    major_line: str = "solid"
    minor_color: str = "#595959"
    minor_width: float = 0.25
    minor_line: str = "solid"
    label_color: str = "#000000"
    label_size: float = 8.0
    label_halo: bool = True
    show_major: bool = True
    show_minor: bool = True


#: Presets fill the style controls; every value can then be changed.
STYLE_PRESETS = {
    STYLE_NEUTRAL: {"label": "Neutral", "style": ContourStyle()},
    STYLE_TOPOGRAPHIC: {"label": "Topographic", "style": ContourStyle(
        major_color="#7a4a1f", minor_color="#b07a4a", label_color="#7a4a1f")},
    STYLE_GROUNDWATER: {"label": "Groundwater", "style": ContourStyle(
        major_color="#1f5fbf", minor_color="#1f5fbf", label_color="#1f5fbf")},
}
STYLE_LABELS = {**{key: value["label"] for key, value in STYLE_PRESETS.items()}, STYLE_CUSTOM: "Custom"}


def preset_style(preset):
    return STYLE_PRESETS[preset]["style"]


def matching_preset(style):
    """The preset whose look equals ``style`` (visibility aside), or ``STYLE_CUSTOM``."""
    plain = replace(style, show_major=True, show_minor=True)
    for key, value in STYLE_PRESETS.items():
        if value["style"] == plain:
            return key
    return STYLE_CUSTOM


def is_color(text):
    return isinstance(text, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", text) is not None


def style_problem(style):
    for name in ("major_color", "minor_color", "label_color"):
        if not is_color(getattr(style, name)):
            return f"Invalid color for {name.replace('_', ' ')}: {getattr(style, name)!r}."
    for name in ("major_width", "minor_width"):
        width = getattr(style, name)
        if not (isinstance(width, (int, float)) and LINE_WIDTH_MIN_MM <= width <= LINE_WIDTH_MAX_MM):
            return f"The {name.replace('_', ' line ')} must be {LINE_WIDTH_MIN_MM:g} to {LINE_WIDTH_MAX_MM:g} mm."
    for name in ("major_line", "minor_line"):
        if getattr(style, name) not in LINE_STYLE_LABELS:
            return f"Unknown line style: {getattr(style, name)!r}."
    size = style.label_size
    if not (isinstance(size, (int, float)) and LABEL_SIZE_MIN <= size <= LABEL_SIZE_MAX):
        return f"The label size must be {LABEL_SIZE_MIN:g} to {LABEL_SIZE_MAX:g} points."
    return None


def halo_color(color):
    """White halo for dark text, dark halo for light text (perceived brightness)."""
    red, green, blue = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return "#333333" if 0.299 * red + 0.587 * green + 0.114 * blue > 170 else "#ffffff"


# ------------------------------------------------------ source-point labels

SOURCE_LABEL_BLUE = "#1f5fbf"
SOURCE_LABEL_BLACK = "#000000"
SOURCE_LABEL_WHITE = "#ffffff"
SOURCE_LABEL_COLORS = {SOURCE_LABEL_BLUE: "Blue", SOURCE_LABEL_BLACK: "Black", SOURCE_LABEL_WHITE: "White"}
#: Default source-label color per preset.
SOURCE_LABEL_DEFAULTS = {
    STYLE_NEUTRAL: SOURCE_LABEL_BLACK,
    STYLE_TOPOGRAPHIC: SOURCE_LABEL_BLACK,
    STYLE_GROUNDWATER: SOURCE_LABEL_BLUE,
}
#: "Use the contour label decimals".
SOURCE_DECIMALS_SAME = -1
SOURCE_VALUES_NAME = "Contour Source Values"
GW_SOURCE_VALUES_NAME = "GW Source Values"


def source_decimals(requested, label_decimals):
    return label_decimals if requested == SOURCE_DECIMALS_SAME else requested


def source_label_expression(decimals, field="value"):
    """QGIS label expression, e.g. ``[124.24]``: point decimal, no thousands separator."""
    return f"'[' || format_number(\"{field}\", {int(decimals)}, 'en', true, false) || ']'"


#: Attribute names that usually identify a well, borehole or survey point.
IDENTIFIER_HINT = re.compile(
    r"^(well|loc|location|site|station|bore|borehole|mw|point|pt|sample)?[ _-]?(id|name|no|num)$"
    r"|^(well|station|borehole|bore|location|mw)$|well.?(id|name|no)",
    re.IGNORECASE,
)


def identifier_field(names, display_field=""):
    """Best identifier among field ``names``, or ``""``. Row numbers (fid) are never chosen."""
    names = [n for n in names if n.lower() not in ("fid", "ogc_fid", "objectid")]
    for name in names:
        if IDENTIFIER_HINT.search(name):
            return name
    return display_field if display_field in names else ""


# ------------------------------------------------------------------- output

OUTPUT_TEMPORARY = "temporary"
OUTPUT_GEOPACKAGE = "geopackage"
SURFACE_NONE = "none"
SURFACE_TEMPORARY = "temporary"
SURFACE_GEOTIFF = "geotiff"


def clean_layer_name(name):
    """Trim and collapse whitespace; drop control characters."""
    name = re.sub(r"[\x00-\x1f\x7f]", "", name or "")
    return re.sub(r"\s+", " ", name).strip()


def default_layer_name(base, interval, smoothed=False):
    name = f"Contours {base} ({interval:g})"
    return f"{name} smoothed" if smoothed else name


def unique_name(name, existing):
    """Return ``name``, or ``name_2``, ``name_3``... not in ``existing`` (case-insensitive)."""
    taken = {n.lower() for n in existing}
    if name.lower() not in taken:
        return name
    counter = 2
    while f"{name}_{counter}".lower() in taken:
        counter += 1
    return f"{name}_{counter}"


def unique_file_path(path, exists=os.path.exists):
    """Return ``path`` or ``stem_2.ext``, ``stem_3.ext``... that does not exist yet."""
    if not exists(path):
        return path
    stem, extension = os.path.splitext(path)
    counter = 2
    while exists(f"{stem}_{counter}{extension}"):
        counter += 1
    return f"{stem}_{counter}{extension}"


def output_path_problem(path, extension, description):
    """Check a file path the plugin will create or add a layer to."""
    if not path:
        return f"Choose a {description} file."
    if not path.lower().endswith(extension):
        return f"The {description} file name must end with {extension}."
    folder = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(folder):
        return f"The folder {folder} does not exist."
    if os.path.exists(path):
        if not os.access(path, os.W_OK):
            return f"The file {path} is not writable."
    elif not os.access(folder, os.W_OK):
        return f"The folder {folder} is not writable."
    return None
