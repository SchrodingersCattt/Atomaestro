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

Use a **disposable fresh checkout** with its own virtual environment. The
default Dash server persists edits in the checkout. Do not target a personal
session. From the checkout root in PowerShell, with Python, Node and Chrome
installed, run the following in terminal A.

```powershell
python -m pip install -c requirements/ci-constraints.txt -e ".[all,test]"
npm install --no-save playwright-core@1.64.1
mat-vis serve --port 50114 --cif benchmarks/structures/ionic_nacl.cif --cif benchmarks/structures/molecular_water.cif --cif benchmarks/structures/coordination_zinc.cif
```

If the catalog also opened DAP-4, close that tab in the app, then close
the browser window. Leave only the three named scenes on the server.
In terminal B, keep Chrome in the foreground throughout the run. Record
the GPU, driver, display refresh rate, scaling, power mode and hardware
acceleration status. Adjust the executable path for per-user installs.

```powershell
$env:MATTERVIS_HEADED = "1"
$env:MATTERVIS_BROWSER_ARTIFACTS = "browser-artifacts/soak"
$server = (Get-NetTCPConnection -LocalPort 50114 -State Listen).OwningProcess
git rev-parse HEAD | Out-File environment.txt
python -VV | Out-File -Append environment.txt
python -m pip freeze | Out-File -Append environment.txt
node -v | Out-File -Append environment.txt
node tests/app/real_app_browser.js playwright-core "$env:ProgramFiles\Google\Chrome\Application\chrome.exe" http://127.0.0.1:50114 soak | Tee-Object soak.log | ForEach-Object {
  $p = Get-Process -Id $server
  [pscustomobject]@{utc=[DateTime]::UtcNow.ToString("o"); cpuSeconds=$p.CPU; rssBytes=$p.WorkingSet64}
} | Export-Csv -NoTypeInformation backend.csv
if ($LASTEXITCODE) { throw "Soak failed" }
```

Use `soak-smoke` for the same idle and drag windows, three switches, two
duplicate/close pairs, one recovery and one short mixed round with four wheel
events. The full run measures
60 seconds idle, a 30-second drag, 100 switches, 50 duplicate/close pairs,
10 socket recoveries and at least ten minutes of mixed use on one page.
The final row compares held-drag rAF intervals in the first and last thirds
of mixed use. Compare physical P95 against 33 ms and the late/early ratio
against 1.2. rAF measures scheduling, not GPU presentation or input latency.
Headless SwiftShader numbers are proxies. Compare raw checkpoints after GC,
including live bindings, listeners, sockets, DOM nodes, heap, requests and
long tasks. CPU seconds are cumulative. Compare deltas over equal windows.
Keep the log, CSV, environment and failure screenshots. For a Playwright failure trace set
`$env:MATTERVIS_SOAK_TRACE = "1"` on a separate smoke run only. For a DevTools
Performance trace repeat a suspect segment separately to limit observer cost.
Use the same setup and workload before and after any change.
