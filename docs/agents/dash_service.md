# Dash viewer HTTP/WebSocket service

The interactive Dash app exposes a REST + WebSocket API for driving the
running viewer programmatically — uploads, state changes, screenshots,
preset save/load.

- Base URL: `http://{host}:{port}/api/v2`
- WebSocket: `ws://{host}:{port}/api/v2/ws`

`/api/v1` is a deprecated active-scene shim for one transition release.

The development server binds loopback unless the operator sets
`ATOMAESTRO_API_TOKEN` and chooses another host. A token shorter than
32 characters is refused at startup. REST and WebSocket use the same
rule.

- No token configured: only a loopback TCP peer whose `Host` is
  `localhost` or a loopback address, and whose request carries no
  `Forwarded`, `X-Forwarded-*`, or `Via` header, is accepted. Any other
  `Host` (for example a DNS-rebound name) and any request that passed
  through a proxy is rejected with `401`.
- Token configured: every client presents it, loopback clients and the
  local browser included. A same-host reverse proxy that rewrites `Host`
  therefore cannot make outside callers look local.

A client sends `Authorization: Bearer <token>`, HTTP Basic with the
token as the password (any user name; this is what a browser prompts
for), or `X-Atomaestro-Token`. Query-string tokens are ignored.
A presented secret receives an HttpOnly `SameSite=Strict` session cookie
that is not the token itself. A browser `Origin` or `Referer` must match
this host. `POST` under `/api/` accepts `application/json`,
`multipart/form-data`, and a request with no content type and no body.
That check reads `Content-Length` and `Transfer-Encoding` only; it never
consumes the body. `text/plain` and form-urlencoded bodies are rejected
because an HTML form can send them without a preflight. `PUT`, `PATCH`,
and `DELETE` are rejected when the browser source does not match this
host, and a body-less `DELETE` stays valid. Every request body is
capped: uploads at 32 MiB plus multipart framing, any other request
(JSON API calls, other multipart posts, Dash callbacks) at 128 MiB. A
declared length over the cap is rejected before the body is read, and a
chunked body stops one byte past it. Rejected calls return `401`, `403`,
`413`, or `415` with a fixed `error` string and no credential.

The `web` extra serves the frontend from the installed wheel. Dash uses
the same versioned asset URLs and build fingerprint in a source checkout.
The browser application reads its JavaScript and CSS from the package
independently of the directory used for uploads and scene state.

## Compare and commit disorder candidates

Upload a CIF, open **Operations → Resolve disorder**, select a method and
count, and click **Resolve**. Random sampling accepts a seed. Each row
names one retained MolCrysKit candidate and gives the number of scientific
sites. Hover a row to outline its visible alternate sites on the main canvas.
A recorded status of `candidates` with an empty row list stays
`candidates`. The panel says candidates were recorded and no rows were
returned. It does not describe that result as no disorder.

Select a row to see the source revision and the candidate side by side.
The reference selector also accepts a second candidate from the same set.
Both images show unit-cell sites. The preview fits one camera to the
source sites and uses that world-space camera, target, projection and
scale for both images. **Enlarge comparison**
opens both images together. **Cancel candidates** discards the generation.
**Commit selected candidate** creates one revision and selects its scene on
the committing page. A stale parent revision is refused. Each comparison
request carries the generation it last observed. A callback that still
holds an older generation does not replace the newer ticket or release
its job, so a late poll cannot publish the superseded preview. Tickets are
kept per page and scene: another page opening the same scene, or choosing
a different candidate there, does not release or supersede this page's
preview. Generation numbers never restart, so a cleared comparison cannot
hand an old number to a new one.

Under **Current structure**, **Export CIF and provenance** downloads a ZIP
for the revision displayed in the selected scene. It contains
`structure.cif` in P1 and `provenance.json` with the scientific snapshot,
source and output fingerprints, MolCrysKit version and CIF checksum.
Committed disorder candidates also record the realization and parameters.

## Surface map

All caller traffic lands on the Flask blueprint at `/api/v2`, which
delegates to `ViewerBackend`. Mutations write through to the
`SceneStore` (per-tab `Scene` objects, persisted under `.local/`) and
arm a `pending_state` payload that the WebSocket fans out to every
connected client on its next tick. Browser-originated mutations should
prefer `/intent`, which routes through the reducer and rejects
out-of-order client sequence numbers.

```mermaid
flowchart LR
    CLIENT["HTTP / WS client<br/>(curl, Playwright, agent)"]
    CLIENT -->|REST| API["/api/v2 blueprint"]
    CLIENT <-->|WS| WS["/api/v2/ws<br/>(flask-sock)"]

    subgraph RES["Resource groups under /api/v2"]
        STATE["/state, /atom-properties, /camera, /camera/action"]
        INTENT["/intent<br/>ordered UI reducer"]
        SCENES["/scenes, /scenes/active, /scenes/{id}/duplicate"]
        STRUCT["/upload, /structures, /scene/{name}"]
        OVERLAY["/polyhedra (+ instance_overrides)<br/>/atom_groups<br/>/bond_groups<br/>/transforms<br/>(+ supercell shorthand on /state)"]
        TOPO["/topology"]
        EXPORT["/screenshot, /preview, /export, /export/cif,<br/>/preset/save, /preset/load"]
        OBS["/healthz, /perf, /perf/clear"]
    end

    API --> STATE
    API --> INTENT
    API --> SCENES
    API --> STRUCT
    API --> OVERLAY
    API --> TOPO
    API --> EXPORT
    API --> OBS

    STATE --> BACK["ViewerBackend"]
    INTENT --> BACK
    SCENES --> BACK
    STRUCT --> BACK
    OVERLAY --> BACK
    TOPO --> BACK
    EXPORT --> BACK
    OBS --> BACK
    WS --> BACK
    BACK --> STORE["SceneStore<br/>(per-tab Scene rows,<br/>.local/ persisted)"]
    BACK -. "arms" .-> PEND["pending_state queue"]
    PEND --> WS
```

The `supercell` field on `POST /state` is **not** a separate resource:
the backend rewrites it into a single `repeat` transform appended to
the active scene's `transforms` list (overwriting any previous
shorthand-issued `repeat`), so it shows up later under
`GET /transforms`. Use the shorthand for one-line "2×2×2" scripts; use
`/transforms` directly when you need to mix `repeat` with `grow_bonds`,
`slab`, etc.

## Backend lifecycle

`ViewerBackend` owns a scene-store persistence thread and asynchronous render
executors. Long-lived services keep one backend for the service lifetime.
Short-lived callers must either use it as a context manager or call its
idempotent `close()` method so pending scene state is flushed and those
background resources are released when the pools go idle. `close()` bounds
each pool join, then flushes. `workers_quiescent` is false when a worker
was still running after that bound; returning from `close` is not itself
a release of that worker. Unfinished workers are removed from CPython's
private interpreter-shutdown registries, because `Thread.daemon` cannot
be set after the thread starts and `Executor.shutdown` cannot forget a
running worker. A registry that is not present is skipped. A final flush
that cannot persist the current generation raises `SceneStorePersistError`. A mutation that lands while a
snapshot is being replaced stays dirty and is written by a later attempt
of the same flush. The lock order is `docs/reliability-worker-shutdown.md`.

```python
from mat_viewer.app.backend import ViewerBackend

with ViewerBackend(preset_path="preset.json") as backend:
    state = backend.get_state()
```

## Live update contract

The WebSocket is the push channel for an already-open page. REST
mutations do not reply with the full re-rendered figure. A committed
scene change schedules its own render on the existing worker, then the
open page receives it through the figure journal (WebSocket, or
`GET /view-updates` when the socket is down). Callers that want a PNG
can still poll `GET /screenshot?at_version=N` with the version returned
by the mutating call.

```mermaid
sequenceDiagram
    participant C as Client
    participant API as REST /api/v2
    participant B as ViewerBackend
    participant S as SceneStore
    participant W as WS /api/v2/ws

    C->>W: connect
    W-->>C: snapshot {version: N, state, structures, build_sha, asset_sha}
    C->>W: {"type":"subscribe_figure","enabled":true}

    C->>API: POST /state {"atom_scale": 1.2, "scene_id": "s2"}
    API->>B: apply patch (scene_id=s2)
    B->>S: mutate scene row, bump version → N+1
    B-->>B: mark SceneStore dirty (debounced save)
    B-->>B: schedule the complete frame on the render worker
    B-->>B: arm that scene's pending snapshot; other scenes keep theirs
    API-->>C: 200 OK

    loop WS tick
        W->>B: snapshot {version, state, structures, scene_catalog}
        W->>B: journal frames and view updates since the cursor
        W-->>C: push snapshot and journal envelopes
    end

    C->>C: apply the journal frame for the scene this page is showing
```

Notes for callers:

- A committed geometry, analysis, or other complete-frame change
  (including `atom_scale` and `display_mode`) enqueues
  `AsyncRenderWorker` at the backend write. The open page does not wait
  for Dash `update_view`. Camera, overlay, and ordinary display patches
  stay on the lightweight `view_update` envelope when the requesting
  page's mounted figure is already that scene. A page whose mounted
  figure still belongs to another scene receives the selected scene's
  complete frame instead. Flat ORTEP still rebuilds its image when the
  camera changes, because the camera basis is rasterized into that image.
  That figure's Plotly scene camera is `eye` / `center` / `up`. A stored
  `position` / `focal_point` camera is converted before the layout is
  built; the stored mapping itself is left unchanged. A zero-length look
  vector uses the existing finite eye fallback. The orbit scene background
  is transparent so its paper image stays visible; an opaque background
  covers the raster and leaves the caption.
- A broadcast write arms a poll snapshot for the scene it changed
  (REST `POST /state`, WebSocket `set_state`, and external `/intent`
  calls). Each scene keeps its own snapshot, so a write to scene B does
  not drop scene A's queued poll. The existing agent-state poll writes
  the matching page's controls from that scene's snapshot, and it also
  re-reads the selected scene when the browser's control acknowledgement
  is behind the live versions. A write to some other scene does not
  switch the selected tab. Selecting that tab later shows the committed
  state. A failed intent does not consume `client_seq`; the same sequence
  can be retried. A later sequence cannot be overwritten by an older one
  from the same client. Only an intent that names `client_id` or
  `client_seq` waits on that client's lock. An anonymous intent, which
  includes every Dash callback, takes no shared lock, so one page's drag
  does not queue behind another caller's synchronous `operate`. The
  process serves one worker. `WEB_CONCURRENCY`, `MATTERVIS_WORKERS`, or
  `GUNICORN_WORKERS` greater than 1 is refused, and so is a gunicorn
  `-w`/`--workers` count greater than 1 in `GUNICORN_CMD_ARGS` or on the
  gunicorn command line. A count of 1 is accepted.
- Scene create, rename, delete, reorder, duplicate, and undo append a
  `scene_catalog` envelope to the same journal and include
  `scene_catalog` on the WebSocket snapshot and on `GET /view-updates`.
  The page rebuilds its existing tab strip from that message. The scene
  display name comes from this catalog event; tab text is a projection. The
  selected tab stays put, except on the page that clicked Duplicate:
  that page selects the catalog `active_id` locally. `focus` stays
  false for create, rename, delete, reorder, duplicate, undo, and a
  structural supercell commit, so other open pages do not move. The
  page that clicked Commit receives
  `{operation, source_scene_id, result_scene_id, revision, generation}`
  on `operate-scene-focus` and selects `result_scene_id` once the scene
  catalog lists it. That scene list and the display names come from the
  same catalog read. The operate-status sentence is the banner; it is not
  parsed for a scene id. A refused commit sends no focus payload and
  names both revisions. `POST /scenes/active` and a
  `set_active_scene` intent set `focus: true` and move every open tab.
  Deleting the selected scene moves the page to the scene that remains
  active.
- `POST /intent` and a WebSocket `intent` message broadcast to the open
  page. The same intent types, when the Dash UI calls them in-process,
  still suppress that echo so a drag or a local style edit is not
  written back over the gesture.
- `subscribe_figure` pushes completed figure deltas as separate
  `{"type":"figure","figure_seq":...,"scene_id":...,"render_revision":...,"figure":...}`
  frames. `render_revision` is monotonic per scene and changes only when
  render-affecting state changes; clients must reject a figure whose scene or
  revision no longer matches their current state. Dash-delivered figures carry
  the same identity under `layout.meta.mattervis_render`; the browser validates
  that metadata immediately before Plotly applies a replacement so a late Dash
  response cannot overwrite a newer WebSocket figure. Figure
  delivery is asynchronous: a REST or Dash state mutation may return
  before cold topology/polyhedra overlays have been recomputed.
- `layout.meta.mattervis_render` also includes `camera_revision`, alongside
  `scene_id`, `render_revision`, and `server_started_at`. Reset/align revisions
  invalidate in-flight frames even when molecular geometry has not changed.
  Cache hits refresh both layout and scene `uirevision` through the existing
  style owner. `uirevision` includes the scene id, structure name, camera
  revision, and viewport signature, so two scenes that share a structure and
  camera do not keep one WebGL camera. Clients preserve the live camera only
  for the same scene, scene generation, server epoch, and `uirevision`
  while a gesture on that scene is still in progress. A settled drag,
  pan, or zoom leaves `camera_revision` unchanged. The published figure
  snapshot is not rewritten from that later camera.
  `camera-state-store` carries the accepted pose, `camera_revision`, and
  `scene_generation`. Every writer of that store uses `allow_duplicate`.
  Returning to the scene paints the store camera for that same revision
  and generation, not the pose baked into the last complete frame. A
  store older than the mounted revision is ignored.   A clipped or
  off-screen camera is still replaced by the scene refit before the
  store is what the canvas paints.   A pointer release that moves the
  WebGL camera without a relayout, including a pan that ends outside
  the plot, paints that accepted camera. An inside-plot release
  commits on canvas mouseup before that paint. A newer gesture or a
  different mounted scene drops it, and the paint keeps a frame that
  started during the drag from restoring the sampled eye. That
  restore is a dotted relayout and is not stored, so it cannot
  replace the refit. The pointer's own mouseup still sends the whole
  `scene.camera`. A drag whose revision lost
  to Reset or a refit is not stored, and the capture response carries
  the camera that won so the canvas paints it. A transient camera revision is read back only for that same generation and
  epoch. A width/height replot during an in-progress drag restores the live
  drag camera only when that drag's scene generation and, when both sides
  have one, server session still match the mounted figure.   A frame or
  replot that finishes during that drag puts that gesture's sampled eye
  back under the same rule. A camera relayout that arrives while the
  drag is still down samples the eye the WebGL scene is showing before
  Plotly applies that relayout, and puts that eye back before the
  relayout promise resolves. The sample is that displayed eye, so a
  layout pose from before the orbit cannot replace the drag. A mouse
  move that Plotly turns into an orbit is sampled even when it does not
  also emit a pointer move.   A figure react that started before pointer-up
  still puts that sampled eye back if it finishes after the button is up,
  unless a camera relayout has already landed after pointer-up.
  A react that starts after pointer-up does not. The sample is cleared
  when the next gesture is stamped. A newer camera revision wins over both
  the sample and a pose captured before the replot. Explicit camera revisions use
  the supplied camera and still win over that drag. A duplicate scene schedules its own complete frame.
  An in-flight build publishes only for its current scene identity; a newer
  complete-frame identity is requeued and an older one cannot roll that scene
  back.
- Camera persistence sends final poses, not drag frames. Plotly moves the
  WebGL camera locally during an orbit, pan or zoom; no request is made per
  frame. The relayout classifier in `camera_clientside.py` hands each user
  pose to `frontend/assets/camera_commit.js`, which writes
  `camera-capture-store` (and so starts `capture_camera`) only when:
  the pointer's own mouseup commit or a settled pose arrives (sent at
  once); a pose held while the button was down settles 120 ms after
  pointer-up; or a wheel burst has been quiet for 250 ms (one trailing
  commit per burst).   At most one capture request is in flight per page. A request that does
  not settle within 15 s frees that slot and is not aborted. Each pose the
  queue sends carries `commit_seq` and `commit_page`. The sequence counts
  sends for one page load. `commit_page` is `window.__mvClientId`, minted
  once per load. The server keeps the highest sequence for that page,
  scene and scene generation, and drops those records when the scene
  closes. A refresh or a second browser therefore starts at 1 and is not
  rejected. A lower sequence from the same page still cannot replace a
  pose that page already sent. Ordinary drags still do not advance
  `camera_revision`.
  Each scene keeps at most one pending pose, and a newer pose for that
  scene replaces it (dotted relayouts with the same scene, generation and
  camera revision are merged into one complete pose). Two dotted commits
  for one scene are spaced past the server's 250 ms gate.
  `forget(sceneId)` drops that scene's pending pose and the spacing record.
  Catalog eviction calls it when the scene closes. A request already in
  flight is left to finish, and its acknowledgement does not recreate the
  spacing record.
  Every pose keeps the scene, scene generation and camera revision stamped
  when it was captured; the server still compares them under the backend
  lock. Flush/discard
  policy: a pending pose is sent only to the scene it was captured on, never
  to the scene that is mounted when it leaves. Any pointerdown (a tab click,
  a toolbar button, the next drag) and page hide flush pending poses, oldest
  scene first. When the accepted camera for a scene carries a newer camera
  revision or another scene generation (Fit, Reset, projection, a refit, a
  scene reload), that scene's pending pose is dropped. A pointercancel drops
  poses taken while the button was down. An acknowledgement only frees the
  request slot; it is never queued as a pose. Flat ORTEP uses the same queue:
  its image is rebuilt once per committed pose, and the orbit anchor moves
  locally until then. `window.__mvCameraCommitDiag()` returns the in-flight
  scene, the pending poses and send/supersede/discard counts.
- The backend commit schedules ordinary complete frames through the render
  worker. The built-in Dash view reads the validated frame journal and
  requests a build only when that journal is behind the committed revision.
  `GET /view-updates` delivers the same journal when WebSocket is unavailable
  (including image-backed flat/ORTEP figures). Scene-list changes use a
  `scene_catalog` envelope on that journal. There is no new endpoint.
  Both positional Plotly calls and Dash's `react(gd, {data, layout})` use one
  serialized browser gate, deferred during interaction. The same completed
  frame arriving through both transports is applied once; rejected renders
  remain retryable. Receipt of a WS sequence is not proof of successful render.
- Scene persistence is debounced. A successful mutation updates memory
  immediately and schedules `.local/crystal_view_scenes.json` for a
  background save; explicit preset/export paths still flush before
  writing their own artifacts. On startup, and again on every drag
  capture, a camera that misses the scene or collapses it to a clipped
  speck or thin line is replaced with that scene's default camera. A
  display-scope change always installs the default, because the previous
  look-at belongs to a different frustum. The replacement keeps the
  active projection, including orthographic, and the figure camera is
  stamped with that projection when the stored camera omitted it. A drag
  that was replaced is pushed back to the browser as a camera view
  update. Reset does the same replacement. A zoom whose visible centers
  still span the viewport is left unchanged. Switching to ORTEP does not
  change display scope.
- For one-shot "wait for my change to land" scripts, the synchronous
  `GET /screenshot?at_version=N` path is simpler than running the WS;
  it blocks until the backend reaches version `N`.

## REST endpoints

- `GET /state`
  Returns the full viewer state. Add `?scene_id=...` to target a
  non-active tab. The response includes `server_started_at`; clients
  can compare this value across calls to detect that the service
  restarted and should refresh uploaded-structure / scene ids.
- `GET /healthz`
  Lightweight liveness probe for automation retry loops. Returns
  `{"ok": true, "uptime_s": ..., "server_started_at": ..., "scenes": N,
  "structures": N, "version": N, "build_sha": ..., "asset_sha": ...}`
  without building a figure. `build_sha` is frozen when the process
  first computes it. `asset_sha` is recomputed from the frontend files
  on disk. The WebSocket snapshot carries the same two fields beside
  `state`; they are not part of scene state and are not stored. The
  index page embeds them as `window.MATTERVIS_BUILD` and, when they
  differ, asks the user to restart the server and reload. Asset URLs
  include the frozen token, and the index response is
  `Cache-Control: no-store`.
- `POST /state`
  Accepts any subset of:
  `structure`, `display_mode`, `atom_scale`, `bond_radius`,
  `material`, `style`, `disorder`, `minor_opacity`, `axis_scale`,
  `fade_periodic_bonds` (`true`/`false` explicit; `null` leaves the stored
  value unchanged, and snapshots report `null` for an unset switch),
  `periodic_bond_opacity`,
  `display_options`,
  `topology_species_keys` (list of stoichiometric formulas like
  `"C8N1"`, `"ClO4"`, `"N1"`; retained for legacy state inspection,
  but named polyhedra now render from `polyhedron_specs`),
  `topology_site_index` (primary site for the histogram /
  results panel), `topology_enabled`, `topology_hull_color`,
  `transforms` (full ordered list of display derivations; see
  `transforms_api.md`),
  `overlay_overrides` (manual 2D component placement entries; paper
  anchors for fixed viewport components, world anchors plus pixel
  offsets for labels),
  `supercell` (`{a,b,c}` shorthand that gets rewritten as a single
  `repeat` transform — overwrites any existing `repeat` transform
  rather than stacking),
  `bond_groups` (full list of bond-styling overrides; see
  `bond_groups_api.md`),
  `projection` (`"perspective"` / `"orthographic"`; mirrors the
  Plotly camera's `projection.type`. Setting it via `POST /state`
  updates an existing camera without refitting or changing its eye,
  center, or up. A partial Plotly `camera` dictionary merges into the
  saved camera, including individual vector components; legacy
  position/focal cameras replace the saved representation. A nested
  `camera.projection.type` also updates the top-level projection and
  advances the camera command revision when the projection changes.
  If both spellings are supplied, a non-null top-level `projection`
  wins; invalid values retain the current projection. Use
  `POST /camera/action {"action": "projection", "type": ...}`
  for the projection command that also refits a camera missing the scene),
  `atom_property_color` (nullable public property-color spec; see
  `atom_property_coloring.md`), `fast_rendering`, `camera`, `cutoff`.
  `material` is `mesh` or
  `flat` (billboard technique, not `flat_illustration`); `style` is `ball`,
  `ball_stick`, `space_filling`, `stick`, `ortep`, `wireframe`, `vdw`, or
  `flat_illustration`. The Dash `#style-selector` and `#material-selector`
  dropdowns still list the original mesh/billboard choice and the original
  `ball`, `ball_stick`, `stick`, `ortep`, and `wireframe` styles. `disorder` is `opacity`, `dashed_bonds`,
  `outline_rings`, `color_shift`, or `none`. Fresh scenes default to
  occupancy-based disorder opacity (`disorder="opacity"`, `minor_opacity=0.35`),
  hydrogens already present in the input, the unit-cell box only in Unit cell scope of a periodic structure (`show_unit_cell` unset = automatic: the box follows the scope until the Cell boundary checkbox or an API value sets it; the checkbox works in every scope except Cluster; a `POST /api/v2/state` naming both `display_mode` and `display_options` sets it from that list), labels hidden, and
  `label_mode="unique_sites"`. A structure entry's top-level `show_hydrogen`
  starts that checkbox and wins over a conflicting style value. Style is
  used only when the entry omits the key.

  Legacy aliases that still work: `topology_fragment_type` (`"A"` /
  `"B"` / `"X"`) is translated to the matching list of species keys
  in the active scene, and `topology_show_all_sites: true` selects
  every species at once.
  `display_mode` accepts `formula_unit`, `unit_cell`, `asymmetric_unit`,
  or `cluster` (free molecular cluster — every parsed atom is drawn,
  no formula-unit trim, no periodic imaging of bonds).
- `GET /atom-properties`
  Returns bounded property descriptors for the active scene and its active
  `atom_property_color` spec. Add `?scene_id=...` for another tab. This endpoint
  is read-only; use `POST /state` to change coloring.
- `POST /intent`
  Ordered mutation reducer for browser and automation clients that want
  one canonical state-machine path. Body:
  `{"type": "...", "payload": {...}, "scene_id": "...",
  "client_id": "browser", "client_seq": 42}`. `client_seq` is optional,
  but when provided it must strictly increase per `client_id`; stale or
  replayed intents return `409`.

  Supported `type` values:
  `set_style`, `set_display_options`, `patch_state`, `set_camera`,
  `set_active_scene`, `crud_scene`, `crud_polyhedron`,
  `crud_atom_group`, `crud_bond_group`, `apply_transform`, and
  `upload_complete`. The response is
  `{"ok": true, "version": N, "state": {...}}` plus action-specific
  details such as `scene` or `removed`.

  `set_source_frame` switches a scene to another frame of a multi-frame
  input (`{"index": N}` or `{"step": ±N}`) and adds `source_frame` to the
  response. It commits through `patch_state`, so the ordering and broadcast
  rules above apply; a no-op frame request is checked and records
  `client_seq` too. A frame that finished loading after the scene was
  switched to another structure is dropped with `409`. See
  [`source_frames_api.md`](source_frames_api.md).

  A drag `set_camera` may also send `expected_scene_generation` and
  `expected_camera_revision`. When either key is present, the write
  compares both values inside the backend lock and leaves the camera
  unchanged if Reset, Fit, Align, or a newer scene generation won the
  race. Callers that omit both keys keep the previous unfenced write.
- `GET /camera`
  Returns the current Plotly camera.
- `POST /camera`
  Sets the full Plotly camera directly.
- `POST /camera/action`
  Convenience camera controls. Examples:
  `{"action": "zoom", "factor": 1.15}`,
  `{"action": "orbit", "yaw_deg": 12, "pitch_deg": -6}`,
  `{"action": "pan", "dx": 0.05, "dy": -0.03, "dz": 0.0}`,
  `{"action": "reset"}`,
  `{"action": "recommend", "strategy": "axis_search"}`,
  `{"action": "fit", "width": 939, "height": 750, "visible_height": 682}`,
  Reset restores the stored scene camera. Recommend (also the canvas
  **Recommend** button) re-runs `mat_viewer.viewpoint.recommend_view` for
  the scene (the plan of the displayed structure, so the display mode,
  hydrogen and representation count), optionally with `strategy`
  (`axis_tilt` by default, `axis_search` for the opt-in free search) and
  `tilt_weight`, and points the eye along that direction with the current
  look-at point, eye distance and projection. The scoring runs in the
  request; see [`viewpoint_api.md`](viewpoint_api.md). The response
  is the camera; `ViewerBackend.view_recommendation(scene_id)` returns the
  diagnostics. The search runs outside the backend lock. The camera is
  written only if the target scene, its `scene_generation`, the structure,
  `geometry_version`, the loaded bundle and `camera_revision` are unchanged
  since the search read them; otherwise the camera is left as it is and
  the request returns 409 with an `error` and a `hint` (in process,
  `ApiError` with `status_code == 409`).
  Fit frames the displayed target inside an 8% margin of the shorter
  side of the clear WebGL viewport. `width` and `height` are the
  canvas CSS box in pixels. `visible_height` is that box cut off where
  the status bar or the Fit button covers it. Omitted sizes use
  939×800. The same update replaces the axis ranges with the data box
  that was framed. Plotly normalizes that range onto the aspect box,
  and the default perspective view widens it so a diagonal camera does
  not clip a corner; leaving that wider range in place makes the cell
  a small fraction of the box. Perspective moves the eye along its
  current direction. Orthographic pixel size does not follow eye
  length, so Fit scales the manual scene aspect ratio and leaves the
  eye distance unchanged. Perspective uses that same aspect scale only
  when eye distance alone leaves the target smaller than the margin.
  The cell boundary selects unit-cell corners as the target, expanded by
  the cell-edge tube radius so the stroke is inside the margin. With the
  boundary off, the target is the drawn atom extent. Stick, wireframe,
  and flat-illustration drawings also include each visible bond, expanded
  by the radius that trace uses. A bond that crosses the axis box is
  clipped to that box first, because the mesh stops there and a replica
  past the box is not painted. Orthographic extent
  is the sphere's silhouette in the camera plane. Perspective extent is
  the tangent cone of that sphere, recomputed at the solved eye, so a
  close sphere is not clipped past its equator. The stored camera is
  that eye, center, and up. A position/focal pair
  is not kept beside it, and an eye present on the same dict does not
  widen the axis range. Fit pans the eye and the center together so the
  target box is centered in the clear viewport, which is shorter than
  the canvas where the status bar covers it. The uniform aspect search
  runs up to 48 so a molecule that occupies a small part of its cell
  can still reach the margin.   A Fit or Reset that sends an aspect is
  checked against that aspect, within 1% on each component, rather than
  against the canonical viewport. The canonical viewport still uses its
  8% check when the command did not send an aspect. A failed check records the live eye,
  center, ranges, and aspect before the restore status is shown.
  The first figure's camera revision is 0. A later figure whose camera
  revision is older than the Fit that is already on the canvas is not
  applied, so that first cell box cannot replace the fitted ranges.
  That comparison is the scene already painted. A complete frame for the
  selected scene still replaces a different structure when its camera
  revision is behind the pose stored for the selected scene. The stored
  pose is applied after the traces change.
  A later figure delivery rewrites the axis
  ranges from that same data box, including a cache hit, a display-option
  rebuild, and a return to the scene.   The same delivery keeps the fitted
  aspect on the layout and on the gl scene: a scene plot after the camera
  move writes that ratio, and the next figure for the scene is delivered
  with it.   A later camera delivery while that fit is active carries the
  same ratio and data box, including a relayout echo that would otherwise
  leave the previous ratio on the layout.   A scene plot that finishes
  after that delivery, including a second Fit whose data box did not
  change, still leaves this ratio on the layout.   A projection change
  disposes the gl scene and assigns a new one before that plot's last
  aspect write; the fitted ratio is applied on the replacement, so the
  previous ratio is not the value that remains.   A figure whose camera
  revision is newer than the stored fit keeps that figure's ratio
  instead of having the previous ratio stamped over it. A Fit or other
  camera command for the selected scene waits until a figure for that
  scene and generation has replaced the traces. A react that resolves
  without installing those traces does not apply the command and does
  not rewrite the canvas identity. A new generation keeps its own
  command, including camera version 0; a higher version from an older
  generation does not replace it. A later committed figure with a
  higher camera revision drops the held command. A rejected react
  leaves the command held.   A new server epoch clears it. Leaving the
  scene does not apply it; returning, once that geometry is current,
  does. A painted sample may keep the same eye, center, aspect, and
  data box while `render_revision` advances. That sample also carries
  the scene generation, the geometry version, and a digest of the
  finite coordinates on the visible traces. Those three have to match
  on both sides of the screenshot. The same camera and data box with a
  different digest is not the same geometry.   An older camera
  revision for the same scene generation and server epoch does not
  replace it. A new scene, scene generation, or server epoch starts
  its own camera clock. A state patch with a
  non-finite or non-positive aspect scale, or a fitted range that is not
  three finite non-empty intervals, does not change the stored Fit.
  Reset restores aspect scale 1 and drops that fitted box.
  `{"action": "align", "axis": "c"}`  (VESTA-style "look down lattice
  axis ``c``"; valid axes are `a`, `b`, `c`, `a*`, `b*`, `c*`),
  `{"action": "projection", "type": "orthographic"}`  (toggle the
  Plotly camera between ``perspective`` and ``orthographic``;
  mirrored onto ``state["projection"]`` so a subsequent ``GET
  /state`` echoes the choice).
  Both `align` and `projection` preserve the current zoom and the
  other half of the camera (alignment keeps projection, projection
  toggle keeps eye/center/up). Use them together to script a
  publication shot, e.g.
  `POST /camera/action {"action": "projection", "type":
  "orthographic"}` followed by `POST /camera/action {"action":
  "align", "axis": "c*"}`.
- `GET /scenes`
  Lists scene tabs and the active scene id.
- `POST /scenes`
  Creates a tab and makes it the process-wide active scene. An
  already-open page adds the tab and keeps the tab it is showing.
  Body: `{"structure": "DAP-4", "label": "view A", "state": {...}}`.
  If the requested label already exists, the server appends a numeric
  suffix and echoes `{"requested_label": "...", "label_renamed": true}`
  in the returned scene payload. Call `POST /scenes/active` to focus
  the new tab in the open page.
- `PATCH /scenes/{id}`
  Renames or patches a tab.
- `DELETE /scenes/{id}`
  Closes a tab.
- `POST /scenes/{id}/duplicate`
  Duplicates a tab.
- `POST /scenes/reorder`
  Body: `{"order": ["scene_a", "scene_b"]}`.
- `POST /scenes/close_others`
  Body: `{"keep": "scene_id"}` (optional; defaults to the active scene).
  Closes every scene except `keep` in a single call, bumping the state
  version exactly once. Returns
  `{"kept": {...scene}, "removed": [{...scene}, ...]}`. The UI surfaces
  this through the "Close others" button next to the Duplicate-tab `+`.
- `GET /scenes/active` / `POST /scenes/active`
  Reads or changes the active scene. `POST` also focuses that scene in
  an already-open page.
- `POST /upload`
  Multipart form upload with field `file`. The server reads at most
  32 MiB and returns `413` with `{"error": "upload exceeds the size limit"}`
  when the body is larger, whether the length is declared or the body is
  chunked. If background parsing fails, `GET /upload/{job_id}` reports
  `status: "error"` and `error: "upload failed: <message>"`: the first
  line of the parser message with directories removed. The exception
  class and traceback stay in the server log. The original filename is still sanitized by
  the upload store before it is written. Uploaded CIFs are recorded
  in `.local/crystal_view_uploads.json` by SHA-256 and restored on
  service restart when the on-disk file still exists. Re-uploading the
  same bytes is idempotent: the existing structure is returned with
  `existing: true` instead of creating `_2`, `_3`, ... names. In that
  case the service also makes the structure visible to the caller —
  if a scene tab already references it the active scene switches to
  that tab, otherwise a fresh scene tab is materialised. Either path
  bumps the state version, so a WebSocket subscriber or `GET /state`
  poller will see `structure` equal the uploaded name immediately
  after the response. The response includes `scene_id` for the tab
  that owns this upload. Select that id. The process-wide active scene
  can already belong to another browser. The response keeps legacy
  `atom_count` and also exposes `parsed_atom_count`,
  `displayed_atom_count`, and `asu_atom_count` so clients can
  distinguish CIF parsing from the current display slice.
- `GET /structures`
  Lists the loaded catalog and uploaded structures.
- `GET /scene/{name}`
  Returns the base scene JSON and fragment table. Add
  `?after_transforms=true` to return the current transform-applied draw
  atoms / bonds / fragment table for that structure. `summary` is the
  same disorder line as the structure-summary card for that scene. It
  names the drawn subset and, when the scene carries canonical source
  atoms, the loaded structure separately. A drawn subset with no
  disorder does not say the loaded structure is ordered. Site,
  minor-atom, and minor-bond counts use each drawing's
  `(source_site_id, image_shift, instance_kind)`. Source-site counts
  are unique `source_site_id` values on drawings whose `instance_kind`
  is `source`. A blank id is not shared with another blank id. Repeated
  labels do not merge sites. `image_shift` distinguishes drawings of one
  site. Drawing counts are instances. Any other `instance_kind` is a
  repeated visual copy and is not added as a source site. The private
  flags `_is_boundary_replica`, `_is_framework_context_replica`, and
  `_is_bonded_image_replica` remain assembly stamps. They supply
  `instance_kind` only when that field is absent. The more specific
  flag wins: framework context, then bonded image, then boundary. A
  framework copy also carries the boundary flag, so boundary is not
  read first. A display-mode rebuild writes that resolved kind onto
  the drawing and stamps unstamped home atoms as `source`. Later
  counts read `instance_kind`. The line reads
  loader disorder flags (`is_disordered`, `_is_minor`,
  `disorder_resolved`). It does not infer disorder from occupancy.
  When the scene carries `disorder_resolution.status=failure`, the line
  says disorder resolution failed and does not say the loaded structure
  is ordered. `degraded` keeps the disorder counts and appends the
  resolver detail. Bundle metadata repeats that object. The load-time
  record stays on every scene of the bundle: another display mode,
  hidden hydrogens, a bond-policy reload, transforms, and native or
  operation bundles keep it. A Resolve run is reported separately from
  `analysis_disorder_resolution` with a `Resolve:` prefix and does not
  replace the load-time record. The decision table is in
  [effects_api.md](effects_api.md#disorder-resolution-decision-table).
- `POST /topology`
  JSON body: `{"structure": "SY", "center_index": 0, "cutoff": 10.0}`.
  `center_index` is the fragment-table `index` returned by
  `GET /scene/{name}`. The call normally uses the scene's registered
  `polyhedron_specs`; for one-shot scripts you may include
  `center_species` and `ligand_species` in the body to run an
  ephemeral spec without first mutating `/polyhedra`. Add
  `level: "molecule"` (default) for packing shells between molecular
  fragments, or `level: "atom"` for element-level coordination
  polyhedra such as `{"center_species":"Cl","ligand_species":"O"}`.
  Responses include `analysis_level`; labels are echoed as
  `packing_shell_label` on molecule-level calls and
  `coordination_polyhedron_label` on atom-level calls. Invalid
  `center_index` / `cutoff` values return `400`. Analysis runs even when
  the overlay is off or a row is disabled, without changing those drawing
  settings. Missing scene preconditions such as no registered specs
  return `409` with a recovery hint rather than `null`.
- `GET /polyhedra` / `POST /polyhedra` / `PATCH /polyhedra/{id}` /
  `DELETE /polyhedra/{id}` / `POST /polyhedra/reorder`
  Per-scene named-row table for coordination polyhedra. Each row pins
  a centre species + optional ligand species + colour + enabled flag.
  See [`polyhedron_api.md`](polyhedron_api.md) for the spec shape and
  worked examples.
- `GET /atom_groups` / `POST /atom_groups` / `PATCH /atom_groups/{id}` /
  `DELETE /atom_groups/{id}` / `POST /atom_groups/reorder`
  Per-scene atom-group rules for colour / visibility / opacity /
  per-group material+style overrides. The Phase 2 replacement for
  the old binary `monochrome` flag. See
  [`atom_groups_api.md`](atom_groups_api.md). Selectors now also
  accept `labels`, `atom_indices`, `fragment_labels`, and
  `fragment_indices` (AND semantics across keys), so AI callers can
  pin a rule to a specific atom or fragment.
- `GET /bond_groups` / `POST /bond_groups` / `PATCH /bond_groups/{id}` /
  `DELETE /bond_groups/{id}` / `POST /bond_groups/reorder`
  Per-scene bond-styling rules. Selectors are `all`,
  `between_elements`, `labels` (label pairs), and `is_minor`.
  Per rule: `color`, `visible`, `opacity`, `radius_scale`. See
  [`bond_groups_api.md`](bond_groups_api.md).
- `GET /transforms` / `POST /transforms` / `PATCH /transforms/{id}` /
  `DELETE /transforms/{id}` / `POST /transforms/reorder`
  Ordered list of display derivations applied before rendering:
  `repeat` (periodic copies), `grow_radius`, `grow_bonds`,
  `complete_fragment`, `complete_polyhedron`, `by_symmetry`, `slab`.
  See [`transforms_api.md`](transforms_api.md). The simplest case
  ("just give me a 2×2×2 view") can use the `supercell` shorthand on
  `POST /state` instead.
- `GET /overlay_overrides` / `POST /overlay_overrides` /
  `PATCH /overlay_overrides/{id}` / `DELETE /overlay_overrides/{id}` /
  `POST /overlay_overrides/reorder`
  Manual placement rules for 2D overlays. Paper-anchored entries
  (`{"kind": "compass", "anchor": "paper", "paper_xy": [0.85, 0.85]}`)
  stay fixed on the viewport. World-anchored entries
  (`{"kind": "atom_label", "anchor": "world", "target_id": "Pb1",
  "pixel_offset": [10, -15]}`) follow the target through camera
  reprojection while preserving the user's pixel drag.
- `POST /polyhedra/{id}/instance_overrides/{fragment_label}`
  Body: `{"color": "#hex", "visible": true|false}`. Pins a single
  matched polyhedron (e.g. one specific Pb cluster) to a different
  colour or hides it without affecting the rest of the spec's tiling.
- `DELETE /polyhedra/{id}/instance_overrides/{fragment_label}`
  Removes a per-instance override and returns that polyhedron to the
  spec defaults. Both endpoints are documented in
  [`polyhedron_api.md`](polyhedron_api.md).
- `POST /preview`, `GET /preview/image/<ticket>`, `GET /preview/activate/<ticket>`
  Cached CPU or GPU raster for a structure the host supplies in the
  body (`scene`, `cif`, or `xyz`), plus one Plotly document for that
  same plan. This is not the open-tab screenshot and not the Matplotlib
  exporter. Request fields, the camera convention, and the cache key are
  in [`preview_api.md`](preview_api.md).
- `GET /screenshot`
  Returns a PNG snapshot of the current Plotly view. Query parameters:
  `scene_id`, `width`, `height`, `scale`, `fast=true`, `at_version`,
  and `timeout`. Use the state `version` returned by mutating calls as
  `at_version=N` to block until the screenshot sees that state (or
  returns 504 after `timeout` seconds). `fast=true` uses the flat
  renderer path for low-latency thumbnails. This endpoint requires both the
  Web service and Plotly static export; preflight with
  `mat-vis capabilities --require web-screenshot --json`. Plotly/Kaleido
  failures return HTTP 503 with
  `{"error": "...", "type": "...", "hint": "..."}`. No placeholder PNG or
  alternate renderer is substituted.
- `POST /preset/save`
  Optional JSON body: `{"path": "custom_preset.json"}`. Presets saved
  through v2 use schema `version: 2` and include a `scenes` array plus
  `order` / `active_id`, so scene tabs, cameras, atom groups, bond
  groups, polyhedron specs, and transforms round-trip together. The
  legacy `structures` block is still written for v1-style callers.
  Paths are jailed under `.local/` by default. A body or query field
  named `allow_external` is ignored. The only way to write outside that
  directory is to start the process with `mat-vis serve
  --allow-external-presets` or `ATOMAESTRO_ALLOW_EXTERNAL_PRESETS=1`.
  The preset path given at startup stays writable, and a later save uses
  the same check as the load that selected it. A relative startup path
  such as `--preset my.json` is resolved against the directory the server
  was started from, so saving writes that same file. A relative `path`
  in a request body still lands under `.local/`.
- `POST /preset/load`
  JSON body: `{"path": "custom_preset.json"}`. `version: 2` presets
  rebuild scene tabs; older presets continue to load via the legacy
  per-structure style path. The same server-owned `.local/` boundary
  applies. A rejected path does not replace the preset used by a later
  save.
- `POST /export`
  Triggers the vendored `mat_viewer.static_publication.plot_crystal` exporter
  with the current preset.
- `GET` or `POST /export/cif`
  Downloads the active scene's loaded source structure as a CIF attachment.
  Pass `scene_id` as a query parameter (or in a POST JSON body) to export a
  specific scene. Add `?json=1` when a JSON envelope is preferred; it contains
  `filename`, `structure`, `scene_id`, and the CIF `content`. Display scope and
  view transforms are presentation state and do not change the source crystal
  serialized by this endpoint. The `/api/v1/export/cif` compatibility route
  has the same behavior.
- `GET /perf?since=N&limit=M`
  Tail of the in-process perf-event ring buffer. Returns
  `{"events": [...], "latest_seq": N, "log_path": "/tmp/cv-perf.log"}`.
  Each event is `{"seq", "ts", "iso", "kind", "label", "ms", "info"}`.
  `kind` is `cb` (Dash callback), `http` (REST handler), or `event`
  (sub-block of a longer operation, e.g. `loader:parse_asu` inside
  `upload:build_loaded_crystal`). Use `since=` to poll incrementally;
  the buffer keeps the last 1000 events. The full append-only log is
  also written to disk at `log_path` (override with the `CV_PERF_LOG`
  env var on the server). The Dash UI surfaces this as the bottom-right
  "Server log" panel; agents can use the endpoint directly to spot
  slow callbacks or expensive uploads without screen-scraping.
- `POST /perf/clear`
  Empties the in-memory ring buffer (the on-disk log is left alone).

## Error Responses

REST endpoints return JSON error bodies whenever possible:

```json
{"error": "human-readable message", "type": "ValueError", "hint": "optional recovery hint"}
```

Use status codes to distinguish caller mistakes from service state:
`400` for malformed payloads, `401` when a client has not authenticated
(any client once a token is configured; otherwise a non-loopback peer, a
non-loopback `Host`, or a proxied request), `403` for a cross-origin
browser request, `404` for unknown ids, `409` for missing scene
preconditions, `413` for an upload over 32 MiB or any other body over
128 MiB, `415` for a `POST /api/` body that is `text/plain`,
form-urlencoded, or untyped and non-empty, `503` for temporary
renderer/export failures, and `500` for
unexpected server errors. Layout generation failures return a fixed
summary. A background upload failure returns `upload failed: <message>`
with directories removed. The traceback and exception class stay in the
server log and are not written into the page or the perf event.

## Local Proxy Note

On workstations with `HTTP_PROXY` / `HTTPS_PROXY` set, loopback calls
may accidentally route through the proxy. Use `curl --noproxy '*'` or
configure Python `requests` with `session.trust_env = False` (or
`proxies={"http": None, "https": None}`) when calling
`http://127.0.0.1:<port>/api/v2`.

A request that reaches the server through a proxy carries `Forwarded`,
`X-Forwarded-*`, or `Via` and never gets the token-less loopback path.
Put a reverse proxy in front of the viewer only with
`ATOMAESTRO_API_TOKEN` set, and have clients present the token.

## Dash version

The web extra requires `plotly>=5,<8` and Dash `>=2.18.2,<4.6`. Exact
versions live only in `requirements/ci-constraints.txt`. Scene selection
is always `scene-tabs`. Dash 4.0.0 is the first stable release that
accepts a component as `dcc.Tab.label`. On that release and later, inside
the declared range, the per-tab close control is inside that label
(`scene-tab-label-{id}` and `scene-tab-close-{id}`). On Dash 2.18.2
through 3.x the label is the scene name string, and the same close
control is a child of `scene-tab-close-row`. The scene catalog message
is the only label source (`MatterVisSceneLabels`). HTML projections
carry `data-scene-id` and `data-display-name` on the component label or
the close-row span. `dcc.Tab` is not given those attributes, and the
adapter does not extend its private wildcard list. Tab text is not read
back as the scene name. Passing a component label to Dash 2.18.2
through 3.x raises `TypeError` while the layout is built and the page
falls back to the error screen.

Returning to a tab restores that scene's stored camera and its
`camera_revision`. A browser orbit, pan or zoom (a fenced `set_camera`
commit) persisted under the display scope the scene still shows (display
mode, cell box on or off, transforms) is kept even when it leaves a
unit-cell corner outside the frustum; a projection switch keeps that
status. The tab return refits a camera that no longer shows the scene, and
refits on a clipped cell box a camera that was not accepted for this scope:
one written under another scope (for example a formula-unit camera left in
front of a unit cell by an API scope change), or one set through
`POST /api/v2/camera`, a preset, Reset, Fit or a refit. Reset, Fit and
Recommend remain the explicit ways to replace a stored pose.

A sidebar edit that arrives after `scene-tabs` has selected another scene,
but before that scene's controls are recorded as filled, is not stored.
The tab callback records the filled scene before it refits the camera, so a
click after that record is an ordinary capture. A scene-tab control sync
that lands after a later edit is dropped; the tab's own sync still applies
while its epoch is current. A complete frame for the newly selected scene
stays parked until that control stamp names the scene, including when an
optimistic tab intent already matches the frame, so the canvas the
page treats as current already has that scene's sidebar. A programmatic
selection records that scene on the poll fence without opening a new
interaction epoch, and a state poll whose snapshot names another scene
is dropped. A tab value the server writes (closing the active tab, an
agent or extension focus) is recorded the same way, from the response
that writes it and from the scene-tab sync request that follows, so later
polls for that scene still apply. A poll is compared with the tab value
its own request carried. A poll the page drops leaves the control stamp
where it was, so the next poll re-reads the selected scene from live
state instead of losing the snapshot the server already took. The selection dock reserves its gutter when the column width actually changes. A hit paints its outline on the viewport the pointer sampled, without waiting for a width/height relayout when that column is already the right width. An open or close still refits the canvas. The outline is painted first and re-projected after the relayout settles. Escape and an empty-space clear drop the plot selection traces immediately, and the server clear is written only after that close relayout has settled, so the next pick uses the settled viewport.

## Stable UI element IDs

Use these when scripting through Selenium / Playwright / Dash testing
hooks rather than the REST surface. These IDs are scraped by external
automation; renaming any of them is a public-API break.

```mermaid
flowchart LR
    subgraph TABS["Scene tabs"]
        T1["scene-tabs"]
        T2["scene-tab-{id}"]
        T3["scene-tab-close-{id}"]
        T4["scene-new-tab-btn"]
        T5["scene-tab-rename-input"]
    end
    subgraph INPUTS["Display + render controls"]
        I1["display-mode-selector"]
        I2["material-selector"]
        I3["style-selector"]
        I4["disorder-selector"]
        I5["atom-scale-slider / bond-radius-slider"]
    end
    subgraph EDITORS["Per-scene editors (pattern-matched rows)"]
        E1["polyhedra-add-btn<br/>polyhedra-rows-container"]
        E2["atom-groups-add-btn<br/>atom-groups-rows-container"]
        E3["bond-groups-add-btn<br/>bond-groups-rows-container"]
        E4["transforms-add-btn<br/>transforms-rows-container"]
    end
    subgraph VIEW["View tools + outputs"]
        V1["view-align-{a,b,c,astar,bstar,cstar}<br/>view-reset"]
        V2["view-projection"]
        V3["crystal-graph"]
        V4["topology-histogram / topology-results"]
        V5["save-preset-btn / export-btn"]
        V6["export-cif-btn / cif-download"]
    end
```

The full list (authoritative; the diagram only groups them):

- `scene-tabs`: scene tab row
- `scene-tab-{id}`: individual scene tab
- `scene-tab-close-{id}`: per-tab close button. Inside the tab label when Dash accepts a component label; otherwise in `scene-tab-close-row`
- `scene-new-tab-btn`: duplicate/new scene button
- `scene-tab-rename-input`: active scene rename input
- `scene-cif-upload`: upload zone
- `status-banner`: shared status line below the upload zone. At startup
  it names the preset by file name only (`Preset: preset.json`). A save
  reports `Saved preset: preset.json`. The full path is in
  `preset-file-details`. Each new status message restarts the five-second
  dismissal timer, including repeated warnings with identical text.
  Flat ORTEP exports a PDF. If a site lacks the displacement data required
  by the selected policy, the banner reports the error and no file downloads.
- `display-options`: labels / axes / minor-only / wireframe checklist
- `display-mode-selector`: `formula_unit`, `unit_cell`,
  `asymmetric_unit`, `cluster`
- `material-selector`: `mesh`, `flat`
- `style-selector`: `ball`, `ball_stick`, `stick`, `ortep`,
  `wireframe`
- `disorder-selector`: `opacity`, `dashed_bonds`, `outline_rings`,
  `color_shift`, `none`
- `atom-scale-slider`
- `bond-radius-slider`
- `minor-opacity-slider`
- `fade-periodic-bonds`: checklist; `on` draws display-only outward
  periodic bond extensions that fade along the bond. The drawn bond core
  is unchanged. The checkbox shows the resolved value for the active
  scene. Scene state `fade_periodic_bonds` is tri-state: `null` (unset,
  the default) or an explicit `true`/`false`. Unset resolves with
  `render.periodic_fade.resolve_periodic_fade`: on, except off for a
  strict cell (Unit cell with `wrap_into_cell`, which builds the scene
  without boundary replicas). Clicking the checkbox stores an explicit
  value; editing any other control keeps the stored value, unset
  included. **Display defaults** returns it to unset. When an edit leaves
  an unset switch off because the scene is a strict cell that would draw
  stubs, the status banner shows `Warning: periodic bond fade is off by
  default for a strict cell (boundary replicas disabled): ...`.
- `periodic-bond-opacity`: slider from 0 to 1, the outer-tip opacity
  as a fraction of the extension's core-side opacity. Default 0. Disabled
  while the resolved fade is off. The stored tip opacity is kept
  when fade is turned off. A value outside `[0, 1]` is rejected.
- `axis-scale-slider`
- `topology-site-index`
- `topology-toggle` (single "Show polyhedra overlay" checkbox; the
  legacy `topology-species` checklist + `topology-hull-color` picker
  were removed in favour of the named-polyhedra table — see
  `polyhedron_api.md`)
- `polyhedra-add-btn`, `polyhedra-rows-container` (Phase 1 named
  polyhedra editor; per-row inputs are pattern-matched, see
  `polyhedron_api.md` for the `{type, spec_id}` shape)
- `atom-groups-add-btn`, `atom-groups-rows-container`,
  `atom-groups-preset-mono`, `atom-groups-clear-btn` (Phase 2 atom
  groups editor; per-row inputs are pattern-matched, see
  `atom_groups_api.md` for the `{type, group_id}` shape). Choosing
  "by element" before any symbol is picked stores `{"elements": []}`
  and keeps the element picker visible. That empty list is the saved
  match-nothing rule. It is not dropped on save and it is not
  `{"all": true}`.
- `bond-groups-add-btn`, `bond-groups-rows-container` (Phase 4 bond
  groups editor; per-row inputs are pattern-matched with
  `{type, group_id}` shape, see `bond_groups_api.md`). Choosing
  "between elements" before any endpoint is picked stores
  `{"between_elements": []}` and keeps the endpoint picker visible.
  That empty list is the saved match-nothing rule. It is not dropped
  on save and it is not `{"all": true}`.
- `transforms-add-btn`, `transforms-rows-container`,
  `transforms-kind-select` (Phase 4 transforms editor; per-row
  inputs are pattern-matched with `{type, transform_id}` shape, see
  `transforms_api.md`)
- `view-align-{a,b,c,astar,bstar,cstar}` and `view-reset` (Phase 4
  view tools — VESTA-style axis alignment buttons; clicking them
  fires the matching `POST /camera/action {"action": "align",
  "axis": ...}` on the backend)
- `view-projection` (Phase 4 view tools — `dcc.RadioItems` with
  values `perspective` / `orthographic`; mirrors
  `state["projection"]` and the camera's `projection.type` in both
  directions). A primary press on a different enabled radio reserves
  `view-projection-ticket` at pointerdown. A cancelled press or a
  release without a change lets the next scene refresh its projection.
  A change keeps the ticket until its request settles.
  An older ticket cannot overwrite a newer projection for that scene.
  The server orders tickets on `(client_id, scene_id, scene_generation)`,
  where `scene_id` is the selected tab. The click carries the canvas
  scene's id and generation. Generations come from one process-wide
  counter and compare only within one scene, so a click made while the
  canvas still shows the previous tab is keyed by the selected scene's
  current generation and is applied. A click from the same scene at a
  different generation (closed and reopened under the same id) is
  refused, as is a ticket lower than one already accepted on that key. A
  reload or a new tab has a new `client_id` and starts its own count.
- `crystal-graph`
- `topology-histogram`
- `topology-results`
- `structure-summary`: disorder line for the display scope currently
  drawn. See `GET /scene/{name}` for the same `summary` contract,
  including the split between the drawn subset and the loaded
  structure and the exclusion of visual copies from source-site counts.
  Those counts use `(source_site_id, image_shift, instance_kind)`. The
  private replica flags remain assembly stamps and are not a second
  provenance standard.
  A display-scope change updates this card from the scene being drawn.
  It does not wait for the Plotly frame.
- `atom-list`: short sample of the displayed atoms in the Analysis pane.
  When the sample's scene contains visual copies, the list says how
  many displayed atoms are repeated drawings rather than extra source
  sites.
- `mv-status-bar`, `mv-status-structure`, `mv-status-scope`,
  `mv-status-counts`, `mv-status-notice`, `mv-status-busy`: canvas status bar and the
  working/rendering indicator. Counts follow the scene drawn for the
  current display mode and transforms. Counts use
  `(source_site_id, image_shift, instance_kind)`. When that scene
  repeats visual copies of source sites, the count separates source
  sites from those copies. The private replica flags remain assembly
  stamps and are not a second provenance standard. A rename refreshes
  `mv-status-structure` from the live scene in the same round as the tab
  strip (`scene-event-store`), without waiting for another
  `agent-state-store` write or a scene switch. The sidebar
  `#upload-status` line (`Loaded: …`) takes the scene display name from
  the catalog event, including a same-scene rename; tab text is a projection.
- `perf-log-level`: server-log level filter (`debug` shows all,
  `info` hides fast callbacks, `warn` and `error` are stricter)
- `save-preset-btn`
- `preset-file-details`, `preset-file-path`: a closed `<details>` block
  below the Save Preset and export buttons that holds the full preset
  file path. The path is not shown in the normal workflow, so
  screenshots and screen sharing do not show local directory names. The
  block is display only; preset load and save use the same file.
- `export-btn`
- `export-cif-btn` and `cif-download`
- `source-frame-panel`, `source-frame-slider`, `source-frame-input`,
  `source-frame-play`, `source-frame-status`: source-frame selector for a
  multi-frame input, hidden for single-frame sources. See
  [`source_frames_api.md`](source_frames_api.md) for the full list.

## Suggested automation pattern

1. `POST /upload` with a CIF file.
2. `GET /scenes` to discover the uploaded scene tab id.
3. `POST /state?scene_id=...` to set render/display controls without
   disturbing the user's active tab.
4. `POST /topology?scene_id=...` with a chosen `center_index`.
5. `POST /camera/action?scene_id=...` to zoom/orbit/pan if needed.
6. `GET /screenshot?scene_id=...` to capture that scene.
7. `POST /preset/save` if the tuned state should be persisted.

## Right-click / picking layer

The `crystal-graph` figure includes `Scatter3d` pick traces overlaid on
atoms, polyhedra, and bond midpoints. Each marker carries a `customdata`
array whose first element is a kind tag. Atom meshes are opaque, so a
marker at the atom centre is behind the mesh and Plotly's hover event
does not fire. The page therefore projects the same rectangle through
`POST /selection/by_box` with `commit: false` for the tooltip, and
commits the selection on left click:

| `customdata[0]` | Following fields |
|---|---|
| `"atom"` | `[atom_index, label, element, is_minor, fragment_label, part]` |
| `"polyhedron"` | `[spec_id, fragment_label, is_anchor]` |
| `"bond"` | `[[label_i, label_j], [elem_i, elem_j], is_minor]` |

Promoting an ad-hoc click to a persistent rule is a one-shot REST
call:

- atom → `POST /atom_groups` with `selector={"labels": [label]}` or
  `selector={"atom_indices": [atom_index]}`.
- polyhedron → `POST /polyhedra/{spec_id}/instance_overrides/{fragment_label}`.
- bond → `POST /bond_groups` with
  `selector={"labels": [[label_i, label_j]]}` or
  `selector={"between_elements": [elem_i, elem_j]}`.

## WebSocket messages

`/api/v1/ws` and `/api/v2/ws` use the same authentication and origin
decision as REST. A rejected handshake receives an HTTP `401` or `403`
response with the fixed `error` summary before the upgrade, so no socket
opens and no state snapshot is sent. The socket handler repeats the
decision; it sends `{"error": "<fixed summary>"}` and closes only when it
runs on a server where that request boundary was not installed.

- Server → client:
  `{"version": <int>, "state": {...}, "structures": [...]}`
  whenever state or structure inventory changes.
- Client → server:
  `{"type": "set_state", "payload": {...}}`

  Optional `"scene_id"` may be sent at the envelope level OR inside
  the inner `"payload"` to target a specific scene without disturbing
  the user's active tab. When omitted the patch lands on the active
  scene (legacy behaviour).

  ```json
  {"type": "set_state", "scene_id": "scene-2", "payload": {"atom_scale": 1.2}}
  ```

## Local data

- The wheel includes `mat_viewer/distribution/data/synthetic_nacl.cif`
  (catalog key `synthetic-nacl`). `scripts/data/DAP-4.cif` is a checkout
  catalog entry and is not in the wheel.
- A checkout keeps presets and scene files under the repository
  `.local/`. An installed wheel writes that same `.local/` directory
  under the platform user data directory. See
  [user state](../architecture/user-state.md).
- Optional local catalog files can be provided via
  `catalog.local.json` or `.local/catalog.local.json`.
