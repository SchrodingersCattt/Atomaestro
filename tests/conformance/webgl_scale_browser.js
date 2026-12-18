/* Screenshots of the standalone WebGL viewer for the physical-scale suite.
 * Args: playwright module, chrome path, html path, output dir, device
 * pixel ratio, JSON steps. A step is {name, zoom, reset}: optional reset
 * (double click, the viewer's own Reset), then wheel zoom to `zoom` times
 * the viewer's fit, then a screenshot of the WebGL canvas alone.
 * Prints one JSON object: {steps: [{name, path, zoom}], css: {w, h}}.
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
    let zoom = 1;
    for (const step of steps) {
      if (step.reset) {
        await page.mouse.dblclick(cx, cy);
        zoom = 1;
      }
      if (step.zoom !== undefined && Math.abs(step.zoom - zoom) > 1e-12) {
        await page.mouse.move(cx, cy);
        await page.mouse.wheel(0, -Math.log(step.zoom / zoom) / WHEEL_RATE);
        zoom = step.zoom;
      }
      await settle(page);
      const file = path.join(outDir, `${step.name}-dpr${dpr}.png`);
      await canvas.screenshot({ path: file });
      results.push({ name: step.name, path: file, zoom });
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
