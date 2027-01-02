# Scene delivery races

Scene, camera, and figure publication are per scene. A packet for scene A
must not change scene B, and a stale revision must not replace a newer one.

## Publication contract

- A committed change schedules a complete frame only when that change needs
  one. Camera, overlay, and ordinary display patches stay on the view-update
  journal. Duplicating a scene is a complete frame for the copy: the catalog
  can rename the tab before the canvas title exists, and the title arrives
  only with the figure.
- A committed complete frame whose scene, generation, and revision are
  current is applied whether or not it contains atom coordinates. An empty
  scene, deletion of the last atom, hiding every atom, a publication image,
  a cell, and an overlay are final intents. Hiding atoms omits their traces.
  A selection trace may have an empty `x`, and a formula-unit scene may have
  no cell mesh. None of those shapes means the frame is missing. Trace count
  and non-empty coordinates are not the version check.
- `layout.meta.mattervis_pending` is a loading placeholder. It is not a
  committed empty scene. It does not replace a picture already committed for
  the selected scene, and it does not drop a queued committed frame. The
  status line may show atom and bond counts before the first frame for that
  scene is mounted; that interval is loading, and it ends when the committed
  frame is applied.
- A full figure with no scene identity and no traces does not replace a
  canvas that already belongs to a scene. That payload is not a committed
  empty scene. A full figure with no scene identity is also dropped when the
  selected scene is no longer the scene on the canvas.
- Before `Plotly.react` is issued, a frame whose scene, generation, or
  revision is no longer current is not issued. A call that has already been
  issued is not cancelled and can still write. A newer committed frame
  queued behind it is applied after that write, and that newer frame is the
  picture that remains, including when it has no traces.
- The browser's delivered-frame identity is the server session, scene id,
  scene generation, render revision, camera revision, and `uirevision`.
  `uirevision` itself is scene id, structure name, camera revision, and
  viewport signature. Closing a scene and undoing that close keeps the scene
  id, sets the render revision back to zero, and assigns a new generation.
  The next geometry or display change can make the render revision 1 again,
  and the camera revision and `uirevision` can match the pre-close frame.
  That restored frame is still delivered, empty or not. A repeated identity
  that also repeats the generation is the duplicate that is not rebuilt.
- A complete frame that has not started is dropped when a newer committed
  frame for the same scene is queued. Newer is a higher scene generation, or
  the same generation and a higher render revision, or the same generation
  and revision and a higher camera revision. An empty payload does not lose
  that comparison to an older payload that still has coordinates.
- Worker identity is `(scene_generation, render_revision, camera_revision)`.
  The finished build is published when that identity is still current. A
  strictly newer identity is requeued when the transition still needs a
  complete frame, or when only the camera revision advanced. Display and
  overlay edits bump `render_revision` and are not requeued. An older
  identity is dropped.
- `broadcast_figure` ignores a body whose scene cache key or render revision
  is no longer current. `latest_figure_broadcast` does not return that body.
- The journal keeps at most 32 envelopes and at most 64 MiB of figure
  bodies. A body larger than that budget is not retained. The broadcast
  that just built it still returns the body to that caller. A later
  subscriber does not receive the omitted body from the journal;
  `ensure_scene_figure` rebuilds it. When several bodies that do fit
  exceed 64 MiB, the older figure bodies are dropped first. Closing a
  scene drops its journaled figures.
- The browser keeps the last complete-frame decisions on the existing
  `.js-plotly-plot` inside `#crystal-graph`: the property `__mvFrameWitness`
  and the attribute `data-mv-frame-witness`. `frame_witness.js` owns that
  record. `MatterVisFrameWitness.enable(false)` stops it. It is not a
  selection store. Both the property and the attribute are the same JSON
  array.
  Each record names the decision (`applied`, `stale-before-queue`,
  `stale-at-delivery`, `already-showing`, or `untyped-other-scene`), the
  scene, generation, render revision, camera revision, `uirevision`, the
  incoming and already-mounted trace and coordinate counts, and the camera.
  Coordinate counts use the length of `x`, including typed arrays. The
  record is written with `setAttribute` on that existing node. It does not
  create an element and does not add a child under `viewer-root`, so the
  child-list observer does not schedule `rebindAll` or flush a parked scene
  frame. The record does not choose whether a frame is painted, and it does
  not describe a session that ran before this record existed. Expanding the
  attribute or the property in the page inspector shows the JSON. It is not
  a server state and it is not the live WebGL pixels.
- `layout.scene.uirevision` is
  `{scene_id}__{structure name}__{camera_revision}__{viewport signature}`.
  Plotly keeps a WebGL camera only while that token matches.
- An ordinary drag, pan, or zoom writes `state["camera"]` and does not
  advance `camera_revision`. `latest_figure_broadcast` still returns the
  figure that was published. It does not rewrite that snapshot from the
  live camera. The browser keeps the camera from `camera-state-store`
  for that scene, revision, and generation, and puts it on the canvas
  after a tab return or a stale same-revision frame. That write replaces
  the `#ack` suffix of `scene.uirevision` with the pose. Plotly keeps the
  previous WebGL camera while the published token is unchanged, and a
  drag does not advance `camera_revision`, so the token has to change
  with the eye and center. The geometry body is painted first even when
  its camera revision is behind that stored pose and the graph still
  remembers the pose from the previous visit. The remembered clock rejects
  an older camera only for the scene currently on the canvas. A replayed
  camera envelope at that same revision is not applied when the store
  already holds a different pose: the envelope is the command from
  before the drag, and writing it back would replace the orbit. The
  store records `server_started_at` with that pose. A new server
  session drops a book entry from the previous session, including one
  that has no session stamp. The restore after a complete frame follows
  the same book. `__mvLatestCamera` stays the last camera command, and
  a drag does not replace it. A programmatic camera relayout is not
  stored while a wheel gesture is open. A wheel stores a pose only when
  its gesture names the mounted scene. A projection-only relayout is not a
  pose. A relayout that names no pointer on this canvas is not stored.
  A pointer follow-up inside the 1000ms release after pointerup or
  pointercancel is stored while it still names that scene. Pointer cancel
  schedules that same release. The follow-up accepts more than one pose,
  so the offscreen camera is not dropped after the pointer-up sample.
  After that release, a full or dotted pose that still belongs to this
  canvas is forwarded with the generation and camera revision on the
  mounted figure. The gesture-start revision is not reused, and the
  client does not paint the previous camera in its place. Missing
  mounted clocks are not stored. The server keeps the pose when it
  still shows the structure and replaces it when it does not. The orbit controller stores distance as a log
  radius and rebuilds `camera.eye` on the next matrix recalc, so the
  acknowledged pose is written with `lookAt` and recalculated after the
  relayout. A wheel zoom does the same after its eye relayout, on the
  controller mounted after that relayout. It records the pose and writes
  the scene book before that relayout returns, so an apply still holding
  the previous distance cannot paint that eye back. A same-revision frame
  keeps the layout camera when it is that unadopted pose. A pointer press
  clears the record, and a drag still keeps the live eye. That is how a
  zoom survives a tab
  return without a new camera revision. A store whose
  revision is older than the mounted frame is ignored. Reset, align,
  projection, and a refit that advances the revision still win. A
  camera that leaves the scene, including a unit-cell box with a corner
  outside the frustum, is still replaced by `refit_scene_camera` before
  that pose is what the store paints.   A pointer release that never
  emits a camera relayout, such as a pan that ends outside the plot,
  paints this accepted camera instead of leaving the WebGL eye where
  the drag stopped. An inside-plot release emits Plotly's canvas
  mouseup relayout before that paint, and the committed pan stays
  with the server. The paint is dropped when a newer pointer gesture
  has started or the mounted scene is no longer the one that was
  released. The store can hold no camera for the figure on screen: the
  canvas Fit and Reset buttons, a refit, and other commands from the
  view-update journal are painted without writing it, and a scene that
  was never dragged has no entry. A store entry that is missing, behind
  the mounted camera revision, or without an eye, center, and up is not
  painted. The paint then uses the pose the canvas showed at that
  gesture's pointer-down, when that pose still names the mounted scene,
  generation, server session, and camera revision. The gesture never
  reached the server, so that pose is still the accepted camera. A
  camera command that advanced the revision during the drag is newer
  than the pose, and the pose is not painted over it. Pointer cancel
  uses the same pose. A press whose pointerup never reached the page,
  such as a release over a frame or outside the window, ends on the
  next move of that pointer with no button held and runs the same
  paint.   It counts as a camera relayout after pointer-up even
  while a frame react is still open, so that frame does not put the
  sampled eye back over the accepted camera. A dotted relayout that
  only puts that in-progress sample back is not stored, including
  when it arrives after the restore flag has cleared. The pointer's
  own mouseup still sends the whole `scene.camera` and is stored.
  A drag the revision
  fence rejects is not stored, and the response still carries the
  camera that won. Every writer of
  `camera-state-store` uses `allow_duplicate`.
- The classifier above does not write `camera-capture-store` itself. It
  hands each accepted pose, with its scene, generation and revision
  stamps, to `frontend/assets/camera_commit.js`. That queue keeps one
  capture request in flight per page and one pending pose per scene
  (latest wins). Poses taken with the button down wait for pointer-up, a
  wheel burst sends one trailing pose, and the pointer's own mouseup
  commit goes out at once. A pending pose is flushed to its own scene on
  any pointerdown (including a tab click), never to the mounted scene. It
  is dropped when `camera-state-store` reports a newer camera revision or
  another generation for that scene. The server-side revision fence is
  unchanged. Each sent pose also carries `commit_seq` and `commit_page`.
  The sequence is remembered per page load, scene and scene generation.
  A lower sequence from that same page does not replace a pose it already
  sent, including when the in-flight slot is released after 15 s without
  aborting the original POST. A refresh mints a new page id.
  See `docs/agents/dash_service.md` for the full contract.
- One per-graph FIFO task owns a complete frame and the camera writes that
  belong to it. The projection follow-up, a fitted-range restore, and the
  acknowledged camera from `camera-state-store` run inside that task, in
  that order. The delivery key is recorded only after those steps resolve.
  A rejection leaves the key unset. Those writes use a depth counter on
  the graph (`__mvOwnedRelayoutDepth`), not a window-wide permission flag.
  The acknowledged camera is checked again immediately before it is
  written: scene id, scene generation, camera revision, and server session.
  The wrapper's camera-relayout suppress signal is a depth count. One
  relayout finishing does not clear it while another camera relayout is
  still in flight.
  A pose stored for scene A is not applied after scene B is mounted.
- A fitted axis box is remembered with the scene generation and server
  session that produced it. A later generation, or a restarted session
  that reused the scene id, does not inherit that box. The fit is stamped
  onto the layout before `Plotly.react` and restored from the same frame
  task. It does not wrap `Plotly.react` on its own. The restore also
  runs when `glplot.getAspectratio()` still has the previous ratio and
  the layout already shows the fitted one. A plot that finishes after Fit
  can also put the previous, wider axis box back while leaving the ratio
  in place. The same repair writes the fitted ranges again. It also
  writes them when the layout spans differ. When the spans already
  match but the gl clip box is still the previous scale, that afterplot
  writes the fitted ranges through `glplot.setBounds` and redraws. It
  does not relayout the scene for that clip, so the repair cannot put
  the layout camera back over an orbit or a projection follow-up. A
  bond past the data box is not painted through the Fit margin. Fit and Reset
  send the canvas width, height, and the height above the status bar and
  the Fit control. The framed camera is solved for that visible viewport.
- `MatterVisSceneBox.adopt` relayouts a figure's camera, axis ranges,
  aspect mode, aspect ratio, and `uirevision` when a caller asks for that
  box. A rejected or thrown relayout rejects the adoption. It does not
  resolve as a delivered frame. The frame task does not issue that
  relayout in addition to the projection follow-up: one relayout that
  writes new ranges and a new projection together is the clip the split
  exists to avoid. A later frame for the same scene still keeps the live
  camera when its `uirevision` matches, unless that frame's camera is a
  wheel pose the gl camera has not adopted.
- Private gl3d fields (`controller._ortho`, `glplot`, `glplot.getAspectratio`,
  `scene.traces`) are
  read only when `Plotly.version` is missing or exactly `4.1.1`. Any other
  published version skips those reads, records `plotly-private-skipped`,
  and does not split a projection change from those fields. Test doubles
  omit the version and still use the fields they installed.
- The browser relayout gate drops a camera gesture whose scene is not the
  mounted canvas. It restores the mounted scene's own saved camera only when
  that camera belongs to the mounted scene. A settled gesture does not copy
  the mounted scene's generation onto a gesture that still names another scene.
  The pointer-up relayout keeps the revision from gesture start. A later
  camera relayout on that same scene reads the live camera clock, including
  inside the settle window, so the server can accept a refit of an offscreen
  drag. That clock is `scene_id:scene_generation` plus the server session
  (`server_started_at`) when both the transient revision and the mounted
  figure have one. A typed camera envelope carries `scene_generation` beside
  `versions`, not inside it. The apply path reads that sibling. Reading only
  `versions` stores the new revision on an empty generation, the next fence
  sends the figure's older revision, and the server rejects the offscreen
  repair. A later relayout reads the transient revision only when its scope
  and session match the mounted figure. A revision left by another scene, or
  by a restarted session that reused the generation number, is not that clock.
- A full frame that changes both the gl3d projection and the scene axis
  ranges is applied as two steps on the same per-graph FIFO task. The
  geometry and ranges are drawn while the live projection is still in
  place, and the requested projection is applied only after that draw
  resolves. That projection relayout still redraws the previous glplot
  before `dataScale` changes, so the frame then relayouts the intended
  axis ranges alone and rebuilds the clip box with the projection held
  still. Plotly's gl3d scene redraws on a projection change before it
  updates `dataScale`; doing both in one `Plotly.react` lets that redraw
  write the previous axis ranges back and clip the new meshes. Same-
  projection frames, camera moves, and a projection change whose axis
  ranges already match stay on the single-call path. The live projection
  is the gl camera controller's orthographic flag; an incoming layout
  that omits `camera.projection` is perspective, which is Plotly's own
  default. The intermediate frame does not emit a camera relayout, and
  that suppression is removed if the geometry promise rejects. The
  follow-up projection is skipped when the selected scene, its
  generation, or the server epoch changed while the geometry call was
  in flight. The mounted graph generation still advances after that
  geometry draw. The delivery key and saved scene camera are recorded
  only after the projection step settles. A projection change replaces
  the WebGL canvas, so the context-loss listener is attached again on
  the canvas the frame left mounted. It is also attached again after a
  camera relayout, because that relayout can replace the canvas.
- A disorder-preview update that has no outline traces to add or remove
  does not read or restore the camera. When outlines do change, the
  camera is restored only inside the render queue, and only when the
  scene, graph generation, scene object, and orthographic flag still
  match. The restore uses dotted eye, center, and up. It does not call
  `Scene.setViewport`.   A whole `scene.camera` relayout, including Plotly's string-and-value
  form, is expanded to the dotted fields that were actually supplied.
  An eye, center, or projection can be sent alone. An omitted projection
  is not filled in. Dotted keys already on the update win. A payload
  with no usable camera field is left unchanged. A frame whose visible
  3D traces have an empty gl3d renderer is not marked delivered. One
  redraw, with a new `datarevision`, is attempted. If the renderer is
  still empty the frame promise rejects, the error banner stays up, and
  the same frame can be submitted again. A later successful draw clears
  that banner. An owned-camera restore waiting in the render queue is
  dropped if the scene, generation, or camera revision changed before it
  runs. An external relayout that arrives while a frame is drawing waits
  behind that frame. A frame that is only waiting for the pointer to end
  does not block camera relayouts. Canvas replacements and empty-renderer checks
  are kept in a 20-entry diagnostic ring. Intentionally hidden traces
  and non-3D traces are not treated as a missing 3D model. Plotly binary
  `{dtype, bdata}` coordinates count as geometry.
- A width/height relayout is a full gl3d replot. During an in-progress drag
  it puts the live drag camera back only when the gesture's scene id and
  scene generation still match the mounted figure, and, when both the gesture
  and the figure have a server session, those sessions match. A remount that
  reuses the scene id with a new generation, or a restarted server, does not
  receive the pre-remount drag eye. A camera command that arrives during that
  replot still wins. A frame or internal replot that finishes while that
  drag is still down puts that gesture's sampled eye back when the
  generation and session still match. A camera relayout requested while
  that drag is still down samples the displayed WebGL eye before the
  relayout is applied and puts that eye back before the relayout
  promise resolves, including when the relayout had to wait behind a
  frame. A mouse orbit is sampled on mouse move as well as pointer
  move, because the gl eye can move without a pointer event. The
  unit-cell boundary checkbox and the traces on the canvas are kept
  together: a checked box restyles an already-mounted cell trace
  visible, and a hidden cell trace on a later frame is shown again,
  before that frame is left as the painted fit. A fit whose ranges
  include the cell is not treated as painted until that visible cell
  trace is on the canvas.   A figure react that started before
  pointer-up captured the pre-drag camera and can finish after the button
  is up; that completion puts the same sampled eye back once, unless a
  camera relayout has already landed after pointer-up. A react that
  starts after pointer-up does not. The sample is dropped when the next
  gesture is stamped, so a later press cannot restore the previous orbit
  before it samples its own eye. A size replot does not put back a
  captured pose once a newer camera revision is already current, even
  when that command arrived before the replot, and a size replot after
  pointer-up does not restore the finished drag. After that overlapping
  frame has been repaired, only a commanded camera is restored.
- `update_view` classifies a callback against the previous snapshot of the
  same scene. That snapshot is process-wide and is not a substitute for the
  requesting browser's mounted figure. Camera, overlay, and ordinary display
  deltas skip a new figure only when `current_figure` is already stamped
  with that scene. A browser whose mounted figure still belongs to another
  scene receives the selected scene's journal frame, including its title,
  render revision, camera revision, and projection. The first look at a
  scene is still a complete frame.
- Sidebar capture is per browser. The last writer remains `filled["id"]` for
  unfenced callers. `filled["by_client"]` is the guard used when the request
  carries a client id. Capture identifies edits by comparing the submitted
  controls with the values that browser last acknowledged for the scene.
  A delayed sidebar response preserves intervening REST edits to other
  fields, which the next poll delivers to the browser.
- A projection store whose scene is not the selected tab does not change the
  radio and does not write either scene's projection. That fence was already
  the server behavior; the browser harness that failed to observe the delayed
  callback is covered separately.
- If the selected scene's parked frame is still unapplied after the existing
  retry budget, the render status reports `Scene frame was not applied` and
  the parked frame is dropped. The budget does not grow. A frame parked for
  a scene that is not selected is kept when that budget ends, so a later
  selection can still paint it.
- Duplicating a scene publishes the catalog with `focus: false`. Other open
  pages keep their selected tab. The page that clicked Duplicate selects
  that catalog's `active_id` and flushes the copy's parked frame. The
  catalog flag is not turned on, so the selection stays on that page.
- Committing a structural supercell also leaves the catalog at `focus: false`.
  The page that clicked Commit selects `result_scene_id` from its own
  `{operation, source_scene_id, result_scene_id, revision, generation}`
  payload, and only once the catalog lists that scene. A later catalog
  does not move a page that did not click Commit. The shared session file
  is the transaction: a second process that still holds the old revision
  gets a conflict and does not write the file. A visible scene whose
  revision is not that operand is refused instead of multiplying the
  current revision while the old scene stays open.

## Idle synchronization

An idle page with a healthy figure WebSocket does not poll for figures and
does not run the state consumers on every tick (issue 411).
`mat_viewer/app/state_sync.py` and `frontend/assets/state_sync.js` own this.

- `state-sync-clock` is a 500 ms browser clock. Its clientside gate does
  not send a request by itself.
- The Dash HTTP figure fallback (`deliver_http_fallback`) is woken through
  `state-sync-figure` only while the `mattervis.js` journal fallback is
  active. That flag is the figure-socket health signal: it is set before
  the socket has delivered a real view envelope and again after a close or
  failed upgrade, and the first real view envelope clears it. An open
  socket that has only sent a plain snapshot is not healthy. With
  `MATTERVIS_WS_FIGURE` disabled, or after a failed upgrade, both fallback
  paths keep running at their previous cadence, so HTTP-only pages still
  receive frames. After a reconnect the first real view envelope stops
  both; no second loop is left running.
  The journal fallback keeps one poll chain: a response left over from a
  stopped chain does not schedule another request. Once a socket has
  delivered a real view envelope, a refused reconnect (for example during
  a server restart) is retried every five seconds while the fallback
  delivers. An endpoint that never delivered is not retried.
- Closing a scene drops its last-edit and recommendation records, and the
  render worker keeps a scene's build key only while that build is queued
  or running.
- The scene controls (`sync_agent_state`), the source-frame panel and the
  extension focus poll are woken by `state_sync_probe`. That one request
  reads the selected scene's control stamp against its live clocks, the
  pending snapshot queue for that scene, the frame panel values, and
  whether this page's extension target has an event. It consumes nothing.
  It writes a wake only for the consumer with work: `agent-state-poll`
  for the controls, `state-sync-frames`, or `state-sync-extension`.
- With a healthy figure socket the probe is sent at most once per second.
  A socket message with a new server `version` (the existing state
  snapshot) sends it at once, at most once per 250 ms. Extension focus and
  frame-only changes rely on the one-second probe. Without a healthy socket
  the probe follows every clock tick.
- `agent-state-poll` keeps its id, so `sync_agent_state`, the poll fence
  in `poll_fence.js` and the status bar still treat its requests as polls.
  Its own timer is a 30 s reconciliation. Disabling it pauses the gate, and
  with it the probe and the Dash figure fallback, as it paused the four
  polls before. The clock latches that pause. A WebSocket `version` that
  arrives while polling is paused is remembered and does not call
  `set_props`; the next tick after polling resumes sends that probe. The
  `mattervis.js` journal fallback has its own timer.
- The server log (`perf-log-poll`) polls once per second only while its
  panel is expanded. It starts collapsed, so an idle page does not send it.
  `test_idle_page_with_a_healthy_socket_stays_cheap` counts a real idle
  page's Dash requests: no server-log poll, no HTTP figure fallback beside a
  healthy socket, and about one probe per second.
- Requests whose changed props all start with `state-sync-` are background
  polls for the status bar, the poll fence, and the request audit log.
- `client_http_frame` compares the browser's per-scene cursor with that
  scene's journal rows under the journal lock
  (`latest_figure_broadcast_after`). When no row is newer it returns before
  copying an envelope or reading scene state. Otherwise the newest current
  row is returned as before.

## Checkbox clicks while a sync is pending

Dash holds `capture_state` while a `sync_agent_state` request is in flight,
and merges a later click into the held request. The click is then not on the
server when that sync, or one sent after it, answers.

- A held request that also names `scene-tabs` is captured when the control
  stamp already names the selected scene. A stamp for another scene still
  drops it.
- A poll, or a second tab sync for the shown scene, that changes the display
  checklist keeps the boxes the user clicked and adds the server's changes.

## Tab-switch requests

Every server callback with `scene-tabs.value` as an Input is one HTTP
request per switch, and every control it fills can start more. Per-request
Flask/Werkzeug overhead, not the callback bodies, was most of the server
CPU of a switch (issue 411).

- Presentation gates run in the browser: the minor-opacity slider, the
  fixed H/D radius field, the periodic-bond tip slider and the disorder
  reference picker. The polyhedron editor's style is fixed in the layout.
- The disorder restore writes method, count and seed only when the shown
  value differs, so `persist_resolve_inputs` does not echo it back.
- The atom-group, bond-group, polyhedron and transform editors and BFDH keep
  `scene-tabs.value` as an Input. Dash drops an in-flight response when the
  same callback is requested again, so the switch cancels an edit or an
  analysis still running for the old tab. A separate row writer would let
  that late response land on the new tab, and the next edit could write the
  old scene's rows into it.
- `tests/app/test_scene_switch_requests.py` lists the server callbacks a
  switch may start. Adding or removing one fails the test until the list is
  changed on purpose; a Node test checks each browser gate against its
  Python rule.

## Root causes

| Symptom | Cause |
| --- | --- |
| Duplicate canvas title never settles | The copy's figure completed, but the `focus: false` catalog replaced the tab event before the duplicating page selected the copy. That page stayed on the source scene, the copy frame was parked, and the retry budget then dropped it. The title stayed on the source. The duplicating page now selects the catalog `active_id` locally; other pages still keep their tab. |
| Drag on one scene reframes the next scene | The relayout wrapper applied the gesture whenever the saved camera owner was not the mounted scene. `uirevision` omitted the scene id, so a duplicate reused the source scene's WebGL camera. A settled gesture could also copy the new canvas generation onto the old gesture. |
| Two browsers collapse onto one scene's controls | The filled-scene guard was one process-wide id. The last tab claim decided which browser's sidebar capture was allowed to write. |
| Delayed view callback rebuilds the wrong scene | `update_view` kept one previous snapshot. A callback for scene A that arrived after scene B was classified as a scene change. The first look at a scene stays a complete frame; only later callbacks use that scene's own snapshot. |
| Selected tab and the live canvas diverge after another browser visited the scene | The per-scene snapshot is process-wide. A camera or display delta skipped the frame without reading the requesting browser's mounted `current_figure`. |
| In-flight build discarded after a complete-frame edit that never scheduled | Recovery requeued only a camera revision. A newer geometry identity was cancelled. Display and overlay clocks still do not requeue. |
| Camera POSTs during a drag or wheel zoom | Every accepted relayout sample wrote `camera-capture-store`, so each one started `capture_camera`. The 250 ms gate ran on the server after dispatch, and whole-camera payloads bypassed it. The browser now sends one final pose per gesture or wheel burst, one request at a time (#411). |
| Projection radio and a delayed store | The server already ignores a store for a different scene. The failure to observe that callback was harness timing, not this publication path. |
| A tab switch sends about 28 Dash requests (#411) | Presentation gates ran on the server, one gate always returned the same style, and the disorder restore echoed unchanged inputs back through a second callback. |
| Scene switches multiply journal fetches (#411) | Each of the three selection paths started its own `since=0` retry chain with no shared owner, cancellation, or dedup. A burst of switches left several chains retrying every 250 ms for old scenes. Fences rejected their frames but did not stop the network work. One owner now aborts and supersedes. |

## Scene resync owner

A scene switch asks the journal for that scene's newest complete frame with
`GET /api/v2/view-updates?since=0&scene_id=<scene>`. `since=0` stays: the
canvas being switched to can need a frame this page already received and
rejected against the previous scene, and a per-scene cursor would hide it.

- `frontend/assets/scene_resync.js` (`MatterVisSceneResync`) is the one
  owner per page. Tab pointer intent, the observed DOM selection, and
  programmatic selection (`MatterVisSelectScene`) all call `start`. The
  owner holds one chain: target scene, generation, `AbortController`, one
  retry timer, and a deadline timer.
- A different scene supersedes the live chain. Its fetch is aborted and its
  timers are cleared. A response that still arrives because the abort lost
  the race is ignored by the generation check and is not delivered. The
  abort does not undo anything the server already did for that request.
- The same scene while its chain is live joins that chain. A switch back to
  a scene whose chain already finished starts a new chain.
- The chain ends when its response carries the scene's complete frame, on a
  terminal response, when the catalog closes the scene, at 40 attempts (120
  while the server reports the frame pending), or at the 60 s deadline. The
  deadline aborts a fetch that never answers. Retries are 250 ms apart.
- A frame painted by Dash or the WebSocket does not end the chain early.
  The journal frame the chain delivers goes through
  `__mvHandleFigurePayload`, the same scene/sequence fence and render gate
  as a WebSocket frame, and that is also the frame parked for replay when
  Dash repaints the previous scene's figure.
- `window.__mvCensus.resyncLive` is 0 or 1. `resyncStarted`,
  `resyncAborted`, and `resyncStale` count chains, aborted fetches, and
  ignored late responses. `MatterVisSceneResync.snapshot()` returns the
  live chain and the outcome counters.

Scene-keyed records follow the scene catalog. A scene listed by the
previous catalog and absent from the new one is closed: its parked frame and
retry timer, sequence cursor, expected render/camera/generation clocks,
deferred figure push, selection keys and selection clock are dropped, and
its resync chain stops. When the camera commit queue is loaded, that
scene's pending pose and its dotted-commit spacing record are dropped too
(`__mvCameraCommitQueue.forget`). A capture already in flight is not
aborted; its later acknowledgement does not recreate the spacing record.
A scene no catalog has listed yet, such as an upload whose frame is parked
before its tab exists, is kept. Reopening the same id starts from its next
published frame.

## Local repeat evidence

`tests/app/test_scene_delivery_races.py` and
`tests/app/test_plotly_relayout_fence_js.py` hold the worker or the Plotly
relayout call and reorder the scene packets. They do not sleep.

Twenty consecutive runs of those two files completed with no failures,
including after frame supply began using the caller's mounted figure:

```
python3 -m pytest tests/app/test_scene_delivery_races.py tests/app/test_plotly_relayout_fence_js.py -q --tb=line
```

Each run builds a fresh backend. The two-browser Plotly check is
`test_second_client_plots_the_scene_after_the_other_clients_camera_change`.
It passed once locally on an isolated server. Five fresh CI browser workers
are not claimed from this local repeat, and this pull request does not treat
the Camera WebGL job as passed until that job is green.
