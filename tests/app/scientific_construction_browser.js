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
        await page.locator("#science-run").click();
        await page.waitForFunction(n => document.querySelector("#science-result")?.dataset.capability === n,
            name, {timeout: 60000});
        const id = await box.getAttribute("data-artifact");
        const response = await page.request.get(base + "/api/v2/science/artifacts/" + id);
        assert.ok(response.ok(), await response.text());
        return response.json();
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
        await page.locator("#science-json-editor summary").click();
        await page.locator("#science-json").fill(JSON.stringify(params));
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
