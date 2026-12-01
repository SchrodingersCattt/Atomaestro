/* Exercise the actual upload, row controls, comparison, cancel, commit and
 * browser download; a separate REST generation supplies the scientific oracle.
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
  const status = page.locator("#disorder-action-status");
  const comparison = page.locator("#disorder-comparison");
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
    const getScenes = async () => (await (await api.get(base + "/api/v2/scenes")).json()).scenes;
    const sceneCount = (await getScenes()).length;
    const exportRef = async revision => {
      const response = await api.get(base + "/api/v2/export/revision", {params: {structure_id: scene.structure, revision}});
      assert.ok(response.ok(), await response.text());
      return response.json();
    };
    const parent = await exportRef(1);
    assert.equal(await rows.nth(1).getAttribute("data-realization"), oracle.candidates[1].realization_id);
    await rows.nth(1).click();
    await panels.nth(1).waitFor({timeout: 90000});
    assert.equal(await panels.nth(0).getAttribute("data-fingerprint"), oracle.input_fingerprint);
    assert.equal(await panels.nth(1).getAttribute("data-fingerprint"), oracle.candidates[1].fingerprint);
    assert.equal(await panels.nth(0).getAttribute("data-camera"), await panels.nth(1).getAttribute("data-camera"));
    const otherLabel = oracle.candidates[0].label;
    await page.locator("#disorder-reference").click();
    const option = page.locator(".dash-dropdown-option, .VirtualizedSelectOption, [role='option']")
      .filter({hasText: otherLabel}).first();
    await option.click();
    await page.waitForFunction(fp => document.querySelector("#disorder-comparison figure")?.dataset.fingerprint === fp,
                               oracle.candidates[0].fingerprint, {timeout: 30000});
    assert.equal(await panels.nth(0).getAttribute("data-camera"), await panels.nth(1).getAttribute("data-camera"));
    assert.notEqual(await panels.nth(0).locator("img").getAttribute("src"), await panels.nth(1).locator("img").getAttribute("src"));
    await page.getByRole("button", {name: "Enlarge comparison"}).click();
    await page.locator(".disorder-comparison-dialog img").nth(1).waitFor();
    await page.screenshot({path: artifactDir + "/comparison.png"});
    await page.keyboard.press("Escape");
    assert.equal((await getScenes()).length, sceneCount);
    await page.locator("#disorder-cancel").click();
    await page.getByText("Candidates cancelled.", {exact: true}).waitFor();
    assert.equal(await rows.count(), 0);
    assert.equal((await getScenes()).length, sceneCount);
    assert.equal((await exportRef(1)).provenance.fingerprint, parent.provenance.fingerprint);

    await page.locator("#disorder-resolve-btn").click();
    await rows.nth(1).click();
    await panels.nth(1).waitFor({timeout: 90000});
    await page.locator("#disorder-commit").click();
    await page.waitForFunction(source => {
      const focus = window.__mvLastCommitFocus;
      const tab = document.querySelector("#scene-tabs .tab--selected, #scene-tabs [aria-selected=true]");
      const id = tab?.closest("[id^=scene-tab-]")?.id || tab?.id;
      return focus?.source_scene_id === source && focus?.revision === 2 && id === "scene-tab-" + focus.result_scene_id;
    }, sceneId, {timeout: 30000});
    assert.equal((await getScenes()).length, sceneCount + 1);
    const committed = await exportRef(2);
    assert.equal(committed.provenance.fingerprint, oracle.candidates[1].fingerprint);
    const download = page.waitForEvent("download");
    await page.locator("#revision-export").click();
    await (await download).saveAs(artifactDir + "/revision.zip");
    fs.writeFileSync(artifactDir + "/expected.json", JSON.stringify(committed));
  } catch (error) {
    await page.screenshot({path: artifactDir + "/failure.png"}).catch(() => {});
    const notes = await Promise.all([status, comparison].map(node => node.textContent({timeout: 1500}).catch(() => "")));
    throw new Error(error.message + "\nWorkbench status: " + notes.join(" / "));
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
