# Browser-test isolation

Real-app browser tests drive a live Dash process. A new Playwright page does
not reset that process. Tabs, cameras, uploads, render workers, and the scene
store survive from one test to the next when they share a server.

## Rules

- Every mutating real-app browser test starts its own `ViewerBackend`,
  temporary scene directory, and HTTP listener. Module-scoped servers are not
  used for those tests.
- The listener binds port 0. The test reads the port the OS assigned. It does
  not probe for a free port and bind that number later.
- Teardown always runs, including after an assertion failure: stop the HTTP
  server, close its socket, join the server thread, then `ViewerBackend.close()`.
  A live thread, or a port that still accepts connections, fails the test.
  The leak check connects to the port. Binding it again false-fails while the
  kernel still reserves the address after a clean close.
- The restart regression is the one test that rebinds a known port. It does
  that only after the first server has shut down, and it joins both server
  threads. Werkzeug reports a busy port as `SystemExit(1)`. A failed bind
  closes that attempt's backend before the test retries.
- Readiness waits observe scene id, revision, or a Playwright response.
  `page.waitForFunction` must not call `fetch`: Playwright treats the returned
  promise as truthy before the response arrives. Server observations go through
  `tests/app/browser_wait.js`. Timeout options are the third argument
  (`waitForFunction(fn, arg, options)`), never the second.
- Two-client sessions open the second client with `browser.newContext()` and
  `context.newPage()`, and close that context in `finally`.
  `page.context().newPage()` stays in the first client's context, so it shares
  cookies, storage, and the Dash client identity. After each client has
  initialized, the test checks that the two Plotly graphs keep different scene
  ids, camera metadata, and `mattervis_render` records.
- An upload is ready only after this upload's `POST /api/v2/upload` transaction
  names a `scene_id` that was not in the scene list beforehand, the job leaves
  `pending` when it has a job id, and that id is painted on the uploading
  page's figure. A structure name already present in the tab strip is not
  readiness.
- Intentional delayed-callback tests hold and release the Dash request with
  Playwright routing. They do not sleep until a poll happens to finish. After
  the agent poll is disabled, the test waits until no
  `/_dash-update-component` request is in flight.
- A few delays are input spacing, not readiness: 40 ms between wheel notches,
  the pointer-sample gap while searching for a pickable pixel, the health
  probe while a restart has no listener, and the one-second samples in the
  mixed-projection quiescence check (six unchanged journal cursors). Those
  waits are named in the runner. Everything else observes scene id, revision,
  a Dash `changedPropIds` response, an explicit route release, or the next
  animation frame after a pointer-up whose relayout is scheduled in that event.
- On failure the Node runner writes a screenshot, a Playwright trace, console
  and network logs, and scene/camera/render JSON under `browser-artifacts/`.
  The pytest process writes the full Node stdout and stderr next to them.
  A painted Fit margin failure also copies that frame's original PNG, a
  pixel mask (counted ink, control rectangles, plot box, 8% inset,
  compass and render-status rectangles), the lowest ink strip, and the
  camera with scene generation, geometry version, and coordinate digest.
  A frame with no counted ink, a Node failure, a timeout, and a restore
  toast keep the screenshots that exist and still fail.   The 8% margin
  and the 8px centering check are unchanged.
  Both Fit runners turn Axes off and wait until the SVG compass has no
  children before that screenshot. A camera relayout must not repaint the
  compass while the Axes checkbox is unchecked, including before the
  display update stores the enabled flag. Compass pixels still count
  toward the margin when Axes stays on.
  CI uploads that directory with `if: always()`. Assertions are unchanged.
  The 100-switch socket census records DOM snapshots and not trace
  screenshots. Capturing both during each WebGL scene swap stalls
  `Plotly.react` long enough that the loop misses its process budget before
  the census. A failed run still writes a page screenshot from the error path.

## Graph binding lifecycle

The SVG compass binds the mounted `.js-plotly-plot` div. Its window-level
`mousemove`, `pointermove`, `mouseup`, `pointerup`, `blur`,
`pointercancel`, and `resize` handlers close over that div, so they belong
to one binding with symmetric disposal:

- `Plotly.react` reuses the div across scene switches, so a switch keeps
  the same binding. When Dash replaces the div, the previous binding is
  disposed before the new one attaches. When the div leaves the document
  and nothing replaces it, the binding is disposed.
- Disposal removes every DOM listener the binding added (window and graph),
  removes its Plotly event handlers with `gd.removeListener`, clears its
  first-paint timer and the wheel pulse timer, cancels a drag-poll animation
  frame and a coalesced redraw still holding that div, and clears an armed
  drag. Each handler also checks that its binding is live, so an old div's
  handler does nothing even if removal is unavailable.
- A replaced `#crystal-graph` wrapper disconnects the observer of the old
  wrapper and observes the new one. The page's rebind pass calls
  `MatterVisCompass.sync()` for that.
- The box-selection listeners on `document` and `window` close over the
  wrapper. A new wrapper disposes the previous box-selection binding first.
- WebGL contexts stay with Plotly's own lifecycle: dcc.Graph purges its plot
  on unmount, and `releaseStaleWebGL` retires only canvases proven to be no
  longer the live scene. Disposal does not lose a live context.
- `window.__mvCensus.compassBindingsLive` is 0 or 1. `compassBinds` and
  `compassDisposals` count attaches and disposals, and `compassListeners`
  is the number of DOM listeners the live binding holds. The 100-switch
  census fails when `compassBindingsLive` or `resyncLive` exceeds 1.

The Node contract `tests/app/test_scene_resync_lifecycle_js.py` replaces
the graph 50 times and checks that window listeners stay at one binding's
seven, that old graphs keep no DOM or Plotly handlers, and that an old
graph's captured handlers do not start a drag. Heap snapshots and detached
DOM counts on real hardware are not part of that check.

`/_test/render-status` exists only on this test server. It reads worker
counters and does not mutate the scene.

## Cross-scene camera

A pointer drag is stamped with the scene under the pointer. The stamp
stays until that drag's own generation ends. A later drag on the same
scene is a new generation, so the first timer cannot clear it. Plotly may
commit the camera after another scene is already mounted. That relayout
is not applied to the mounted scene. The WebGL camera is put back to the
camera saved for the mounted scene, including when the drag commits
through Plotly's own relayout event. A gesture that still names the
other scene does not take the mounted scene's generation, so a late
capture cannot pass the server fence as a drag that started on the newly
shown scene. The real-app check is a right-drag on one structure while
the tab changes to another: the destination center and its stored camera
stay put.

## Windows hardware run for #411

Use disposable directories. The default Dash server persists edits. Never
target a personal session. Run PowerShell from the original repository in
both terminals. Install Python 3.12, Node and Chrome first. In terminal A
prepare two fresh servers and one shared browser driver.

```powershell
git fetch origin refs/pull/426/head
if ($LASTEXITCODE) { throw "Fetch failed" }
$head = git rev-parse FETCH_HEAD
$base = "c78f6fd332c78c14daf34847d43d93d345f923fc"
git worktree add --detach ../411-base $base
if ($LASTEXITCODE) { throw "Use fresh directories" }
git worktree add --detach ../411-head $head
if ($LASTEXITCODE) { throw "Use fresh directories" }
foreach ($label in "base","head") {
  Push-Location "../411-$label"
  try {
    py -3.12 -m venv .venv
    if ($LASTEXITCODE) { throw "venv failed" }
    & .\.venv\Scripts\python.exe -m pip install -c requirements/ci-constraints.txt -e ".[all,test]"
    if ($LASTEXITCODE) { throw "Install failed" }
    git rev-parse HEAD | Out-File environment.txt
    & .\.venv\Scripts\python.exe -VV | Out-File -Append environment.txt
    & .\.venv\Scripts\python.exe -m pip freeze | Out-File -Append environment.txt
  } finally { Pop-Location }
}
Push-Location ../411-head
npm install --no-save playwright-core@1.64.1
node -v | Out-File -Append environment.txt
Pop-Location
```

Compare package versions in the two environment files. Use the same
Chrome binary, refresh rate, scaling, power and acceleration settings
throughout. Record those settings, GPU and driver alongside the logs.
Use the corrected water CIF from the head checkout for both servers.
This keeps the geometry identical without copying application code.
Start the base server in A. After the first measurement stop it with
Ctrl+C and repeat this block with `$label = "head"`.

```powershell
$label = "base"
Push-Location "../411-$label"
try {
  & .\.venv\Scripts\mat-vis.exe serve --port 50114 --cif benchmarks/structures/ionic_nacl.cif --cif ../411-head/benchmarks/structures/molecular_water.cif --cif benchmarks/structures/coordination_zinc.cif
} finally { Pop-Location }
```

If DAP-4 opened, close its scene tab in the app. Leave only the three
named scenes and close the browser window. In B run this block once per
server, matching the label in A. Both runs use the **head** harness.
Keep the test window visible and in front. Only set the physical flag on
a local physical Windows machine. Adjust Chrome's path if needed.

```powershell
$label = "base"
$env:MATTERVIS_HEADED = "1"
$env:MATTERVIS_PHYSICAL_WINDOWS = "1"
$env:MATTERVIS_SERVER_PID = (Get-NetTCPConnection -LocalPort 50114 -State Listen).OwningProcess
$env:MATTERVIS_BROWSER_ARTIFACTS = "browser-artifacts/soak-$label"
Push-Location ../411-head
try {
  node tests/app/real_app_browser.js playwright-core "$env:ProgramFiles\Google\Chrome\Application\chrome.exe" http://127.0.0.1:50114 soak | Tee-Object "soak-$label.jsonl"
  if ($LASTEXITCODE) { throw "No pass for $label. Keep logs and inspect verdict." }
} finally { Pop-Location }
```

Keep both logs even if base fails. Full runs cover 60 s idle, 30 s held
orbit, 100 switches, 50 duplicate/close pairs, 10 socket recoveries and
at least ten minutes of mixed use. Each timed mixed orbit starts after
Reset on NaCl. This keeps repeated upward drags from accumulating at a
turntable pole. The harness checks the mounted eye, center, projection and
camera revision against server state after each Fit and Reset. It still
requires measurable movement and agreement with the persisted pose on
every drag. Only a final JSON `verdict` of `pass`
with exit zero qualifies. Missing verdicts, `fail` and `unverified` do
not pass. The hardware check needs a visible headed physical run, server
working set samples and a WebGL renderer without a known software
signature. Verify the recorded renderer and browser manually. The flag is
a user declaration. rAF intervals measure scheduling during held gestures.
They cannot establish GPU presentation time or input-to-display latency.

* The 30 s drag and complete held orbits in the first and last 200 s of
  mixed use each need at least 100 frame intervals and nearest-rank P95
  ≤ 33 ms. Late/early P95 must be ≤ 1.2.
* A gap of at least 1000 ms during a held orbit fails even if P95 passes.
  This is an explicit severe-stall screen for this harness. Each orbit
  includes maximum gap, severe count and the number of severe gaps
  overlapping observed browser long tasks. Overlap cannot identify cause.
  Start-to-first and last-to-stop gaps count for stalls only. Tab changes,
  server waits after release and time between gestures are excluded. The
  verdict includes middle and window-crossing gestures in `workload`.
* If a held orbit reports a react, inspect its JSON `renderAudit` before
  interpreting the count. `pre` keeps four prior events. During the hold,
  `events` keeps the first 24 observations with caller stack for react,
  incoming and mounted clocks (scene, generation, render, camera), queue
  status, Plotly events and visibility. `at` is Unix time in ms. Compare
  `t` with `stalls[].start` on the document performance clock. Check the
  last frame decisions in `witness` and `postRelease` and up to 16 recent
  non-probe requests. A parked or rejected call still fails the gate.
  Plotly events alone cannot identify which operation produced a frame.
* Compare post-GC checkpoints separately for closed copies and mixed
  rounds. Each needs at least six rows. For each resource, split the rows
  chronologically into thirds (extra rows in the middle). Strictly rising
  medians across all three groups or invalid values fail the screen.
  This conservative flag needs investigation and can reflect warm-up or
  noise. Inspect server RSS, JS heap, DOM nodes, listeners, live bindings,
  contexts, sockets and pending requests. CPU seconds and capture counts
  are cumulative. Request counts and long tasks reset per checkpoint.
* Correctness assertions and protocol errors also fail the run. Use
  `soak-smoke` only for a short diagnostic with the same idle and orbit,
  three switches, two duplicate/close pairs, one recovery and one mixed
  round with four wheel events. `smoke_pass` never qualifies. Headless
  results are proxies. Set `$env:MATTERVIS_SOAK_TRACE = "1"` only for a
  separate diagnostic replay to avoid trace overhead during measurement.

### Interpreting the orbit audit

Keep the orbit JSON even on failure. `reacts` counts all outer calls,
including requests rejected before drawing. Compare `renderAudit.start`
and `.end`, the frame witness decisions and `postRelease`. A changed
`frameStartedAt` (`frameAdmissionObserved`) means a typed full figure
entered Plotly on that graph. It covers newPlot and react, not other
graphs or untyped calls. `beforeplotsInFrame` counts beforeplot events
inside that work. Compare relayout keys, gesture end, incoming replay and
UI revision flags to distinguish a Dash scene echo from an explicit replay. Neither is a count of GPU presentations. An unchanged
stamp alone cannot rule out an untyped draw or a same-millisecond replay.

For a near-1 Hz sequence check the recorded Chrome background flags,
window state before and after, visibility, focus, freeze/resume events
and long-task overlaps. Windows can obscure the window without marking
the document hidden. Playwright may emulate focus. These signals cannot
prove or exclude native occlusion. Keep Chrome fully exposed on the
active desktop, avoid overlapping windows or a locked session, and record
when that changes. Do not drop samples or change the severe-gap threshold.


Physical eligibility requires two positive CDP window state checks per
orbit (normal, maximized or fullscreen). A minimized or unknown state at
either boundary prevents a pass even when the page reports visible and
focused. All samples and failures remain in the report.
