/* Camera controls after a single-point structure opens in the viewer.
 * Args: playwright module, chrome path, base url.
 */
const { chromium } = require(process.argv[2]);
const chrome = process.argv[3];
const base = process.argv[4];

function fail(message) {
  throw new Error(message);
}

async function graphReady(page) {
  await page.waitForFunction(() => {
    const gd = document.querySelector("#crystal-graph .js-plotly-plot");
    const scene = gd && gd._fullLayout && gd._fullLayout.scene && gd._fullLayout.scene._scene;
    const eye = gd && gd.layout && gd.layout.scene && gd.layout.scene.camera && gd.layout.scene.camera.eye;
    return !!(scene && scene.glplot && gd.data && gd.data.length && eye);
  }, null, { timeout: 90000 });
}

/* Painted camera, banners, and the server camera for the painted scene. */
async function readView(page) {
  return page.evaluate(async () => {
    const gd = document.querySelector("#crystal-graph .js-plotly-plot");
    const camera = gd && gd.layout && gd.layout.scene && gd.layout.scene.camera;
    const eye = camera && camera.eye;
    const live = gd && gd._fullLayout && gd._fullLayout.scene && gd._fullLayout.scene._scene
      && gd._fullLayout.scene._scene.camera;
    const meta = gd && gd.layout && gd.layout.meta && gd.layout.meta.mattervis_render;
    const sceneId = meta && meta.scene_id ? String(meta.scene_id) : "";
    const banner = document.querySelector("#status-banner");
    const dashError = document.querySelector(".dash-error, .error-container");
    let server = null;
    if (sceneId) {
      try {
        const response = await fetch("/api/v2/state?scene_id=" + encodeURIComponent(sceneId), {cache: "no-store"});
        const data = await response.json();
        const serverEye = data.camera && data.camera.eye;
        server = {
          eye: serverEye ? {x: Number(serverEye.x), y: Number(serverEye.y), z: Number(serverEye.z)} : null,
          revision: Number(data.camera_revision || 0),
          projection: String(data.projection || ""),
        };
      } catch (error) {
        server = null;
      }
    }
    return {
      eye: eye ? { x: Number(eye.x), y: Number(eye.y), z: Number(eye.z) } : null,
      banner: banner ? String(banner.textContent || "") : "",
      dashError: dashError ? String(dashError.textContent || "") : "",
      sceneId,
      paintedRevision: meta ? Number(meta.camera_revision || 0) : null,
      ortho: !!(live && live._ortho),
      server,
    };
  });
}

function errorShown(view, label) {
  if (view.dashError) return label + " dash error: " + view.dashError;
  if (/IndexError|camera error|could not be restored|relayout failed/i.test(view.banner)) {
    return label + " status: " + view.banner;
  }
  return "";
}

function unhealthy(view, label) {
  const error = errorShown(view, label);
  if (error) return error;
  if (!view.eye) return label + " missing eye";
  const values = [view.eye.x, view.eye.y, view.eye.z];
  if (values.some((value) => !Number.isFinite(value))) return label + " non-finite eye";
  return "";
}

function assertHealthy(view, label) {
  const problem = unhealthy(view, label);
  if (problem) fail(problem);
}

/* Wait for the action to land, then watch for errors.
 *
 * ``applied`` is a positive completion signal: the server holds the new
 * camera, or the painted frame carries the new revision or projection.
 * Polling only for "no error" would return on the first sample, before
 * an asynchronous IndexError or relayout banner can appear. After the
 * signal, every sample in the ``quiet`` window must stay healthy. */
async function settleHealthy(page, label, applied, {timeout = 10000, quiet = 400} = {}) {
  const started = Date.now();
  let view = await readView(page);
  while (!applied(view)) {
    const error = errorShown(view, label);
    if (error) fail(error + " after " + (Date.now() - started) + "ms");
    if (Date.now() - started > timeout) {
      fail(label + " did not apply within " + timeout + "ms: " + JSON.stringify(view));
    }
    await page.waitForTimeout(50);
    view = await readView(page);
  }
  const landed = Date.now();
  assertHealthy(view, label + " applied after " + (landed - started) + "ms");
  do {
    await page.waitForTimeout(50);
    assertHealthy(await readView(page), label + " +" + (Date.now() - landed) + "ms after apply");
  } while (Date.now() - landed < quiet);
}

function moved(before, after) {
  if (!after) return false;
  if (!before) return true;
  return Math.hypot(after.x - before.x, after.y - before.y, after.z - before.z) > 0.05;
}

/* A drag does not bump camera_revision; the capture reaching the server does. */
async function dragAndSettle(page, label) {
  const before = await readView(page);
  await drag(page);
  await settleHealthy(page, label, (view) => !!(
    view.sceneId === before.sceneId
    && view.server
    && moved(before.server && before.server.eye, view.server.eye)
  ));
}

/* Reset advances camera_revision on the server; the frame must carry it. */
async function resetAndSettle(page, label, quiet) {
  const before = await readView(page);
  const floor = before.server ? before.server.revision : 0;
  await page.locator("#view-reset").click();
  await settleHealthy(page, label, (view) => !!(
    view.server
    && view.server.revision > floor
    && view.paintedRevision !== null
    && view.paintedRevision >= view.server.revision
  ), {quiet});
}

async function projectAndSettle(page, mode) {
  await page.locator(`#view-projection input[value='${mode}']`).click();
  await settleHealthy(page, mode, (view) => !!(
    view.server
    && view.server.projection === mode
    && view.ortho === (mode === "orthographic")
  ));
}

async function drag(page) {
  const box = await page.locator("#crystal-graph canvas").first().boundingBox();
  if (!box) fail("graph has no box");
  const x = box.x + box.width * 0.55;
  const y = box.y + box.height * 0.45;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + 80, y + 36, { steps: 8 });
  await page.mouse.up();
}

async function main() {
  const browser = await chromium.launch({
    headless: process.env.MV_HEADED !== "1",
    executablePath: chrome,
    args: ["--use-gl=angle", "--use-angle=swiftshader"],
  });
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  try {
    await page.goto(base, { waitUntil: "domcontentloaded" });
    await graphReady(page);
    assertHealthy(await readView(page), "initial");
    await dragAndSettle(page, "after drag");
    await dragAndSettle(page, "second drag");
    // 700 ms was the original settle time after a reset.
    await resetAndSettle(page, "after reset", 700);
    await resetAndSettle(page, "second reset", 400);
    const tabs = page.locator("#scene-tabs .tab");
    if (await tabs.count() < 2) fail("expected two scenes");
    const firstScene = (await readView(page)).sceneId;
    if (!firstScene) fail("painted frame has no scene id");
    await tabs.nth(1).click();
    await graphReady(page);
    // graphReady also holds for the previous frame; the scene id is the switch.
    await settleHealthy(page, "second scene", (view) => !!view.sceneId && view.sceneId !== firstScene, {quiet: 50});
    await dragAndSettle(page, "second scene drag");
    await tabs.nth(0).click();
    await graphReady(page);
    await settleHealthy(page, "returned scene", (view) => view.sceneId === firstScene, {quiet: 50});
    await projectAndSettle(page, "orthographic");
    await projectAndSettle(page, "perspective");
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error && error.stack ? error.stack : String(error));
  process.exit(1);
});
