/* Upload the exact MCK pair and choose a state from the actual statistical model. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require(process.argv[2]);
const [, , , chrome, base, directory, posesPath] = process.argv;

async function main() {
    const browser = await chromium.launch({executablePath: chrome, headless: true,
        args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"]});
    const page = await browser.newPage({viewport: {width: 1440, height: 900}, acceptDownloads: true});
    page.setDefaultTimeout(45000);
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    const cap = page.locator("#science-capability"), box = page.locator("#science-result");
    async function run(name) {
        assert.equal(await cap.inputValue(), name);
        const jobs = base + "/api/v2/science/jobs";
        let request, submission, job, manifest;
        try {
            const [response] = await Promise.all([
                page.waitForResponse(r => r.url() === jobs && r.request().method() === "POST"),
                page.locator("#science-run").click(),
            ]);
            request = response.request().postDataJSON();
            submission = await response.json();
            assert.equal(response.status(), 202, JSON.stringify(submission));
            // The UI re-enables Run after both successful and failed jobs.
            await page.waitForFunction(() => !document.getElementById("science-run").disabled, null, {timeout: 60000});
            job = await (await page.request.get(jobs + "/" + submission.job_id)).json();
            assert.equal(job.status, "ready", job.error);
            const id = job.result.artifact_id;
            const artifact = await page.request.get(base + "/api/v2/science/artifacts/" + id);
            manifest = await artifact.json();
            assert.ok(artifact.ok(), JSON.stringify(manifest));
            assert.equal(await box.getAttribute("data-artifact"), id);
            assert.equal(await box.getAttribute("data-capability"), name);
            return manifest;
        } catch (error) {
            if (!job && submission?.job_id) {
                job = await (await page.request.get(jobs + "/" + submission.job_id)).json();
            }
            const status = await page.locator("#science-status").textContent();
            const evidence = {capability: name, status, pageErrors: errors, request, submission, job, manifest: manifest ?? job?.result};
            fs.writeFileSync(path.join(directory, "science-failure.json"), JSON.stringify(evidence, null, 2));
            console.error({capability: name, status, pageErrors: errors, jobStatus: job?.status, jobError: job?.error});
            throw error;
        }
    }
    try {
        await page.goto(base, {waitUntil: "domcontentloaded"});
        await page.waitForFunction(() => window.MatterVisCurrentScene?.() && document.getElementById("science-open"));
        await page.locator("#science-open").click();
        await page.waitForFunction(() => document.querySelector("#science-capability")?.options.length > 0);
        await cap.selectOption("inspect_periodic_bundle");
        await page.getByLabel("Structure file", {exact:true}).setInputFiles(path.join(directory, "structure.cif"));
        await page.getByLabel("Matching MolCrysKit JSON", {exact:true}).setInputFiles(path.join(directory, "structure.json"));
        await page.getByRole("button", {name:"Use paired files"}).click();
        await page.waitForFunction(() => Boolean(document.getElementById("science-parameter-sidecar_base64").value));
        const bundle = await run("inspect_periodic_bundle");
        assert.equal(bundle.status, "reported");
        assert.deepEqual(bundle.data.winding_cycles, [[1, 0, 0], [1, 0, 0]]);
        await page.waitForFunction(() => document.querySelector(".science-native-result img")?.naturalWidth === 440);
        await box.getByLabel("Inspect chain").selectOption("1");
        assert.ok((await box.locator(".science-native-result ul").innerText()).includes("chain1:repeat1"));
        await box.locator(".science-native-result").screenshot({path:path.join(directory,"periodic-graph.png")});
        const downloading = page.waitForEvent("download");
        await box.getByRole("link", {name:"Archive ZIP"}).click();
        await (await downloading).saveAs(path.join(directory,"checked.zip"));
        await cap.selectOption("construct_statistical_disorder");
        const params = JSON.parse(fs.readFileSync(posesPath, "utf-8"));
        params.poses[0].anchor_fractional = [0, 0, 0];
        // Paste immediately after opening, before the native toggle event.
        // The queued event must leave the entered recipe intact.
        const entered = await page.evaluate(async recipe => {
            const details = document.getElementById("science-json-editor"), raw = document.getElementById("science-json");
            const toggled = new Promise(resolve => details.addEventListener("toggle", resolve, {once: true}));
            details.querySelector("summary").click();
            raw.focus();
            raw.value = JSON.stringify(recipe);
            raw.dispatchEvent(new Event("input", {bubbles: true}));
            await toggled;
            return JSON.parse(raw.value);
        }, params);
        assert.deepEqual(entered, params);
        const average = await run("construct_statistical_disorder");
        assert.equal(average.kind, "StatisticalDisorderModel");
        assert.equal(average.structures.length, 0);
        const [orbit, alternatives] = Object.entries(average.data.orbits)[0];
        await box.getByLabel(orbit, {exact:true}).selectOption(alternatives[1].id);
        await box.locator(".science-native-result").screenshot({path:path.join(directory,"statistical-model.png")});
        await box.getByRole("button", {name:"Use selected realization"}).click();
        try {
            await page.waitForFunction(() => document.getElementById("science-capability").value === "select_ordered_realization" &&
                document.getElementById("science-parameter-average_cif")?.value.includes("\n"));
        } catch (error) {
            console.error(await page.evaluate(() => ({
                task: document.getElementById("science-capability").value,
                field: document.getElementById("science-parameter-average_cif")?.tagName,
                size: document.getElementById("science-parameter-average_cif")?.value.length,
                status: document.getElementById("science-status").textContent,
            })));
            throw error;
        }
        const selected = await run("select_ordered_realization");
        assert.equal(selected.status, "constructed");
        assert.equal(selected.data.site_count, 2);
        assert.deepEqual(selected.data.selected_alternatives, {[orbit]: alternatives[1].id});
        assert.deepEqual(errors, []);
    } finally { await browser.close(); }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
