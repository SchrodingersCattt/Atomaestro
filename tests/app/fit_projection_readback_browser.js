/* Read the fitted camera back after a figure rebuild, a tab roundtrip, and Reset.
 * Args: playwright module, chrome path, base url, screenshot directory.
 */
const { chromium } = require(process.argv[2]);
const {setControl} = require("./fit_display_controls");
const chrome = process.argv[3];
const base = process.argv[4];
const outDir = process.argv[5];

function fail(message) {
  throw new Error(message);
}

async function graphReady(page) {
  await page.waitForFunction(() => {
    const gd = document.querySelector("#crystal-graph .js-plotly-plot");
    const scene = gd && gd._fullLayout && gd._fullLayout.scene && gd._fullLayout.scene._scene;
    const render = gd?.layout?.meta?.mattervis_render;
    const controls = JSON.parse(document.querySelector("#scene-controls-scene")?.textContent || "{}");
    return !!(scene?.glplot && gd.data?.length && render?.scene_id === controls.scene_id && controls.scene_id);
  }, null, { timeout: 90000 });
}

const layoutSnapshotSource = `function layoutSnapshot() {
  const gd = document.querySelector("#crystal-graph .js-plotly-plot");
  const layout = gd && gd._fullLayout && gd._fullLayout.scene;
  const gl = layout && layout._scene && (layout._scene.camera || (layout._scene.glplot && layout._scene.glplot.camera));
  const render = gd && gd.layout && gd.layout.meta && gd.layout.meta.mattervis_render;
  if (!layout || !gl || !gl.eye || !layout.aspectratio || !layout.xaxis) return null;
  function vec(value) {
    const x = value.x !== undefined ? Number(value.x) : Number(value[0]);
    const y = value.y !== undefined ? Number(value.y) : Number(value[1]);
    const z = value.z !== undefined ? Number(value.z) : Number(value[2]);
    return [x, y, z];
  }
  function span(range) {
    return Math.abs(Number(range[1]) - Number(range[0]));
  }
  return {
    eye: vec(gl.eye),
    aspect: Number(layout.aspectratio.x),
    spans: [span(layout.xaxis.range), span(layout.yaxis.range), span(layout.zaxis.range)],
    revision: render ? Number(render.render_revision) : null,
  };
}`;

async function readLayout(page) {
  return page.evaluate(() => window.__mvFitSnapshot());
}

async function showScene(page, sceneId) {
  await page.locator("#scene-tab-" + sceneId).click({timeout: 20000});
  await page.waitForFunction((id) => {
    const gd = document.querySelector("#crystal-graph .js-plotly-plot");
    const render = (gd && gd.layout && gd.layout.meta && gd.layout.meta.mattervis_render)
      || (gd && gd._fullLayout && gd._fullLayout.meta && gd._fullLayout.meta.mattervis_render);
    const live = gd && gd._fullLayout && gd._fullLayout.scene && gd._fullLayout.scene._scene;
    const selected = document.getElementById("scene-tab-" + id);
    const controls = JSON.parse(document.querySelector("#scene-controls-scene")?.textContent || "{}");
    return !!(controls.scene_id === id && selected?.matches(".tab--selected, [aria-selected=true]") &&
      window.MatterVisCurrentScene?.() === id && render?.scene_id === id &&
      live && live.glplot && gd.data && gd.data.length);
  }, sceneId, { timeout: 20000 });
}

async function setChecked(page, value, want) {
  const box = page.locator(`#display-options input[value='${value}']`);
  if (!(await box.count())) return;
  if (await box.isDisabled()) return;
  if ((await box.isChecked()) === want) return;
  await box.locator("xpath=ancestor::label[1]").click();
  await page.waitForFunction(({value, want}) => {
    const node = document.querySelector(`#display-options input[value='${value}']`);
    return !node || node.checked === want;
  }, {value, want}, {timeout: 10000});
}

async function fit(page, projection, boundary) {
  const state = await page.evaluate(async ({projection, boundary}) => {
    const gd = document.querySelector("#crystal-graph .js-plotly-plot");
    const response = await fetch("/api/v2/state", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        scene_id: gd.layout.meta.mattervis_render.scene_id,
        display_mode: "unit_cell",
        display_options: boundary ? ["unit_cell_box"] : [],
        projection,
      }),
    });
    if (!response.ok) throw new Error("Fit setup failed: " + await response.text());
    return response.json();
  }, {projection, boundary});
  // The REST write already chose the axes and boundary. Clicking an old copy
  // of the checklist while Dash is acknowledging that write can toggle it back.
  const setup = {id: state.scene_id, revision: state.render_revision, projection, boundary};
  try {
    await page.waitForFunction(({id, revision, projection, boundary}) => {
      const gd = document.querySelector("#crystal-graph .js-plotly-plot");
      const controls = JSON.parse(document.querySelector("#scene-controls-scene")?.textContent || "{}");
      const gl = gd?._fullLayout?.scene?._scene?.camera;
      const axes = document.querySelector("#display-options input[value='axes']");
      const box = document.querySelector("#display-options input[value='unit_cell_box']");
      return controls.scene_id === id && controls.render_revision >= revision
        && gd?.layout?.meta?.mattervis_render?.scene_id === id
        && gl && Boolean(gl._ortho) === (projection === "orthographic")
        && axes && !axes.checked && box && !box.disabled && box.checked === boundary;
    }, setup, {timeout: 20000});
  } catch (error) {
    const observed = await page.evaluate(async id => {
      const {scene_id, render_revision, projection, display_mode, display_options} =
        await fetch("/api/v2/state?scene_id=" + encodeURIComponent(id)).then(r => r.json());
      return {
        state: {scene_id, render_revision, projection, display_mode, display_options},
        controls: JSON.parse(document.querySelector("#scene-controls-scene")?.textContent || "{}"),
        camera: window.__mvFitSnapshot(),
        checked: Array.from(document.querySelectorAll("#display-options input:checked"), node => node.value),
      };
    }, setup.id);
    throw new Error(error.message + " Fit setup " + JSON.stringify({setup, observed}));
  }
  const pending = page.waitForResponse((response) => response.url().includes("/api/v2/camera/action"), {timeout: 20000});
  await page.locator("#canvas-view-fit").click();
  const action = await (await pending).json();
  const serverEye = action.camera && action.camera.eye;
  const expected = {
    eyeVec: [Number(serverEye.x), Number(serverEye.y), Number(serverEye.z)],
    scale: Number(action.camera_aspect_scale || action.scale || 0),
  };
  expected.eye = Math.hypot(...expected.eyeVec);
  const stateScale = await page.evaluate(async () => {
    const gd = document.querySelector("#crystal-graph .js-plotly-plot");
    const sceneId = gd.layout.meta.mattervis_render.scene_id;
    const state = await fetch("/api/v2/state?scene_id=" + encodeURIComponent(sceneId)).then((response) => response.json());
    return Number(state.camera_aspect_scale || 1);
  });
  expected.scale = stateScale;
  await page.waitForFunction((target) => {
    const shot = window.__mvFitSnapshot();
    if (!shot) return false;
    const got = Math.hypot(shot.eye[0] - target.eyeVec[0], shot.eye[1] - target.eyeVec[1], shot.eye[2] - target.eyeVec[2]);
    if (!(got / Math.max(target.eye, 1e-6) < 0.02)) return false;
    const base = shot.spans[0] / Math.max(...shot.spans);
    return Math.abs(shot.aspect - target.scale * base) / Math.max(target.scale * base, 1e-6) < 0.01;
  }, expected, {timeout: 20000});
  return readLayout(page);
}

async function fitWhileSidebarEchoIsInFlight(page, sceneId) {
  const url = base + "/api/v2/state?scene_id=" + encodeURIComponent(sceneId);
  // Unchanged controls no longer echo on a poll. Start with Axes off
  // so the REST write below must deliver a real display-options change.
  await setControl(page, outDir, sceneId, "axes", false);
  const before = await (await page.request.get(url)).json();
  const axisScale = before.axis_scale === 0.3 ? 0.4 : 0.3;
  const callbacks = "**/_dash-update-component*";
  function isEcho(request) {
    if (request.method() !== "POST" || !request.url().includes("/_dash-update-component")) return false;
    const body = request.postDataJSON();
    return body.output.includes("agent-state-store.data")
      && body.inputs.some(input => input.id === "scene-tabs" && input.value === sceneId)
      && body.changedPropIds.includes("display-options.value")
      && !body.changedPropIds.includes("scene-tabs.value")
      && body.inputs.some(input => input.id === "axis-scale-slider" && input.value === axisScale)
      && body.inputs.some(input => input.id === "display-options" && input.value.includes("axes"));
  }

  // A REST edit causes Dash to fill the sidebar and then echo those values.
  // Deliver that actual capture request after the next REST edit has committed.
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  const hold = async route => {
    if (isEcho(route.request())) await gate;
    await route.continue();
  };
  await page.route(callbacks, hold);
  try {
    const pending = page.waitForRequest(isEcho, {timeout: 20000});
    const refreshed = await page.request.post(base + "/api/v2/state", {
      data: {scene_id: sceneId, axis_scale: axisScale, display_options: ["axes", "hydrogens", "unit_cell_box"]},
    });
    if (!refreshed.ok()) fail("Could not prepare the sidebar echo: " + await refreshed.text());
    const echo = await pending;
    const committed = page.waitForResponse(response => response.url().endsWith("/api/v2/state")
      && response.request().method() === "POST", {timeout: 20000});
    const delivered = page.waitForResponse(response => response.request() === echo, {timeout: 20000});
    const fitted = fit(page, "orthographic", true);
    await committed;
    release();
    const [shot, receipt] = await Promise.all([fitted, delivered]);
    if (!receipt?.ok()) fail("Dash did not acknowledge its sidebar echo");
    const state = await (await page.request.get(url)).json();
    if (state.display_options.length !== 1 || state.display_options[0] !== "unit_cell_box") {
      fail("Late sidebar echo changed the Fit controls: " + JSON.stringify(state.display_options));
    }
    return shot;
  } finally {
    release();
    await page.unroute(callbacks, hold);
  }
}

async function toggleLabels(page) {
  const before = await page.evaluate(async () => {
    const gd = document.querySelector("#crystal-graph .js-plotly-plot");
    if (!gd.__mvAfterPlotBound) {
      gd.__mvAfterPlotBound = true;
      gd.on("plotly_afterplot", () => {
        window.__mvAfterPlot = (window.__mvAfterPlot || 0) + 1;
      });
    }
    const state = await fetch("/api/v2/state").then((response) => response.json());
    return {revision: Number(state.render_revision || 0), plot: window.__mvAfterPlot || 0};
  });
  const box = page.locator("#display-options input[value='labels']");
  const expected = await readLayout(page);
  await setChecked(page, "labels", !(await box.isChecked()));
  let matched = null;
  for (let attempt = 0; attempt < 80; attempt += 1) {
    matched = await page.evaluate(async (previous) => {
      const state = await fetch("/api/v2/state").then((response) => response.json());
      const shot = window.__mvFitSnapshot();
      if (!shot || !(Number(state.render_revision || 0) > previous.revision)) return null;
      const ok = previous.spans.every((span, index) => Math.abs(shot.spans[index] - span) / Math.max(Math.abs(span), 1e-6) < 0.01);
      return ok ? shot : null;
    }, {revision: before.revision, spans: expected.spans});
    if (matched) break;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  if (!matched) fail("fitted frame did not survive the figure rebuild");
  return readLayout(page);
}

async function main() {
  const browser = await chromium.launch({
    executablePath: chrome,
    headless: true,
    args: ["--use-gl=angle", "--use-angle=swiftshader", "--ignore-gpu-blocklist"],
  });
  const page = await browser.newPage({viewport: {width: 1280, height: 800}});
  try {
    await page.addInitScript(layoutSnapshotSource + "\nwindow.__mvFitSnapshot = layoutSnapshot;");
    await page.goto(base, {waitUntil: "domcontentloaded"});
    await graphReady(page);
    const catalog = await (await page.request.get(base + "/api/v2/scenes")).json();
    const [source, alternate] = catalog.scenes;
    if (!source || !alternate) fail("Fit readback requires two independent scene tabs");
    const sceneId = source.id;
    await showScene(page, sceneId);
    const fitted = await fitWhileSidebarEchoIsInFlight(page, sceneId);
    const boundaryOn = await page.evaluate(() => {
      const box = document.querySelector("#display-options input[value='unit_cell_box']");
      return !!(box && box.checked);
    });
    const reacted = await toggleLabels(page);
    await showScene(page, alternate.id);
    await showScene(page, sceneId);
    await page.waitForFunction((expected) => {
      const shot = window.__mvFitSnapshot();
      if (!shot) return false;
      return expected.every((span, index) => Math.abs(shot.spans[index] - span) / Math.max(Math.abs(span), 1e-6) < 0.01);
    }, fitted.spans, {timeout: 20000});
    const returned = await readLayout(page);
    const pendingReset = page.waitForResponse((response) => response.url().includes("/api/v2/camera/action"), {timeout: 20000});
    await page.locator("#canvas-view-reset").click();
    await pendingReset;
    let stableReset = null;
    let previousReset = null;
    for (let attempt = 0; attempt < 80; attempt += 1) {
      const shot = await page.evaluate(async (fittedEye) => {
        const state = await fetch("/api/v2/state").then((response) => response.json());
        const gd = document.querySelector("#crystal-graph .js-plotly-plot");
        const shot = window.__mvFitSnapshot();
        if (!shot || !gd) return null;
        if (!(Number(state.camera_aspect_scale || 1) === 1 && !state.fit_axis_ranges)) return null;
        if (gd.__mvFittedRestoring) return null;
        const delta = Math.hypot(shot.eye[0] - fittedEye[0], shot.eye[1] - fittedEye[1], shot.eye[2] - fittedEye[2]);
        const length = Math.hypot(fittedEye[0], fittedEye[1], fittedEye[2]);
        if (!(delta / Math.max(length, 1e-6) > 0.02 && Math.abs(shot.aspect - 1) < 0.01 && shot.spans[0] > 1)) return null;
        return shot;
      }, fitted.eye);
      if (shot && previousReset && JSON.stringify(shot) === JSON.stringify(previousReset)) {
        stableReset = shot;
        break;
      }
      previousReset = shot;
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    if (!stableReset) fail("reset pose did not stay painted");
    await page.evaluate(() => new Promise((resolve) => {
      requestAnimationFrame(() => requestAnimationFrame(resolve));
    }));
    const reset = await readLayout(page);
    const beforeShot = await page.evaluate(() => window.__mvFitSnapshot());
    await page.screenshot({path: `${outDir}/reset.png`});
    const afterShot = await page.evaluate(() => window.__mvFitSnapshot());
    if (JSON.stringify(beforeShot) !== JSON.stringify(afterShot)) {
      fail("reset shutter moved " + JSON.stringify({beforeShot, afterShot}));
    }
    const plot = await page.evaluate(() => {
      const canvas = document.querySelector("#crystal-graph canvas");
      const rect = canvas.getBoundingClientRect();
      const bar = document.getElementById("mv-status-bar");
      const controls = document.getElementById("canvas-view-fit");
      const limits = [rect.bottom];
      if (bar) limits.push(bar.getBoundingClientRect().top);
      if (controls) limits.push(controls.getBoundingClientRect().top);
      const bottom = Math.min.apply(null, limits);
      const extra = {"perf-log-panel": 24};
      return {
        plot: {x: rect.x, y: rect.y, width: rect.width, height: Math.max(1, bottom - rect.y)},
        chrome: ["compact-toggle-left-panel", "canvas-view-reset", "canvas-view-fit", "mv-status-bar", "mv-render-status", "perf-log-panel"].map((id) => {
          const node = document.getElementById(id);
          if (!node) return null;
          const rect = node.getBoundingClientRect();
          const pad = extra[id] || 0;
          return {x: rect.x - pad, y: rect.y - pad, width: rect.width + 2 * pad, height: rect.height + 2 * pad};
        }).filter(Boolean),
      };
    });
    await setChecked(page, "labels", false);
    await setChecked(page, "unit_cell_box", false);
    const cluster = await fit(page, "orthographic", false);
    const boundaryOff = await page.evaluate(() => {
      const box = document.querySelector("#display-options input[value='unit_cell_box']");
      return !!(box && box.checked);
    });
    const clusterReact = await toggleLabels(page);
    const status = await page.evaluate(() => {
      const node = document.getElementById("mv-render-status");
      return {
        status: node && !node.hidden ? String(node.textContent || "") : "",
        postcondition: (window.__mv_camera_diag && window.__mv_camera_diag.lastPostcondition) || null,
      };
    });
    console.log(JSON.stringify({
      fitted, reacted, returned, reset, cluster, clusterReact,
      file: "reset.png",
      plot: plot.plot,
      chrome: plot.chrome,
      status: status.status,
      postcondition: status.postcondition,
      boundaryOn,
      boundaryOff,
    }));
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error && error.stack ? error.stack : String(error));
  process.exit(1);
});
