// The server, active scene and rendered controls can advance on different frames.
const fs = require("node:fs");
const path = require("node:path");

async function readControl(page, sceneId, option) {
  return page.evaluate(async ({sceneId, option}) => {
    const response = await fetch("/api/v2/state?scene_id=" + encodeURIComponent(sceneId));
    if (!response.ok) throw new Error("cannot read scene " + sceneId + ": " + response.status);
    const state = await response.json();
    const gd = document.querySelector("#crystal-graph .js-plotly-plot");
    const box = document.querySelector(`#display-options input[value='${option}']`);
    const svg = document.getElementById("mv-compass-svg");
    return {
      sceneId, storedScene: state.scene_id, paintedScene: gd?.layout?.meta?.mattervis_render?.scene_id,
      selectedScene: window.__mvSelectedSceneId || null, option,
      checked: box && !box.disabled ? box.checked : null,
      stored: (state.display_options || []).includes(option),
      compassChildren: svg?.childElementCount || 0, axesEnabled: window.__mv_axes_enabled,
    };
  }, {sceneId, option});
}

async function waitForControl(page, outDir, sceneId, option, wanted = null) {
  const deadline = Date.now() + 10000;
  let observed;
  do {
    observed = await readControl(page, sceneId, option);
    if (observed.storedScene === sceneId && observed.paintedScene === sceneId &&
        (!observed.selectedScene || observed.selectedScene === sceneId) &&
        observed.checked === observed.stored && (wanted === null || observed.stored === wanted) &&
        (option !== "axes" || wanted !== false || observed.compassChildren === 0)) return observed;
    await new Promise(resolve => setTimeout(resolve, 50));
  } while (Date.now() < deadline);
  const name = `fit-control-${option}-timeout`;
  fs.writeFileSync(path.join(outDir, name + ".json"), JSON.stringify({wanted, observed}, null, 2));
  await page.screenshot({path: path.join(outDir, name + ".png")}).catch(() => {});
  throw new Error(`checking ${option}=${wanted}: ${JSON.stringify(observed)}`);
}

async function setControl(page, outDir, sceneId, option, wanted) {
  const initial = await waitForControl(page, outDir, sceneId, option);
  if (initial.checked !== wanted) {
    // A native check/uncheck is idempotent if Dash finishes hydrating before the action.
    await page.locator(`#display-options input[value='${option}']`).setChecked(wanted);
  }
  return waitForControl(page, outDir, sceneId, option, wanted);
}

async function saveSetupFailure(page, outDir, error) {
  fs.writeFileSync(path.join(outDir, "fit-failure.txt"), String(error.stack || error));
  await page.screenshot({path: path.join(outDir, "fit-failure.png")}).catch(() => {});
}

module.exports = {setControl, waitForControl, saveSetupFailure};
