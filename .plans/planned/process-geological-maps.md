# Processing geological maps and cross-sections

27 December 2026 · Proposed implementation plan by Astra · Earth Explorer

**Goal.** From an open paper, ask “Where are Areas 1 and 2? Show both outlines and lay the map over the globe. When I click the traverse, show the section underneath.” The answer should include the measured corners, source figure, assumptions and positional uncertainty. When placement is underdetermined, show the usable local geometry and the smallest missing observation.

Add exactly three model tools. Extend the existing document reader for figure discovery. Keep estimation, map rendering and section rendering separate so a user can inspect, edit and reuse a solution without repeating extraction.

| Tool | One call can do this |
| --- | --- |
| `georeference_map` | Resolve one panel, combine optional axes, location controls, scale and direction, fit and check a transform, and locate all supplied or selected features together. |
| `show_map_overlay` | Draw the panel footprint and selected features, optionally drape the rectified raster with adjustable opacity. Also accept known geographic geometry directly. |
| `show_geological_section` | Link a section image to an ordered surface trace. Draw a clickable line with a synchronized inset and, when calibrated, an optional 3D curtain. |

## 1. Start with the paper that motivated the request

A chat session opened *Stratigraphic Interpretation of Magnetotelluric Data in Central Saudi Arabia*. The model searched the text, selected an unrelated “Central Province”, tried to find Ghawar by name and drew circles at guessed locations. The question concerned two rectangles printed **inside** a figure. An administrative boundary, a restaurant named Ghawar and a country centre are unsuitable controls.

I checked the saved DCLX and called the current [Library.picture](../../src/backend/earth_explorer/documents.py#L304) reader. It returns the following images. The earlier session's claim that the archive held only captions does not describe the available document. Keep this document as an optional local acceptance case. Use original synthetic diagrams in CI and do not commit the paper or local session.

| Figure | Page, native pixels | Role in the workflow |
| --- | --- | --- |
| 1 | 2, 681 × 469 | Location map. Riyadh dot, north arrow, 0–50–100 km bar, two rectangles, oil fields and profile line. |
| 6 | 6, 1051 × 427 | SW–NE MT traverse, kilometre depth ticks, horizontal scale, wells A and B, MT sites and interpreted layers. |
| 7 | 8, 611 × 962 | Area 1 detail. North points left. Includes Well A, faults, sites and thickness values. |
| 8 | 9, 680 × 989 | Area 2 detail. North points up. Includes Well B, faults, sites, contours and profile. |
| 9 | 10, 675 × 983 | Gravity residual map for the Figure 8 area. Check actual frame correspondence before reusing a transform. |

### 1.1 Reproducible first pass

The following pixel readings are **approximate visual picks**, intended to seed the editor. Re-measure at native resolution. The first number is horizontal x and the second is downward y. This is a tool input example, not a claim of surveyed geographic coordinates.

```json
{
  "document": "11111111_v1",
  "picture": 1,
  "pixel_space": {"width": 681, "height": 469, "origin": "top_left_edge"},
  "frame": [[2,2],[679,2],[679,467],[2,467]],
  "locations": [
    {"pixel":[260,326], "place":{"name":"Riyadh","country":"SA","kind":"city"}}
  ],
  "scale": {"from":[24,41], "to":[169,41], "distance":100, "unit":"km"},
  "direction": {"tail":[86,130], "tip":[86,81], "reference":"true_north"},
  "features": [
    {"id":"area1","label":"AREA 1","type":"polygon","pixels":[[96,190],[227,190],[227,266],[96,266]]},
    {"id":"area2","label":"AREA 2","type":"polygon","pixels":[[263,33],[365,33],[365,190],[263,190]]},
    {"id":"mt","label":"PROFILE LOCATION","type":"line","pixels":[[174,229],[350,103]]}
  ],
  "method":"auto"
}
```

1. Match the **dot** beside Riyadh to a verified city reference. Show candidate coordinates, type, country, provider ID and date. The symbol may be displaced and a modern place centroid may differ from the intended city centre. Record this as anchor uncertainty. Treat the north reference above as an explicit assumption because the figure only says N.
2. Use both ends of the bar. Here 100 km spans about 145 native pixels, or 0.690 km/px. The session's 50 km per 88 px could refer to another rendition. Convert pixel spaces before combining readings. Never transfer a bare pixel length between images.
3. As a quick manual check, Area 1 measures about 90 × 52 km, Area 2 about 70 × 108 km and the profile about 149 km. The paper reports approximately 93 × 55 km, 75 × 110 km and 160 km. Keep the discrepancies visible. They could reflect a schematic drawing, endpoint choices, projection or scale variation. Do not stretch the map to force agreement.
4. Return three separate geometries for the map frame and the two survey boxes, plus the trace. Present eight area vertices in a table with pixel, latitude, longitude, uncertainty and source. The rectangles remain rectangles in image space. Preserve transformed vertices and curved edges on Earth. With this single anchor the absolute placement is **approximate**.
5. On Figure 6 the plot runs roughly from x=41 to 1013. The well guides lie near x=85 and 1001. Its 20 km bar spans about 115 px, so the well separation is about 159 km. This agrees approximately with the caption. It does not prove that the profile endpoints in Figure 1 coincide with both wells. Check Figures 7 and 8 and allow plot margins beyond the calibrated span.
6. Register the detail figures independently. Use the common trace, wells and survey boundaries as candidate links. Figure 7 must rotate correctly. A control derived from Figure 1 inherits its uncertainty and cannot independently validate Figure 1. Figure 2 is an example of a layered model without a demonstrated surface trace. Keep it in the document viewer unless independent placement evidence is supplied.

## 2. Find and measure the correct image

Extend `read_document` in [tools.py](../../src/backend/earth_explorer/tools.py) with a paged `pictures` listing and optional caption, figure-label and page filters. Return the version reference, picture ordinal, printed figure label, page, caption, source bounds, native dimensions, image digest, available renditions and classification candidates. A printed “Figure 6” need not be picture 6. One picture may contain several maps, an inset, a legend and a section. Resolve ambiguity by showing candidates. Never substitute a similarly named internet image.

- Try the embedded picture, then a crop from the stored page image. If necessary, offer a bounded local re-render of the embedded PDF at a higher resolution. If only a caption is available, explain which source is missing. Store the exact rendition identity. A higher-resolution crop can have different margins and rotation.
- Preserve [the existing preview](../../src/backend/earth_explorer/documents.py#L410) for vision models. Return the inverse preview-to-native transform, including crop, rotation, scaling and padding. The current reader can shrink or JPEG-encode an image. Never measure the model preview as though it were the native raster.
- Use an explicit panel polygon, exclusions and a stable `panel_id`. Default to the whole picture with a warning if a frame is unclear. Keep frame, image bounds, inset frames, geological features and legend masks separate. Never fit two panels with different scales together.
- Canonical space is the original oriented raster, top-left outer edge (0,0), bottom-right outer edge (W,H), first pixel centre (0.5,0.5). Floating-point coordinates are allowed. Store every transform between PDF page, picture, panel, preview and browser canvas. Device pixel ratio, zoom and scroll must not change a pick. Follow [GDAL's pixel and line convention](https://gdal.org/en/stable/tutorials/geotransforms_tut.html).
- Add a “Locate figure” workspace with a magnifier, image/globe side by side, synchronized point pairs, undo, visibility toggles and a residual table. Click either side to correct a match. Offer a manual route even without a vision model. Deliberate processing of a selected figure can run interactively. Bulk discovery uses the existing jobs overview and Start workflow.

### 2.1 Deriving objects from pixels

Use the model for interpretation and candidate proposals. Use deterministic image measurements and the numerical solver for positions. Keep the proposal and accepted geometry separately.

| Object | Proposed extraction | Check before use |
| --- | --- | --- |
| Map frame, survey rectangles | Long-line detection, contours, fitted intersections, label inside or adjacent | Four distinct corners, closed non-crossing ring, no legend or caption box |
| Axes and grid | OCR edge labels, group ticks by side, intersect grid lines, parse hemisphere, DMS, decimal degrees, UTM and units | Monotone order, repeated labels on opposite edges, correct sign, zone, datum and axis type |
| Scale bar and arrow | Read units, endpoints, subdivisions, arrow tip and N label | Full vs half bar, orientation, graphic vs printed ratio, local vs inset scale |
| Cities, wells and MT stations | Pair nearby OCR labels with dots, crosses or triangle centroids | Inspect the symbol, not the text centre. Match country, feature class, spelling and historical context |
| Profiles, faults and contacts | Trace polylines, snap intersections and preserve gaps | Exclude arrows, leader lines, grid and borders. Keep bends, order and uncertain segments |
| Units, fields, contours | Legend-guided colour segmentation, connected components and manual vertex correction | Preserve holes, line values and units. Distinguish measured site values, contour labels, thickness, depth and no-data |

Reuse `search_places`, `find_features`, Wikidata and user control tables for candidates. Prefer known survey coordinates over modern centroid matches. Limit searches to the paper's geography and feature type. Reject wrong-country candidates and flag ambiguous names. A field outline or city extent is not a precise point. Request a particular point or attach a large uncertainty. Without network access use cached or supplied references. Never send the raster to a geocoder.

## 3. Tool 1 — georeference_map

One public call accepts any combination of optional observations. The source is required, either a versioned picture/panel or an existing solution revision. No supplied observations means inspect for candidates and report what is missing. It does not imply that a unique solution exists. The call can internally resolve places, measure features, fit, validate and convert multiple geometries in one batch.

| Input | Meaning |
| --- | --- |
| `axes[]` | Individual tick or grid constraints with pixel, coordinate component, value and unit. An intersection can have both components. A longitude tick alone constrains longitude only. |
| `crs` | Printed CRS, datum, zone, hemisphere and axis units where applicable. Keep a printed grid and a geographic graticule distinct. |
| `locations[]` | Pixel paired with explicit lon/lat, projected easting/northing plus CRS, a stable place/asset reference or a constrained lookup as in §1.1. |
| `scale`, `scales[]` | Two pixel endpoints or a pixel length, real distance and explicit unit (m, km, international miles, feet or nautical miles). Separate x/y bars must identify their axes. Support multiple local observations. |
| `direction` | Arrow tail and tip, or a known bearing along a measured segment. Distinguish true, grid, magnetic and assumed north. Require convergence or dated declination information before treating other norths as true. |
| `features[]` | Named points, ordered paths and polygon rings in the same pixel space. Accept selected candidate IDs, supplied vertices or requested labels to search for. |
| `method`, `controls` | Automatic by default. Allow a constrained model, excluded points and held-out checks. Each observation can specify uncertainty, provenance and role. Accept an existing transform for measuring more features without refitting. |

Additional examples of valid observation fragments, all combinable in the same request:

```json
{
  "axes":[
    {"pixel":[40,220],"component":"latitude","value":"24°30′N"},
    {"pixel":[420,35],"component":"longitude","value":"46°45′E"}
  ],
  "locations":[{"pixel":[185,98],"lon":46.62,"lat":24.73,"sigma_m":300}],
  "scale":{"pixels":88,"distance":50,"unit":"km"},
  "direction":{"tail":[30,90],"tip":[30,40],"reference":"true_north"}
}
```

These are synthetic values. Validate finite numbers, pixel bounds, coordinate ranges, positive scales, distinct endpoints, units and mutually exclusive forms. Return field-level corrections. Keep the tool schema compact by resolving reusable observations from a panel ID.

### 3.1 Determine what can be solved

| Evidence | Simplest justified model | Limits |
| --- | --- | --- |
| Printed coordinates and known projection | Fit image to the printed grid, then invert its CRS | Validate datum, grid units, hemisphere and axis order. Easting/northing alone do not identify a CRS. |
| Independent linear longitude and latitude axes | Fit two 1D slopes and offsets, at least two distinct ticks per component | Only when axes are aligned and linear. Curved graticules require a projection or more evidence. |
| One point, scale and north | Orientation-preserving similarity in a local metric plane | Exact under assumptions only. Uniform scale, no shear, correct aspect and local north are required. |
| Two distinct point pairs | Similarity from baseline length and angle | No independent residual check. Short baselines amplify error. |
| Three non-collinear pairs | Affine if unequal scale or shear is justified | No redundancy at three. Prefer a simpler fit if equally supported. |
| Four well-distributed pairs, no three collinear | Projective transform for a photographed planar sheet | Only with perspective evidence. Check the denominator throughout the panel and validate with extra points. |
| Dense controls on distorted scans | Later optional local warp with regularization | Require held-out improvement, no foldovers and explicit limits outside coverage. |
| Mixed partial axes, landmarks, scale and direction | Weighted constrained fit using every independent observation | Test numerical rank and conditioning. Counting observations alone is insufficient. |
| Scale and direction only | Relative positions and dimensions | Missing translation. Ask for one located point. |
| One point plus scale or direction only | A partial family of solutions | Ask for orientation or distance, respectively, or another distinct point. |
| Ambiguous location, unknown projected grid or conflicting evidence | Candidate alternatives or local-only geometry | No automatic geographic placement. Explain the specific missing information. |

### 3.2 Computation and quality

1. Normalize observations in the backend. Use an explicit coordinate adapter with longitude first at the geographic API boundary. Preserve native CRS and units. For a known projection, solve there. For a local unknown projection use an ellipsoidal local plane such as [PROJ azimuthal equidistant](https://proj.org/en/stable/operations/projections/aeqd.html) centred near the control. Mark the projection assumption and check scale variation over the frame. Avoid fitting metres directly to raw degrees. Treat regional or polar extrapolation conservatively.
2. For one anchor at pixel p0 with local coordinates E0,N0, let n be the normalized screen vector from the north arrow tail to tip and e = (−n_y,n_x). With scale s in metres per native pixel and d = p − p0, compute E = E0 + s(d·e), N = N0 + s(d·n). North up yields east right and north toward decreasing image y. Invert the projection for longitude/latitude. This is a similarity with fixed orientation and scale. One anchor cannot establish general affine distortion.
3. For mixed evidence define a forward map F(pixel) into the working plane. Point residuals compare both components. Ticks compare the one labelled coordinate after transformation to their CRS. Scale residuals compare endpoint distance to the bar. Direction residuals compare wrapped bearings, not angle differences across 360°. Convert each residual to units of its uncertainty. Specify whether a distance is on the grid or ground. Avoid counting OCR and a human correction of the same tick twice.
4. Use normalized coordinates and QR or SVD for linear least squares. Use bounded nonlinear least squares where distances, angles or projection changes require it. Check rank, condition, distribution across the panel and forward/inverse consistency. Start with the simplest adequate model. With redundant observations, use robust fitting and display suspect points. Never silently discard contradictions. Reject degenerate, mirrored unless explicitly documented, singular or folded solutions.
5. Report residuals in native pixels and physical units, RMS, maximum, number of independent checks, coverage and extrapolation. Hold out independently known features where possible. An exact fit to the minimum number of controls is unvalidated. Show a sensitivity envelope by perturbing control locations, pixel picks, angle and scale within stated tolerances and refitting. Distinguish that envelope from a statistical confidence interval. If uncertainty is unknown, say so. A 1° orientation error alone creates roughly 1.75 km lateral error 100 km from the anchor.
6. Transform the panel boundary and each feature independently. Preserve vertex order and holes. Sample along each edge adaptively until projected curvature is below the display tolerance. Split antimeridian crossings for display and export. Mark points outside control coverage and round coordinates according to meaningful precision.

**Return contract.** Return solution ID and revision, panel identity, status, method, assumptions, evidence IDs, selected/rejected candidates and reasons, transform diagnostics, frame corners in image order, named geometries, per-feature uncertainty and actionable missing inputs. Use `needs_input`, `conflict`, `approximate` or `validated`. Require independent checks against a declared use tolerance for validated status. User acceptance and numerical quality are separate fields. Never invent precision from the number of digits returned by a geocoder.

A response with missing evidence must still be useful. For example, “I found both survey boxes and measured the scale. Click a known point on this map and its counterpart on the globe to place them.” Keep the local preview editable. Do not fly to a guessed centre or replace a rectangle with a circle.

### 3.3 Many documents as a job

`analyze_maps` is an operation of the [analysis jobs](../completed/2026-12-28-document-analysis-jobs.md), over the figures of a collection. It stays unavailable until the solver of §3 and the tables of §6 exist and pass their tests.

- **Candidates** come from the pictures of the pinned version, their captions, and their classes, such as `geographical_map`, `topographical_map` and `stratigraphic_chart`. `classify_pictures` can run first. A class only orders the work: a picture without one, or with another one, is not dropped silently.
- **Panels** are separated, and keep their native pixel coordinates. The result accounts for every candidate: map, inset, section, trace, not a map, or uncertain.
- **The same backend** as `georeference_map` does the controls, the fit, the residuals and the uncertainty. When a placement is underdetermined, the job keeps the local geometry and names the smallest missing observation. It can't invent coordinates, or accept its own approximate solution.
- **Results** go to the tables of §6: panel references, observations, proposed revisions of a fit, features and ties of sections. The receipts of the job link to their IDs. No transform goes into the description of a picture.
- **The globe doesn't change** while the job runs. Later, the user shows a reviewed result with `show_map_overlay` or `show_geological_section`.
- **The panels of one document** are steps that run at the same time, and meet once before they are saved.

## 4. Tool 2 — show_map_overlay

```json
{
  "solution":"fit-1@1",
  "features":["area1","area2","mt"],
  "footprint":true,
  "image":true,
  "alpha":0.45,
  "keep_existing":true,
  "fit_view":"features"
}
```

The example IDs stand for actual tool results. Default to vector outlines and labels. `image:true` adds the scan. Support an alternative direct WGS84 geometry argument for supplied corners, polygons or paths without a fit. Require a calibrated image mapping for the raster. A bounding box can frame the camera but cannot replace rotated geometry.

- Draw frame, survey polygons, traverse and extracted objects as pickable Cesium layers with distinct styles. A click returns label, source, coordinates and evidence. Show dashed borders and a persistent “approximate” badge for weak fits. Block unresolved or conflicting geographic overlays while keeping the local preview. Never present manual or model-suggested picks as surveyed facts.
- For an axis-aligned geographic raster, use a [single-tile imagery layer](https://cesium.com/learn/cesiumjs/ref-doc/SingleTileImageryProvider.html) with correct geographic bounds. Otherwise inverse-warp into a geographic raster or tiles first. For each destination sample invert the fitted mapping, clip to the panel mask and sample the original. Preserve transparent margins. Use bilinear sampling for imagery and nearest-neighbour for classified data. Do not stretch a scanned image over a longitude/latitude bounding rectangle.
- Provide an opacity slider from 0 (transparent) to 1 (opaque), outline and label toggles, optional exclusions for legends, visibility, reorder, remove, zoom to selection and reopen source. Preserve white geological units unless the user explicitly masks them. Updating alpha must not recompute the fit or reload the source.
- Return layer ID, displayed solution revision, selected feature IDs and bounds. Track requested, loaded and failed states separately. Extend the screen context with actual visible layer IDs, selection and camera extent so a later “what am I looking at?” reflects the renderer. Only claim successful display after acknowledgement.
- Reuse [map event handling](../../src/frontend/renderer/app.js#L344), existing Cesium entities and [picking](../../src/frontend/renderer/results.js#L294). Add a layer registry per session so an unrelated marker search or camera flight cannot silently destroy the geological layer. Cancel late responses after session changes.

## 5. Tool 3 — show_geological_section

```json
{
  "document":"11111111_v1",
  "picture":6,
  "trace":{"solution":"fit-1@1","feature":"mt","start":"SW","end":"NE"},
  "horizontal":{"ties":[{"x":85,"km":0},{"x":1001,"km":160}],"status":"proposed"},
  "vertical":{"quantity":"depth","unit":"km","positive":"down","datum":"unknown",
              "ticks":[{"y":126,"value":0},{"y":268,"value":5},{"y":382,"value":9}]},
  "mode":"line_inset",
  "vertical_exaggeration":1
}
```

The example proposes well ties for review. It deliberately leaves the vertical datum unresolved. Do not silently stretch the measured ~149 km map trace to 160 km. Display the conflict between source length, map-derived length and stationing. Permit a clearly labelled normalized fraction for visual synchronization after review, and preserve both original lengths.

### 5.1 Establish the trace

Accept a named map path, ordered WGS84 vertices, two known endpoints, or a series of geolocated wells or stations with along-line distances. Respect bends and original order. A point plus bearing and length can define a straight approximate traverse. If no trace exists, open the section in an unlocated inset and ask for the missing tie. Never drape a vertical section on the surface as a map.

Compute cumulative geodesic distance along each segment. Map section x to station distance with two known ties or an origin plus scale. Support multiple monotone piecewise-linear ties, gaps, reversed axes and partial coverage. Let the user flip direction and verify A–B or SW–NE against labels. Flag stations projected off-line and show perpendicular offsets. A profile bend must change the trace geometry while the horizontal axis remains cumulative chainage.

### 5.2 Establish vertical meaning

Calibrate y separately using two or more vertical ticks or a known origin and scale. Store sign, units, zero datum, elevation vs depth, ground surface and any variable topographic reference. Time in milliseconds or two-way travel time stays time until the user supplies a documented velocity model. Treat a stratigraphic column, well log, fence diagram and resistivity chart as distinct figure types. A well log belongs at a point unless it is linked to a traverse.

Separate **printed** vertical exaggeration from **display** exaggeration. Estimate the printed ratio as horizontal metres per pixel divided by vertical metres per pixel. Figure 6 suggests about 5×. Verify both scales before using it. Render at true physical proportions when possible and expose an independently labelled display multiplier. Readouts always give unexaggerated values.

### 5.3 Interact with the cut

- Always support `line_inset` for a located trace. Draw a pickable 2D surface line with directional endpoint labels and station markers. Clicking any segment opens the section inset at the nearest chainage. Moving on the inset moves the globe cursor and vice versa. Keep the original axes and legend visible. Provide zoom, pin, close, reverse and return to the source page.
- Enable `curtain` only for verified horizontal alignment and a vertical reference convertible to scene heights. Sample the trace and build a textured strip with horizontal texture coordinates from chainage and vertical coordinates from the depth calibration. Use additional mesh columns at bends, station ties and surface changes. Keep factual values separate from visual offsets.
- The globe can occlude a genuine subsurface curtain. Default to a synchronized local 3D inset with the trace retained on Earth. Offer a bounded cutaway or labelled lifted preview only after testing visibility and terrain interaction. Never silently position depth zero at sea level. [Cesium wall geometry](https://cesium.com/learn/cesiumjs/ref-doc/WallGraphics.html) is a starting point for simple profiles. Use a custom mesh if explicit texture coordinates or variable datums require it.
- Return trace ID, section revision, direction, calibration state, discrepancies, mode actually rendered and reasons for any fallback. Allow multiple sections on a map. One selection must not change the calibration of another.

## 6. Persistence, provenance and performance

Use the existing SQLite catalogue and the next available numbered migration. Keep DCLX immutable. No loose JSON metadata. The following logical tables describe the proposed columns. Use STRICT tables, integer ordinals and UTC times, REAL measurements with explicit units, stable IDs and composite foreign keys to the exact asset version. Keep proposal, correction, accepted revision and parent derivation distinguishable.

| Table | Principal columns |
| --- | --- |
| `figure_panels` | panel_id, asset_id, number, page, picture, caption, source_digest, width, height, orientation, panel_kind |
| `panel_vertices` | panel_id, ring_id, role, ordinal, x, y |
| `map_fits` | fit_id, revision, parent_revision, panel_id, method, crs, datum, solver_version, status, rms_m, max_m, check_count, accepted_by, created |
| `fit_parameters` | fit_id, revision, ordinal, coefficient, value, unit |
| `observations` | observation_id, fit_id, revision, kind, role, source_type, source_ref, actor, uncertainty, unit, decision, reason |
| `point_controls`, `axis_controls` | observation_id, x, y and typed ground coordinates or component, value, unit, crs |
| `scale_controls`, `direction_controls` | observation_id, x1, y1, x2, y2 and distance, unit or bearing, north_reference, correction |
| `fit_residuals` | observation_id, component, residual, unit, weight, included |
| `map_features`, `feature_vertices` | feature_id, fit_id, revision, label, kind, source_ref, status and child rows keyed by feature, ring and ordinal with x, y, lon, lat, uncertainty_m |
| `sections`, `section_ties` | section_id, revision, panel_id, trace_feature_id, direction, quantity, datum, unit, status and ordered ties with axis, pixel, value, source_ref |
| `session_layers` | session_id, layer_id, fit_id, fit_revision, section_id, section_revision, opacity, visibility, mode, exaggeration, draw_order |

- Index exact version, fit/revision, source IDs, trace membership and session draw order. Persist the selected evidence snapshot so geocoder changes or edits to a later document version cannot silently shift a saved layer. Never rewrite prior solutions. Mark dependent solutions stale when a parent is superseded. Trash disables navigation and restore requires the source digest to match.
- Record small layer events by reference through [session-recorder.js](../../src/frontend/main/session-recorder.js) and [session-restore.js](../../src/frontend/renderer/session-restore.js). Restore saved revisions without network requests. Expose a derived coordinate table for `query_tables` and GeoJSON export with attribution, ordered rings, WGS84 longitude first, provenance and quality. Preserve a separate table for along-profile measurements. Future ontology evidence references the exact document, fit, feature and revision.
- Keep source access local by default. Respect existing model vision settings. Do not embed raster bytes in transcripts or tool summaries. Bound image decode, feature counts, output size and worker memory. Use version-scoped image handles, lazy previews, paged discovery and cancellable background warps. Cache derived tiles by source digest, fit, mask and rendering profile. Keep opacity out of the cache key.
- Use NumPy for small linear systems. Evaluate pyproj for CRS and geodesics, SciPy for nonlinear fits and OpenCV for optional image proposals. Declare direct dependencies explicitly. Avoid requiring an ML stack to use manual controls. Benchmark a small scan and a large plate. Proposed targets are under 150 ms for a warm refit of 50 controls and under 100 ms for a cached selection or opacity change. Report warp latency and memory separately.

## 7. Step-by-step execution

| Step | Implementation | Exit check | Estimate |
| --- | --- | --- | --- |
| 1 | Create synthetic map and section fixtures, the typed schemas, tool contracts and pixel transforms. Verify existing DCLX picture and page access. | Native/preview/canvas round trips under 0.5 native px, including rotated and padded crops. | 1–2 days |
| 2 | Extend document discovery, select panels and build manual point, bar, arrow and vertex picking. | Select the right panel without vision and preserve edits. Wrong figure numbers cannot silently resolve. | 2–4 days |
| 3 | Implement pure solver functions, CRS conversion, rank diagnostics and `georeference_map` with manual features. | Recover synthetic corners with axes, two points and one anchor plus scale and north. Reject missing and contradictory evidence. | 3–5 days |
| 4 | Wire tool events, persistence, vector layers and `show_map_overlay`. | Reproduce Figure 1 as two estimated polygons and a trace. Open each source and restore the session offline. | 2–3 days |
| 5 | Add inverse raster warping, masks, opacity and bounded caching. | A rotated checkerboard aligns throughout its interior. Figure 7 points north correctly. No opaque margins or stale tiles. | 2–4 days |
| 6 | Add `show_geological_section` with line, inset, station ties and synchronized cursor. | Figure 6 opens from the trace. Verify forward, reversed, bent and partially calibrated sections. | 2–4 days |
| 7 | Implement calibrated 3D curtains, vertical exaggeration and safe fallback. | A synthetic depth grid and wells align at true scale and at 5×. Unknown datum or time-only data retain the inset. | 3–5 days |
| 8 | Add OCR and feature proposals, place resolution and cross-figure links. | Review detected boxes and station symbols. Reject a wrong-country match and a restaurant confused with an oil field. | 3–6 days |
| 9 | Exercise performance, session replay, exports, tool and UI documentation and end-to-end release checks. | Run backend and Node suites, strict docs and an interactive globe walkthrough. Record actual errors and unresolved assumptions. | 2–3 days |
| 10 | Add the job `analyze_maps` of §3.3 over many documents. | Reopen the exact panel evidence offline. Uncertainty and linked sections are stored. Every candidate is accounted for, also in the fixtures with a map that has only a scale and with a linked section. Nothing is placed or shown by itself. | – |

**Planning estimate 20–36 engineering days.** Steps 1–4 deliver the first useful answer to the original request. Step 6 completes the interactive line-and-inset workflow. Treat automated interpretation as an aid that can be evaluated against manual picks. Defer general 3D volume reconstruction, automatic velocity inference and arbitrary non-rigid rectification.

## 8. Release criteria

1. **Known truth.** Validate with an independently generated coordinate grid, rotated north, projected easting/northing, DMS, miles, anisotropic scan, skew and perspective. Include southern/western coordinates, the equator, high latitudes and antimeridian. Check withheld points inside and outside the control hull. Noiseless supported models should recover known points within 0.5 source pixel. Publish error in metres for noisy fixtures.
2. **Honest failure.** A single point alone, scale without direction, unknown grid zone, mixed panel scales, collinear controls, coincident endpoints or wrong-country candidate cannot produce an unqualified overlay. Show the missing constraint or contradiction and keep existing map state unchanged.
3. **Source fidelity.** Retrieve the correct picture when figure numbers and ordinals differ. Check a page-only scan, a cropped panel, missing images, two document versions and a model without vision. Display the version-specific title and source. A screenshot resized from 145 to 176 pixels per 100 km must yield equivalent ground geometry when mapped back correctly.
4. **Saudi paper walkthrough.** Ask the original question in a fresh session. Verify Figure 1 was inspected. Review the Riyadh control, bar and arrow, show both rectangles and all eight corners, compare dimensions with the text and retain discrepancies. Compare against manually picked pixels. The real paper has no independently verified corner truth in this exercise. Never use the earlier chat's circles as a baseline.
5. **Section walkthrough.** Click the traverse near both ends and a bend. Verify the inset cursor and globe point agree in both directions. Test reversed stationing, out-of-range picks, different horizontal and vertical units, topography and time sections. The 3D mode must explain any fallback and preserve the original section.
6. **Application integrity.** Reopen the session offline, hide and reorder layers, cancel a warp, switch sessions during loading, trash and restore the source and export the features. Confirm no layer, caption, control or warning leaks across sessions. Verify the chat describes what was actually rendered.

The implementation is ready when a researcher can inspect every reported corner back on the source image, correct an uncertain pick, understand how the solution moved and follow the mapped profile into the depth section without losing the source or its limitations.
