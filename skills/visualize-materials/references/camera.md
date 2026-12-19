# Camera Contract

Read this only when the default view is unsuitable or panels must be compared.

Periodic default: orthographic, along a lattice axis with a real lattice
vector vertical and a constant 2 degree yaw and pitch (`axis_tilt`). Atomaestro
scores the 12 axis and sense candidates as drawn and keeps the lowest score;
candidates within a 0.05 score margin of the best go to `c*, a*, b*, c, a, b` (`+` first). The vertical is `c` for `a`, `a*`, `b`, `b*`
and `b` for `c`, `c*`. The `--json` receipt names the view (axis, sense,
vertical, yaw, pitch) under `camera_fit.viewpoint`. Use `--camera-axis` only
when the evidence needs a different crystallographic direction: alone it is the
exact axis view with no tilt, and `--yaw`, `--pitch` and `--vertical a|b|c`
adjust it. Nonperiodic inputs use automatic
atom-content fitting without a crystallographic axis or cell; set an explicit
Cartesian direction only when it clarifies the requested feature.

Choose exactly one direction control:

- `--camera-axis a|b|c|a*|b*|c*`
- `--view-direction X Y Z`
- `--camera-position X Y Z`

Without one of these, `--view-strategy axis_search` is an opt-in free search
over axis, sense, vertical, yaw and pitch (slower, several seconds); the result
is always a nameable view recorded under `camera_fit.viewpoint`.

`--camera-up X Y Z` and `--camera-distance D` are optional. Vectors must be
finite and nonzero; distance must be positive. Reciprocal axes are for lattice
plane normals.

Comparable panels must share direction, up, projection, viewport or physical
scale, aspect ratio, and canvas. Do not independently auto-fit them.

For interactive HTML, confirm that the corner a/b/c compass changes orientation
with a camera drag. A compass frozen at its initial projection is invalid.

The static TUI `--view a|b|c` is the exact lattice axis (zero tilt) when the
input has a cell; `diagonal`, `ab`, `ac`, `bc` stay Cartesian presets. Record requested and effective direction, up, projection,
distance, and viewport.
