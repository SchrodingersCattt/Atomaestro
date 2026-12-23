/* Single-page Dash workload. Run against a disposable serve instance only.
 * Emit incremental JSON so a stall preserves the last completed operation.
 * Frame samples cover held gestures only, never the time between tabs. */
const assert = require("node:assert/strict");
const idle = require("./idle_census_browser");
const {execFileSync} = require("node:child_process");

const {stats, assess, limits} = require("./soak_report");

// Sample the actual listening process only between gestures.
function serverSample() {
  const pid = process.env.MATTERVIS_SERVER_PID;
  if (!pid || process.platform !== "win32") return null;
  assert.match(pid, /^[1-9][0-9]*$/);
  const command = "$ErrorActionPreference='Stop'; Get-Process -Id " + pid
    + " | Select-Object CPU, WorkingSet64 | ConvertTo-Json -Compress";
  return JSON.parse(execFileSync("powershell.exe", ["-NoProfile", "-Command", command],
    {encoding: "utf8", windowsHide: true, timeout: 10000}));
}

module.exports = async function soak(page, {
  clickTab, settledView, readView, serverCamera, waitForDashChange, rightDrag, smoke, headed, problems,
}) {
  const names = ["ionic_nacl", "molecular_water", "coordination_zinc"];
  const tabs = page.locator("#scene-tabs .scene-tab-text");
  const cdp = await page.context().newCDPSession(page);
  const output = data => console.log(JSON.stringify({time: new Date(), ...data}));
  const browser = page.context().browser();
  async function windowState() {
    const info = await cdp.send("Browser.getWindowForTarget").catch(() => null);
    return info?.bounds?.windowState ?? "unknown";
  }
  // Never record the command line or the user's profile path.
  const flags = await cdp.send("Browser.getBrowserCommandLine").catch(() => null);
  const backgroundFlags = flags?.arguments?.filter(flag =>
    /^--disable-(background-timer-throttling|backgrounding-occluded-windows|renderer-backgrounding)$/.test(flag)) ?? null;
  const gpu = await page.evaluate(() => {
    const gd = document.querySelector("#crystal-graph .js-plotly-plot");
    const gl = gd._fullLayout.scene._scene.glplot?.gl;
    const ext = gl?.getExtension("WEBGL_debug_renderer_info");
    return ext ? {vendor: gl.getParameter(ext.UNMASKED_VENDOR_WEBGL),
      renderer: gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)} : {renderer: null};
  });
  const environment = {smoke, headed, browser: browser.version(), platform: process.platform,
    backgroundFlags, physical: process.env.MATTERVIS_PHYSICAL_WINDOWS === "1", ...gpu};
  output({phase: "environment", ...environment});
  const closed = [], mixed = [];
  const errors = [];
  await page.waitForFunction(() => document.querySelectorAll("#scene-tabs .scene-tab-text").length >= 3);
  assert.deepEqual((await tabs.allTextContents()).map(s => s.trim()).sort(), [...names].sort());
  const pending = new Set();
  const requests = [];
  function remember(request) {
    if (requests.length === 16) requests.shift();
    requests.push({at: Date.now(), ...request});
  }
  let counts = {}, peak = 0, commits = 0;
  page.on("request", req => {
    let key = new URL(req.url()).pathname;
    if (key === "/_dash-update-component") {
      const {changedPropIds = [], output} = req.postDataJSON();
      if (changedPropIds.includes("camera-capture-store.data")) commits++;
      if (changedPropIds.some(id => id !== "state-sync-probe.data")) remember({changedPropIds});
      key = changedPropIds.join(",") + " -> " + output;
    } else if (key === "/api/v2/camera/action") {
      remember({action: req.postDataJSON()?.action});
    } else if (key === "/api/v2/view-updates") {
      remember({path: key});
    }
    counts[key] = (counts[key] || 0) + 1;
    pending.add(req);
    peak = Math.max(peak, pending.size);
  });
  for (const event of ["requestfinished", "requestfailed"]) page.on(event, req => pending.delete(req));
  await page.evaluate(() => {
    window.soak = {tasks: 0, taskMs: 0, maxTaskMs: 0, reacts: 0, losses: 0, hidden: document.hidden};
    document.addEventListener("visibilitychange", () => { window.soak.hidden ||= document.hidden; });
    new PerformanceObserver(list => {
      for (const {duration} of list.getEntries()) {
        window.soak.tasks++;
        window.soak.taskMs += duration;
        window.soak.maxTaskMs = Math.max(window.soak.maxTaskMs, duration);
      }
    }).observe({type: "longtask"});
    document.addEventListener("webglcontextlost", () => window.soak.losses++, true);
  });
  await page.evaluate(require("./soak_render_audit"));
  async function checkpoint(phase, data = {}) {
    await settledView(page);
    await cdp.send("HeapProfiler.collectGarbage");
    const dom = await cdp.send("Memory.getDOMCounters");
    const {usedSize} = await cdp.send("Runtime.getHeapUsage");
    const resources = await page.evaluate(() => ({
      ...window.__mvCensus, ...window.soak,
      graphs: document.querySelectorAll("#crystal-graph .js-plotly-plot").length,
      canvases: document.querySelectorAll("#crystal-graph canvas").length,
    }));
    const backend = serverSample();
    output({phase, ...data, counts, peak, pending: pending.size, commits, dom, usedSize, resources, backend});
    if (phase === "closed" || phase === "mixed") {
      // At most six close checkpoints and 120 five-second mixed gestures.
      const rows = phase === "closed" ? closed : mixed;
      rows.push({...(backend && {rssBytes: backend.WorkingSet64}), heapBytes: usedSize, nodes: dom.nodes, listeners: dom.jsEventListeners,
        graphs: resources.graphs, bindings: resources.compassBindingsLive,
        compassListeners: resources.compassListeners, canvases: resources.canvases,
        contexts: resources.webglContexts, sockets: resources.socketsOpen,
        resync: resources.resyncLive, pending: pending.size});
    }
    assert.equal(resources.losses, 0);
    assert.equal(resources.graphs, 1);
    assert.equal(resources.socketsOpen, 1);
    assert.ok((resources.resyncLive || 0) <= 1 && resources.compassBindingsLive <= 1);
    assert.ok(resources.canvases <= 3 && (resources.webglContexts || 0) <= 2);
    counts = {};
    peak = pending.size;
    await page.evaluate(() => { window.soak.tasks = window.soak.taskMs = window.soak.maxTaskMs = 0; });
  }
  async function select(name) {
    await clickTab(page, name);
    await page.waitForFunction(wanted => {
      const gd = document.querySelector("#crystal-graph .js-plotly-plot");
      const view = gd?._fullLayout?.scene?._scene?.camera?.view;
      return view && view.lastT() <= performance.now()
        && document.querySelector("#mv-status-structure")?.textContent.includes(wanted)
        && gd.layout.meta.mattervis_render.scene_id === window.__mvSelectedSceneId;
    }, name);
    await settledView(page);
  }
  const canvas = () => page.locator("#crystal-graph canvas").first().boundingBox();
  const workload = {visibleWindowChecks: 0, orbits: 0, severe: 0, maxMs: 0, withLongTask: 0};
  async function orbit(ms) {
    const before = await readView(page);
    const box = await canvas();
    const x = box.x + box.width * .62, y = box.y + box.height * .48;
    await page.mouse.move(x, y);
    const windowBefore = await windowState();
    const startCommits = commits;
    await page.mouse.down();
    await page.evaluate(() => {
      const held = window.framesHeld = {start: performance.now(), ticks: [], tasks: []};
      held.record = entries => {
        for (const task of entries) held.tasks.push([task.startTime, task.startTime + task.duration]);
      };
      held.observer = new PerformanceObserver(list => held.record(list.getEntries()));
      held.observer.observe({type: "longtask"});
      window.startReacts = window.soak.reacts;
      window.beginRenderAudit();
      function frame(t) {
        held.ticks.push(t);
        window.frameHandle = requestAnimationFrame(frame);
      }
      window.frameHandle = requestAnimationFrame(frame);
    });
    const start = performance.now();
    let i = 0;
    while (performance.now() - start < ms) {
      const t = (performance.now() - start) / 350;
      i++;
      await page.mouse.move(x - 65 * (1 - Math.cos(t)), y - 55 * Math.sin(t));
    }
    await page.mouse.move(x - 80, y - 46, {steps: 8});
    const held = await page.evaluate(severeMs => {
      cancelAnimationFrame(window.frameHandle);
      const end = performance.now(), held = window.framesHeld;
      const renderAudit = held.finish();
      delete window.framesHeld;
      held.record(held.observer.takeRecords());
      held.observer.disconnect();
      // Keep P95 on complete rAF intervals. Also screen the time to the
      // first frame and from the last frame to the end of this gesture.
      const ticks = [held.start, ...held.ticks, end];
      const gaps = ticks.slice(1).map((t, i) => Math.max(0, t - ticks[i]));
      const stalls = [];
      let withLongTask = 0;
      gaps.forEach((gap, i) => {
        if (gap < severeMs) return;
        const longTask = held.tasks.some(([a, b]) => a < ticks[i + 1] && b > ticks[i]);
        if (longTask) withLongTask++;
        if (stalls.length < 16) stalls.push({start: ticks[i], gap, longTask});
      });
      return {renderAudit, stalls, frames: gaps.slice(1, -1), maxMs: gaps.reduce((a, b) => Math.max(a, b), 0),
        severe: gaps.filter(ms => ms >= severeMs).length, withLongTask,
        reacts: window.soak.reacts - window.startReacts};
    }, limits.severeMs);
    const heldMs = performance.now() - start;
    workload.orbits++;
    if (workload.orbits === 1) workload.dragMs = heldMs;
    workload.maxMs = Math.max(workload.maxMs, held.maxMs);
    workload.severe += held.severe;
    workload.withLongTask += held.withLongTask;
    held.renderAudit.recentRequests = requests.slice();
    const during = commits - startCommits;
    const sent = waitForDashChange(page, "camera-capture-store");
    await page.mouse.up();
    await sent;
    held.renderAudit.windowBefore = windowBefore;
    held.renderAudit.windowAfter = await windowState();
    for (const state of [windowBefore, held.renderAudit.windowAfter]) {
      if (["normal", "maximized", "fullscreen"].includes(state)) workload.visibleWindowChecks++;
    }
    const stored = await serverCamera(page, before.sceneId);
    held.renderAudit.postRelease = await page.evaluate(() => {
      const gd = document.querySelector("#crystal-graph .js-plotly-plot");
      return {events: window.postRenderAudit(),
        witness: (gd?.__mvFrameWitness || []).slice(-4).map(r => ({
          at: r.at, decision: r.decision, scene: r.scene_id, render: r.render_revision, camera: r.camera_revision,
        }))};
    });
    const after = await readView(page);
    output({phase: "orbit", heldMs, frameMs: stats(held.frames), moves: i + 8, during, sent: commits - startCommits, stored, before, after, ...held});
    assert.equal(during, 0);
    assert.equal(commits - startCommits, 1);
    assert.equal(held.reacts, 0);
    assert.equal(after.sceneId, before.sceneId);
    assert.ok(held.frames.length > 0);
    const keys = ["x", "y", "z"];
    assert.ok(Math.hypot(...keys.map((k, j) => stored.eye[k] - (before.eye[j] ?? before.eye[k]))) > .05);
    for (const [j, k] of keys.entries()) {
      assert.ok(Math.abs(stored.eye[k] - (after.eye[j] ?? after.eye[k])) <= .08);
      assert.ok(Math.abs(stored.center[k] - after.center[k]) <= .08);
    }
    return held.frames;
  }
  await select(names[0]);
  const {journalReads} = await idle(page, settledView, 60);
  assert.equal(journalReads, 0, "healthy idle fetched the HTTP journal");
  await checkpoint("warmup-and-idle");
  const drag = await orbit(30000);
  await checkpoint("drag");
  for (let i = 1; i <= (smoke ? 3 : 100); i++) {
    await select(names[i % 3]);
    if (i % 10 === 0 || i === 3) await checkpoint("switch", {i});
  }
  for (let i = 1; i <= (smoke ? 2 : 50); i++) {
    await select(names[0]);
    await page.locator("#scene-new-tab-btn").click();
    await page.waitForFunction(() => document.querySelectorAll("#scene-tabs .scene-tab-text").length === 4
      && /copy/i.test(document.querySelector("#crystal-graph .js-plotly-plot")?.layout.title.text));
    await settledView(page);
    await page.locator("#scene-tabs .tab").filter({hasText: /copy/i}).locator(".tab-close-x").click();
    await page.waitForFunction(() => document.querySelectorAll("#scene-tabs .scene-tab-text").length === 3);
    await select(names[0]);
    if (i % 10 === 0 || i === 2) await checkpoint("closed", {i});
  }
  for (let i = 1; i <= (smoke ? 1 : 10); i++) {
    const n = await page.evaluate(() => {
      const socket = window.__mattervisFigureSocket;
      window.soak.close = null;
      socket.addEventListener("close", ({code, wasClean}) => {
        window.soak.close = {code, wasClean};
      }, {once: true});
      socket.close(1000, "recovery check");
      return window.__mvCensus.socketsOpened;
    });
    await page.waitForFunction(old => window.__mvCensus.socketsOpened > old
      && window.__mvCensus.socketsOpen === 1 && window.__mattervisFigureFallbackActive === false, n);
    await select(names[i % 3]);
    await checkpoint("recovered", {i});
    // Record protocol errors without truncating the remaining comparison on base.
    const close = await page.evaluate(() => window.soak.close);
    if (close?.code !== 1000 || !close.wasClean) errors.push("close." + i);
  }
  async function cameraAction(action) {
    const scene = await readView(page);
    const pendingAction = page.waitForResponse(response =>
      new URL(response.url()).pathname === "/api/v2/camera/action"
      && response.request().postDataJSON().action === action);
    await page.locator("#canvas-view-" + action).click();
    const result = await pendingAction;
    assert.ok(result.ok());
    assert.equal(result.request().postDataJSON().scene_id, scene.sceneId);
    const state = await page.evaluate(async id =>
      (await fetch("/api/v2/state?scene_id=" + encodeURIComponent(id))).json(), scene.sceneId);
    await page.waitForFunction(({scene_id, camera_revision, projection, camera}) => {
      const gd = document.querySelector("#crystal-graph .js-plotly-plot");
      const render = gd?.layout.meta.mattervis_render;
      const live = gd?._fullLayout?.scene?._scene?.camera;
      const matches = key => ["x", "y", "z"].every((axis, i) =>
        Math.abs((live?.[key]?.[i] ?? live?.[key]?.[axis]) - camera?.[key]?.[axis]) <= .08);
      return matches("eye") && matches("center") && !!live._ortho === (projection === "orthographic")
        && render?.scene_id === scene_id && render.camera_revision === camera_revision
        && document.querySelector("#view-projection input:checked")?.value === projection;
    }, state);
    await settledView(page);
  }
  const start = performance.now(), duration = smoke ? 0 : 600000;
  // Fixed storage outside the page, with room for 500 Hz per 200 s window.
  const early = new Float64Array(100000), late = new Float64Array(100000);
  let nEarly = 0, nLate = 0;
  let round = 0;
  do {
    await select(names[0]);
    // Repeated upward drags can end at the same turntable pole. Compare
    // complete gestures from the same verified pose in both time windows.
    await cameraAction("reset");
    const began = performance.now() - start;
    const samples = await orbit(smoke ? 1500 : 5000);
    const elapsed = performance.now() - start;
    if (elapsed <= duration / 3) {
      early.set(samples, nEarly);
      nEarly += samples.length;
    } else if (began >= duration * 2 / 3 && elapsed <= duration) {
      late.set(samples, nLate);
      nLate += samples.length;
    }
    await select(names[1]);
    const box = await canvas();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    const wheels = smoke ? 4 : 100;
    for (let i = 0; i < wheels; i++) await page.mouse.wheel(0, i < wheels / 2 ? 20 : -20);
    await rightDrag(page, box);
    await page.mouse.up({button: "right"});
    for (const action of ["fit", "reset"]) await cameraAction(action);
    await select(names[2]);
    await checkpoint("mixed", {round: ++round, began, elapsed, frameMs: stats(samples)});
  } while (performance.now() - start < duration);
  errors.push(...problems);
  if (smoke) return {status: errors.length ? "fail" : "smoke_pass", reasons: errors};
  workload.mixedMs = performance.now() - start;
  return assess({workload, drag, early: early.subarray(0, nEarly), late: late.subarray(0, nLate),
    closed, mixed, environment, hidden: await page.evaluate(() => window.soak.hidden), errors});
};
