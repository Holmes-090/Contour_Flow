# Contour Flow

**Make editable contour lines in QGIS from point measurements or an elevation
raster, in a few clicks.**

Contour Flow is a free, open-source QGIS plugin. Choose a point layer with a
number field (such as groundwater levels or survey elevations) or a DEM, and
it draws clean, labeled contour lines that you can edit and save like any
other layer. The lines are an *interpretation* of your data that you can review
and adjust.

![Groundwater contours made with Contour Flow](docs/images/groundwater_contours.png)

## What you can do with it

- **Contour point data:** turn well, borehole or survey points into contours of
  groundwater level, ground surface, bedrock, or any other measured value.
- **Contour a DEM:** draw contour lines from an elevation raster.
- **Clip to your site:** keep only the contours inside a boundary polygon.
- **Get readable maps straight away:** major and minor contours, labels, and
  style presets (Neutral, Topographic, Groundwater) you can adjust.
- **Edit and keep the results:** the output is a normal QGIS line layer. Move
  lines, change the style, or save it to a GeoPackage.
- **Work with monitoring wells:** optionally calculate groundwater elevations,
  check the data and add flow-direction arrows.
- **Show the values behind the lines:** optionally label every point used with
  the value used, such as `[124.24]`.

It uses QGIS's own interpolation and contouring tools, so there is nothing
extra to install.

## Getting started

1. In QGIS, open **Plugins ▸ Manage and Install Plugins**, search for
   **Contour Flow**, and click **Install**.
   (While the plugin is marked *experimental*, tick *Show also experimental
   plugins* in the Plugin Manager's **Settings** tab first.) If it is not listed
   yet, download the ZIP from the
   [Releases page](https://github.com/Holmes-090/Contour_Flow/releases) and use
   **Install from ZIP**.
2. Add your point layer or DEM to the map.
3. Click the **Contour Flow** toolbar button, or use **Plugins ▸ Contour Flow**.
4. Choose your layer (and, for points, the value field). Optionally pick a
   polygon to clip to. Everything else is optional.
5. Click **Generate Contours**.

That's it. The new contour layer appears in your project. It is a temporary
layer, so to keep it, right-click it and choose **Make Permanent**, or set
**Save as: GeoPackage** before you generate.

<img src="docs/images/dialog.png" alt="The Contour Flow window" width="360">

## Tips

- **Interval:** *Automatic* picks a tidy contour spacing for you. Switch to
  *Fixed* to set your own, for example every 0.5 m.
- **Summary:** the Summary box shows what will happen (number of points,
  value range, contour interval) before you click Generate.
- **Message colors:** red means the contours cannot be generated, amber is a
  warning worth checking (you can continue), and gray is just information.
- **Text fields work too:** a text field such as `WL` holding `"202.51"` is
  offered as *"WL — text field, numeric values detected"*. Entries like `Dry`
  or `N/A` and blanks are skipped and reported, never treated as 0.
- **Selected features only:** contour just the points you select. **Select on
  Map** switches QGIS to its own Select Features tool for the chosen layer, and
  **Clear** clears the selection.
- **Advanced settings:** technical options such as IDW power, cell size,
  buffers, custom extent and arrow settings. The defaults work well for most data.
- **Your settings travel with the result:** every contour layer records how it
  was made, in **Layer Properties ▸ Metadata**.

## Interpolation and how far contours reach

| Method | What it does |
|---|---|
| **TIN Linear** | Straight-line interpolation between neighboring points. Nothing outside the points. |
| **TIN Clough–Tocher** | A smoother surface on the same triangles. Nothing outside the points. |
| **IDW** | Nearby points count more. Also gives values beyond the points (**extrapolation**). |

Three different things decide where contours appear:

- **Clip to polygon** only *cuts off* contours at your site boundary.
- **Interpolation extent** is the area where the surface is calculated: the
  point network (the default), the network plus a buffer, the boundary polygon,
  or a custom extent.
- **The area your data supports** is the area between your outermost points.
  TIN never goes beyond it. IDW can, and Contour Flow then warns you.

So contours may stop before the boundary. If you need them to reach it, choose
**IDW** and **Interpolation extent: Boundary polygon**, and treat the lines
beyond your points as extrapolated. A contour that the surface never reaches is
never stretched to the edge.

## Styling

Pick a preset (**Neutral**, **Topographic** or **Groundwater**), then change
anything: color, width and line style (solid, dashed, dotted, dash-dot) of the
major and minor lines, and the labels' color, size, decimals and halo.

![Custom style with minor contours hidden](docs/images/custom_style.png)

- **Show lines: Major / Minor** hides a class of lines without deleting
  anything. Tick the class in QGIS's layer tree to show it again. Labels follow
  their own setting (none, major only, all).
- **Smoothing** rounds corners for readability. The result is checked, so
  contours of different levels never cross. It does not make contours more
  accurate, and TIN Linear contours keep some corners on purpose.

## Source-point labels

Tick **Show source-point elevation labels** to see the values that drive the
contours, such as `[202.51]`, next to the points. This makes it easy to check
the lines against the data.

The labels are **optional and off by default**. They are drawn by a separate
layer (**Contour Source Values** or **GW Source Values**), so labels you have
already set up, such as well IDs, stay exactly as they are. Only points that
were really used are labeled, with the value that was really used, for example
a calculated groundwater elevation. Remove the layer when you no longer need it.

## Groundwater

Groundwater features are options of the same workflow. Use any of them, or none.

![Groundwater contours, flow arrows and source values](docs/images/groundwater_flow.png)

- **Calculate groundwater elevation:** uses *measuring-point (TOC) elevation −
  depth to water* instead of an existing field. Your layer is never changed.
- **Run groundwater QA checks:** warns about wells at one location with
  different values (often nested wells, screens or aquifers), groundwater above
  ground (with an optional ground-elevation field; this can be real artesian
  conditions), negative depths, and wells far off the site-wide trend. Wells
  are flagged, not removed.
- **Generate flow arrows:** adds a **GW Flow Direction** layer. The arrows
  represent interpreted hydraulic-gradient direction derived from the
  interpolated groundwater surface. They point from higher to lower groundwater
  elevation and are drawn within the well network by default. When they agree,
  the result also gives a *general groundwater flow direction*. This is a
  generalized interpretation, not measured flow. Use a projected CRS: with
  latitude/longitude layers, directions and gradients are not reported.

With any of these on, the output layers are named **GW Contours**, and so on.
The first time you tick one, the Groundwater preset and *Light* smoothing are
selected, unless you have already chosen a style or smoothing yourself.

Contour Flow does not calculate flow velocity, flux, travel times or
contaminant transport.

## Try it with the sample data

The [`sample_data`](sample_data/README.md) folder has a small, fictional
example: 13 wells, a site boundary and a DEM. Open
`contour_flow_sample.qgs` in QGIS and follow the short tests in its README.

The project also has a group **Example results (tick to show)** with finished
groundwater and ground-surface contours.

### Groundwater demo

1. Open `sample_data/contour_flow_sample.qgs` and start Contour Flow.
2. Choose `sample_wells`, field `gw_elev`, and **Clip to polygon** `site_boundary`.
3. Tick **Generate flow arrows** and **Show source-point elevation labels**.
4. Click **Generate Contours**. You get blue contours, about ten arrows pointing
   north-east, and a bracketed value at each well. The message gives the general
   flow direction: northeast, about 60°.
5. Tick **Calculate groundwater elevation** (`mp_elev`, `dtw`). The summary
   reports 1 skipped well (MW-10 has no depth to water) and an amber warning for
   MW-12. Its depth to water was deliberately entered 1.8 m too deep; its label
   `[95.42]` shows why the contours bend there.
6. Untick it and try the text field `wl_text`: 11 usable values, with `Dry` and
   `N/A` reported and skipped.

![Contours from the sample DEM](docs/images/dem_contours.png)

## A note on accuracy

Contours drawn from points, including groundwater contours and flow arrows, are
**interpretations**. Between your measurements the plugin can only interpolate
what the data suggests, and beyond them IDW extrapolates. Smoothing makes lines
easier to read, not more accurate. Results should be reviewed by an appropriately qualified person before being used for
technical or professional decisions.

## Requirements

- QGIS 3.44 (LTR) or newer 3.x
- The **Processing** plugin enabled (it is on by default)
- Tested on Windows. It uses only tools built into QGIS, so it should also run
  on macOS and Linux. Please report any problems there.

## Help and feedback

Found a problem or have a suggestion? Please open an issue at
<https://github.com/Holmes-090/Contour_Flow/issues>. It helps to include your
QGIS version, and any messages from **View ▸ Panels ▸ Log Messages ▸ Contour Flow**.

Contour Flow is written by Michael Holmes and published by LunarTide Software
(<lunartidesoftware@gmail.com>).

## For developers

How the plugin is built and tested: [ARCHITECTURE.md](ARCHITECTURE.md),
[DEVELOPMENT.md](DEVELOPMENT.md), [TESTING.md](TESTING.md),
[CHANGELOG.md](CHANGELOG.md).

## License

Contour Flow is free software under the GNU General Public License v2 or later
(GPL-2.0-or-later). See [LICENSE](LICENSE).
