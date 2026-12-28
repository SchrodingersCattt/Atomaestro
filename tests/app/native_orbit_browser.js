const assert = require("node:assert/strict");

// Exercise the installed dcc.Graph listener, including its asynchronous
// figure-prop writeback. Do not replace Plotly's renderer or the frame gate.
module.exports = async function nativeOrbit(page, {settledView, waitForDashChange, readView, serverCamera}) {
  await settledView(page);
  await page.waitForFunction(() => {
    const gd = document.querySelector("#crystal-graph .js-plotly-plot");
    return gd?.__mvDeliveredFrame && !gd.__mvRenderQueueState?.running &&
      window.__mattervisFigureFallbackActive === false;
  });
  const before = await readView(page);
  const box = await page.locator("#crystal-graph canvas").first().boundingBox();
  let commits = 0;
  page.on("request", req => {
    if (new URL(req.url()).pathname === "/_dash-update-component" &&
        req.postDataJSON()?.changedPropIds?.includes("camera-capture-store.data")) commits++;
  });
  await page.evaluate(() => {
    const gd = document.querySelector("#crystal-graph .js-plotly-plot");
    const audit = window.orbitAudit = {calls: [], live: 0, frames: 0};
    Plotly.react = new Proxy(Plotly.react, {
      apply(target, receiver, args) {
        const graph = typeof args[0] === "string" ? document.getElementById(args[0]) : args[0];
        if (graph === gd) audit.calls.push(new Error().stack);
        return Reflect.apply(target, receiver, args);
      },
    });
    gd.on("plotly_relayouting", data => {
      if (data["scene.camera.eye"]) audit.live++;
    });
    gd.on("plotly_beforeplot", () => { if (gd.__mvInsideFrameReact) audit.frames++; });
  });
  const x = box.x + box.width * .62, y = box.y + box.height * .48;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x - 65, y - 45, {steps: 6});
  await page.evaluate(async () => {
    const gd = document.querySelector("#crystal-graph .js-plotly-plot");
    const camera = gd._fullLayout.scene._scene.getCamera();
    // The whole pose. With the eye alone Plotly takes ``up`` from before the
    // drag, which turns the view, and the app then restores the held pose.
    await Plotly.relayout(gd, {
      "scene.camera.eye": camera.eye, "scene.camera.up": camera.up, "scene.camera.center": camera.center,
    });
  });
  const middle = await readView(page);
  await page.mouse.move(x - 90, y - 55, {steps: 3});
  const held = await page.evaluate(() => window.orbitAudit);
  const during = commits;
  const saved = waitForDashChange(page, "camera-capture-store");
  await page.mouse.up();
  await saved;
  const stored = await serverCamera(page, before.sceneId);
  const after = await readView(page);
  console.log(JSON.stringify({before, middle, held, during, commits, stored, after}));
  assert.deepEqual(held.calls, []);
  assert.equal(held.frames, 0);
  assert.ok(held.live > 0);
  assert.equal(during, 0);
  assert.equal(commits, 1);
  assert.equal(after.sceneId, before.sceneId);
  const axes = ["x", "y", "z"];
  const delta = (a, b) => Math.hypot(...axes.map((k, j) => (a[j] ?? a[k]) - (b[j] ?? b[k])));
  assert.ok(delta(before.eye, middle.eye) > .05);
  assert.ok(delta(middle.eye, after.eye) > .05);
  assert.ok(delta(stored.eye, after.eye) <= .08);
  assert.ok(delta(stored.center, after.center) <= .08);
};
