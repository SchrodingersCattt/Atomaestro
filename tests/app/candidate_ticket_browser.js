/* Overlap two comparison clicks. The server holds the first preview in the
 * display worker until the second click cancels that ticket. The page must
 * settle on the second candidate.
 */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {chromium} = require(process.argv[2]);
const [, , , chrome, base, cifPath, artifactDir] = process.argv;

async function main() {
  const browser = await chromium.launch({
    executablePath: chrome, headless: true,
    args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
  });
  const page = await browser.newPage({viewport: {width: 1280, height: 840}});
  const api = page.request;
  const rows = page.locator("#disorder-replicas-list .disorder-row");
  const panels = page.locator("#disorder-comparison figure");
  page.setDefaultTimeout(30000);
  try {
    await page.goto(base, {waitUntil: "domcontentloaded"});
    await page.waitForFunction(() => {
      const gd = document.querySelector("#crystal-graph .js-plotly-plot");
      return gd?._fullLayout?.scene?._scene?.glplot && gd.data?.length;
    }, null, {timeout: 90000});
    const upload = page.waitForResponse(resp => resp.url().endsWith("/api/v2/upload") && resp.request().method() === "POST");
    await page.setInputFiles("#scene-cif-upload-input", cifPath);
    const uploaded = await (await upload).json();
    const sceneId = uploaded.scene_id;
    assert.ok(sceneId);
    await page.waitForFunction(id => {
      const graph = document.querySelector("#crystal-graph .js-plotly-plot");
      return graph?.layout?.meta?.mattervis_render?.scene_id === id && graph.data.length > 1;
    }, sceneId, {timeout: 90000});
    const scene = await (await api.get(base + "/api/v2/state", {params: {scene_id: sceneId}})).json();
    const jobRoute = base + "/api/v2/operate/disorder-candidates";
    const created = await api.post(jobRoute, {
      data: {scene_id: sceneId, structure_id: scene.structure, expected_revision: 1, method: "enumerate", count: 2},
    });
    assert.ok(created.ok(), await created.text());
    const apiJob = await created.json();
    await page.locator("#operation-panel-toggle").click();
    await page.locator("#disorder-resolve-count").fill("2");
    await page.locator("#disorder-resolve-count").press("Tab");
    await page.locator("#disorder-resolve-btn").click();
    await rows.nth(1).waitFor({timeout: 60000});
    const generated = await (await api.get(jobRoute + "/" + apiJob.job_id)).json();
    assert.equal(generated.status, "ready", JSON.stringify(generated));
    const oracle = generated.result;
    assert.equal(await rows.nth(1).getAttribute("data-realization"), oracle.candidates[1].realization_id);
    assert.equal(await rows.nth(0).getAttribute("data-realization"), oracle.candidates[0].realization_id);
    const holding = artifactDir + "/comparison-holding";
    const deadline = Date.now() + 60000;
    const firstClick = rows.nth(1).click();
    while (!fs.existsSync(holding)) {
      if (Date.now() > deadline) throw new Error("first comparison never entered the worker");
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    await firstClick;
    const secondId = await rows.nth(0).getAttribute("data-replica-id");
    await rows.nth(0).click();
    await panels.nth(1).waitFor({timeout: 90000});
    const shown = await panels.nth(1).getAttribute("data-fingerprint");
    assert.equal(shown, oracle.candidates[0].fingerprint);
    assert.notEqual(shown, oracle.candidates[1].fingerprint);
    fs.writeFileSync(artifactDir + "/ticket-browser.json", JSON.stringify({
      shown,
      secondId,
      firstFingerprint: oracle.candidates[1].fingerprint,
      secondFingerprint: oracle.candidates[0].fingerprint,
    }));
  } catch (error) {
    await page.screenshot({path: artifactDir + "/failure.png"}).catch(() => {});
    const note = await page.locator("#disorder-comparison").textContent({timeout: 1500}).catch(() => "");
    throw new Error(error.message + "\nComparison: " + note);
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
