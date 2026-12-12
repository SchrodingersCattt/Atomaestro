# Source frames in the running viewer

A multi-frame input holds several stored structures: XYZ/extxyz and ASE
`.traj` trajectories, LAMMPS text dumps, and Mercury `.mryx` documents. The
Dash viewer shows one **source frame** of that input per scene and can
switch the scene to another one. A source frame is a stored structure of
the file. It is not a Plotly animation frame and not a camera frame.

## Opening a multi-frame input

- `mat-vis serve --input FILE [--frame N]` opens source index `N`
  (default `0`, negative values count from the end). The other frames are
  selectable in the same scene.
- A `.mryx` uploaded in the browser opens its first stored structure. The
  other stored structures are selectable while the uploaded file exists.
- Browser upload of trajectory files (extxyz, `.traj`, LAMMPS dumps) is not
  supported yet; use `--input`.

Indices are 0-based source indices, the same numbers `--frame` and the
loader APIs use.

## Sidebar panel

The panel sits under the structure summary and is shown only when the
scene's source has more than one frame.

- **Trajectory frame**: a slider and an index input select a frame. Play
  steps forward on a fixed 500 ms tick (up to 2 frames/s). It asks for the
  next frame only after the previous request was committed and the canvas
  shows that frame (or after a 15 s wait), so a slow load or render lowers
  the rate instead of queueing work. Playback stops at the last frame; Play
  there starts again at index 0. A manual pick pauses playback, and a tab
  change or a failed load stops it. Playback never writes the camera.
- **Stored structure** (Mercury): the same selector without Play. The
  structures are document entries in document order, not a time series.
- The status line names the index and the frame count. A time is shown
  only when the frame itself records `time_fs`, `time_ps` or `time_ns`.
  A LAMMPS dump shows its `timestep` as a step count. Otherwise the line
  says that no time is recorded; no femtoseconds are derived from the index.

## What a frame change keeps

The scene points at the selected frame's structure through one ordinary
state commit, so the existing render worker, caches and figure journal see a
structure change. `geometry_version` advances and a complete figure is
scheduled; `camera_revision` does not change.

Kept: the camera (when the scene stores none, the camera it was drawn with
is stored so the view does not jump), projection, display scope, material,
style, sizes, display options, transforms, atom and bond groups, the
property-colouring spec, polyhedron rows and the analysis cutoff.

Rebuilt or reset from the new frame: atoms, bonds, fragments and the
structure summary; the selection; paint overrides on atoms and bonds; the
analysed fragment; BFDH results; disorder replicas; vector overlays; manual
overlay placements. Frames of a Mercury document may have different atom
counts, which is why frame-bound selections are never carried over. Axis
ranges are fitted to each frame unless the scene stores Fit ranges. An
auto property-colour range is taken from the frame shown.

Switching frames closes the selection inspector and removes the previous
outline, even when the next structure reuses the atom ID. Scrubbing back
starts with an empty selection. Other scenes keep their selections. The
browser uses the figure's `target_revision` to scope pending picks and
gesture timestamps to the displayed targets.

## REST and WebSocket

Frame changes use the existing intent route; there is no separate endpoint.

```json
POST /api/v2/intent
{"type": "set_source_frame", "scene_id": "scene-1", "payload": {"index": 3}}
```

`payload` takes exactly one of `index` (absolute; negative counts from the
end) or `step` (relative; a step past either end is an error). `{"step": 0}`
or the index already shown returns the current frame without a write.
`base_version`, `client_id` and `client_seq` behave as for every other
intent, the no-op included: a stale `base_version` or a replayed or older
`client_seq` is refused, and an accepted no-op records its `client_seq`.
The write is broadcast to open pages through the state poll. The same
envelope works as a WebSocket `intent` message.

The response is the usual intent result plus `source_frame`:

```json
{"ok": true, "type": "set_source_frame", "operation": "set_source_frame",
 "invalidations": ["camera_layout", "figure_body", "scene_geometry", "side_panel", "topology_geometry"],
 "version": 42, "state": {"...": "..."},
 "source_frame": {"scene_id": "scene-1", "structure": "dimer~frame3", "index": 3, "count": 6,
                  "kind": "trajectory", "input_format": "extxyz",
                  "time": {"value": 7.5, "unit": "fs", "label": "t = 7.5 fs", "source": "frame_info.time_fs"},
                  "step": null}}
```

`kind` is `trajectory` or `document` (Mercury). `structure` is an internal
structure name; select frames by index. Errors: `400` for an index that is
out of range or not an integer, both or neither of `index`/`step`, or a
single-frame source; `404` for an unknown scene; `409` for a stale
`base_version` or `client_seq`, and `409` when the scene was switched to
another structure (or removed and recreated) while the frame was loading.
In that last case the loaded frame is dropped, nothing is committed and
`client_seq` is not consumed; read `source_frame` again and resend.

## Python

```python
info = backend.source_frame_info(scene_id)        # None for a single-frame source
state = backend.set_source_frame(3, scene_id=scene_id)
state = backend.set_source_frame(step=-1, scene_id=scene_id)
```

`set_source_frame(index=None, *, step=None, scene_id=None, broadcast=True)`
returns the committed scene state; selecting the frame already shown is a
no-op. It raises `mat_viewer.app.backend_frames.StaleSourceFrame` (an
`ApiError` with status 409) when the scene changed while the frame was
loading. `register_source_frames(bundle, loaded, *, type_map=None,
cache_limit=4)` makes the frames of a `StructureInput` selectable in the
scenes of the bundle it produced; `create_app(input_path=...)` calls it.

## Loading and memory

Only the requested frame is canonicalised and kept. Text trajectories are
read sequentially up to that frame and the reader stops there; earlier
frames are discarded as they are read. Mercury documents are parsed whole by
MolCrysKit on each load (see [`../mryx.md`](../mryx.md)). Each source keeps
the four most recently shown frames, the frame it was opened with, and any
frame an open scene shows; other frames are dropped with their render
caches and are parsed again when selected. The frame is parsed on the
request thread of the Dash callback or REST call, outside the backend lock;
figure assembly stays on the render worker. The commit takes the backend
lock and first checks that the scene still shows the structure, bundle and
source it showed when the request was resolved, with the same scene
generation. An intent that names `client_id` or `client_seq` holds that
client's intent lock for the whole request and takes the backend lock
second, the same order as every other intent.

Frame selections are not restored after a restart: reopening the input
starts at its `--frame`, and a persisted scene that showed another frame is
dropped like any scene whose structure is no longer loaded. The terminal
viewer selects one frame with `--frame` and has no frame stepping yet.

## Stable UI element IDs

`source-frame-panel`, `source-frame-title`, `source-frame-play`,
`source-frame-play-row`, `source-frame-input`, `source-frame-slider`,
`source-frame-status`, `source-frame-error`; the stores
`source-frame-store`, `source-frame-request`, `source-frame-ack`; and the
playback tick `source-frame-timer`.
