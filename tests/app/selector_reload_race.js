/* Reload a saved C-O rule while dropdown mounting is delayed.

The container is allowed to appear first. The old text check must miss C
and O on that first read. The group-id check must still see both selected
once the dropdown mounts. If they never mount, that check fails.
*/
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require(process.argv[2]);
const chrome = process.argv[3];
const base = process.argv[4];
const api = require("./selector_assertions.js");
const wait = require("./selector_wait.js");

const DELAY_MS = 800;

(async () => {
  const created = await fetch(base + "/api/v2/bond_groups", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      id: "bond-co",
      selector: { between_elements: ["C", "O"] },
      color: "#ff00aa",
    }),
  });
  if (!created.ok) {
    throw new Error("could not seed bond group: " + created.status + " " + await created.text());
  }
  const group = await created.json();
  const browser = await chromium.launch({
    executablePath: chrome,
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1100 } });
  await context.addInitScript({ path: wait.assertionsPath });
  await context.addInitScript(wait.delayMountScript, DELAY_MS);
  const page = await context.newPage();
  const artifacts = process.env.MATTERVIS_BROWSER_ARTIFACTS || "";
  try {
    await page.goto(base + "/", { waitUntil: "domcontentloaded" });
    await page.waitForSelector("#bond-groups-rows-container", { timeout: 60000 });
    const earlyText = await page.locator("#bond-groups-rows-container").innerText();
    if (api.containerShows(earlyText, ["C", "O"])) {
      throw new Error(
        "dropdown mount delay did not keep C and O out of the first container read:\n" + earlyText,
      );
    }
    await wait.waitForSelected(page, "bg-row-elements", group.id, ["C", "O"]);
    console.log("selector reload race ok");
  } catch (error) {
    if (artifacts) {
      fs.mkdirSync(artifacts, { recursive: true });
      await page.screenshot({ path: path.join(artifacts, "selector-race-failure.png"), fullPage: true }).catch(() => {});
      const html = await page.locator("#bond-groups-rows-container").innerHTML().catch(() => "");
      fs.writeFileSync(path.join(artifacts, "selector-race-target.html"), html, "utf8");
    }
    throw error;
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error && error.stack ? error.stack : error);
  process.exit(1);
});
