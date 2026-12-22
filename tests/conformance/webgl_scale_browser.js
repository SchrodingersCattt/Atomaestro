/* Screenshots of the standalone WebGL viewer for the physical-scale suite.
 * Args: playwright module, chrome path, html path, output dir, device
 * pixel ratio, JSON steps. A step is {name, zoom, reset}: optional reset
 * (double click, the viewer's own Reset), then wheel zoom to `zoom` times
 * the viewer's fit, then a screenshot of the WebGL canvas alone.
 * Prints one JSON object: {steps: [{name, path, zoom, requested}], css}.
 */
const { chromium } = require(process.argv[2]);
const chrome = process.argv[3];
const html = process.argv[4];
const outDir = process.argv[5];
const dpr = Number(process.argv[6]);
const steps = JSON.parse(process.argv[7]);
const path = require("path");
const { pathToFileURL } = require("url");

// crystal_gl.js: zoom = zoom * exp(-0.0014 * deltaY) for a pixel-mode wheel.
const WHEEL_RATE = 0.0014;
const ZOOM_MIN = 0.08, ZOOM_MAX = 50; // crystal_gl.js clamps zoom to this range
const WHEEL_ATTEMPTS = 6;
// Relative zoom error accepted before the screenshot: 1e-4 of 400 px is far
// below one pixel.
const ZOOM_EPSILON = 1e-4;

async function settle(page) {
  // Two animation frames: the wheel schedules one draw, the next frame
  // guarantees it reached the canvas before the screenshot.
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
}

(async () => {
  const browser = await chromium.launch({
    executablePath: chrome,
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--enable-webgl"],
  });
  const results = [];
  try {
    const context = await browser.newContext({ viewport: { width: 640, height: 640 }, deviceScaleFactor: dpr });
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(String(error)));
    await page.goto(pathToFileURL(html).href);
    const canvas = page.locator("crystal-gl canvas").first();
    await canvas.waitFor({ state: "visible", timeout: 30000 });
    const ready = await page.evaluate(() => {
      const root = document.querySelector("crystal-gl").shadowRoot;
      const canvases = root.querySelectorAll("canvas");
      // Annotation layers are screen-sized by contract; hide them so the
      // screenshot holds structural geometry only.
      canvases[1].style.visibility = "hidden";
      root.querySelector("output").style.visibility = "hidden";
      const message = String(root.querySelector("output").textContent || "");
      return { w: canvases[0].clientWidth, h: canvases[0].clientHeight, message };
    });
    if (/unavailable/i.test(ready.message)) throw new Error("viewer reports: " + ready.message);
    const box = await canvas.boundingBox();
    const cx = Math.round(box.x + box.width / 2);
    const cy = Math.round(box.y + box.height / 2);
    // Record the wheel deltas the page actually receives. Chrome rescales
    // synthetic wheel deltas with the device scale factor, so the zoom is
    // computed from what crystal_gl.js sees, and topped up until it lands.
    await page.evaluate(() => {
      window.__scaleWheel = [];
      window.addEventListener("wheel", (e) => window.__scaleWheel.push(e.deltaY * (e.deltaMode ? 16 : 1)), { capture: true, passive: true });
    });
    let zoom = 1;
    for (const step of steps) {
      if (step.reset) {
        await page.mouse.dblclick(cx, cy);
        zoom = 1;
      }
      if (step.zoom !== undefined) {
        await page.mouse.move(cx, cy);
        for (let attempt = 0; attempt < WHEEL_ATTEMPTS && Math.abs(Math.log(step.zoom / zoom)) > ZOOM_EPSILON; attempt++) {
          const requested = -Math.log(step.zoom / zoom) / WHEEL_RATE;
          await page.evaluate(() => { window.__scaleWheel.length = 0; });
          await page.mouse.wheel(0, requested);
          await settle(page);
          const delivered = await page.evaluate(() => window.__scaleWheel.reduce((a, b) => a + b, 0));
          zoom = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, zoom * Math.exp(-WHEEL_RATE * delivered)));
        }
      }
      await settle(page);
      const file = path.join(outDir, `${step.name}-dpr${dpr}.png`);
      await canvas.screenshot({ path: file });
      // Chrome can drop or round small synthetic wheel deltas at a device
      // scale factor of 2, so report the zoom the viewer actually reached.
      results.push({ name: step.name, path: file, zoom, requested: step.zoom === undefined ? 1 : step.zoom });
    }
    if (errors.length) throw new Error("page errors: " + errors.join("; "));
    process.stdout.write(JSON.stringify({ steps: results, css: ready }));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  process.stderr.write(String(error && error.stack || error) + "\n");
  process.exit(1);
});
