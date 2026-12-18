/* Drive the real atom-group and bond-group dropdowns.
 * Args: playwright module, chrome path, base url.
 */
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require(process.argv[2]);
const chrome = process.argv[3];
const base = process.argv[4];
const { assertionsPath, waitForSelected } = require("./selector_wait.js");

function fail(message) {
  throw new Error(message);
}

function changed(response, needle) {
  try {
    const payload = response.request().postDataJSON();
    return (payload.changedPropIds || []).some((item) => String(item).includes(needle));
  } catch (_) {
    return false;
  }
}

async function stateOf(page) {
  return page.evaluate(async (url) => {
    const response = await fetch(url + "/api/v2/state", { cache: "no-store" });
    if (!response.ok) throw new Error("state " + response.status);
    return response.json();
  }, base);
}

/* A frame carrying the colour must be painted within the original 400 ms
 * of reaching the browser: a frame that is parked or dropped on the client
 * is the latency this test catches, so that budget is not widened.
 *
 * The colour callback only enqueues a worker build; the frame then arrives
 * by WebSocket push or the HTTP journal. That build runs on the CI runner,
 * whose speed varies by 1.7x between runs, so it has its own bound below
 * instead of sharing the 400 ms. All times are read with the page clock:
 * timing from Node added a CDP round trip per sample. */
const PAINT_BUDGET_MS = 400;
const BUILD_BUDGET_MS = 2000;

/* Init script: note when the colour callback answers, when a payload whose
 * figure holds the colour first arrives, and (armPaint) when the plot first
 * holds it. */
function paintProbeScript() {
  const probe = { colors: {} };
  window.__mvPaintProbe = probe;
  const sameColor = (trace, color) => String(
    trace && (trace.color || (trace.marker && trace.marker.color)) || "",
  ).toLowerCase() === color;
  const figureData = (payload) => {
    if (!payload || typeof payload !== "object") return [];
    if (payload.figure && Array.isArray(payload.figure.data)) return payload.figure.data;
    const graph = payload.response && payload.response["crystal-graph"];
    if (graph && graph.figure && Array.isArray(graph.figure.data)) return graph.figure.data;
    return [];
  };
  const waiting = () => Object.keys(probe.colors).filter((color) => probe.colors[color].arrivedAt === null);
  const seen = (text, channel) => {
    const colors = waiting();
    if (!colors.length || typeof text !== "string") return;
    const lower = text.toLowerCase();
    if (!colors.some((color) => lower.includes(color))) return;
    let payload = null;
    try { payload = JSON.parse(text); } catch (_) { return; }
    const data = figureData(payload);
    for (const color of colors) {
      if (data.some((trace) => sameColor(trace, color))) {
        probe.colors[color].arrivedAt = performance.now();
        probe.colors[color].channel = channel;
      }
    }
  };
  const NativeSocket = window.WebSocket;
  if (NativeSocket) {
    const Probed = function (...args) {
      const socket = new NativeSocket(...args);
      socket.addEventListener("message", (event) => seen(event.data, "websocket"));
      return socket;
    };
    Probed.prototype = NativeSocket.prototype;
    for (const key of ["CONNECTING", "OPEN", "CLOSING", "CLOSED"]) Probed[key] = NativeSocket[key];
    window.WebSocket = Probed;
  }
  const nativeFetch = window.fetch;
  if (nativeFetch) {
    window.fetch = function (input, init) {
      const pending = nativeFetch.apply(this, arguments);
      let body = null;
      try { body = JSON.parse(init && typeof init.body === "string" ? init.body : "null"); } catch (_) {}
      const changedIds = (body && body.changedPropIds) || [];
      pending.then((response) => {
        for (const color of Object.keys(probe.colors)) {
          const entry = probe.colors[color];
          if (entry.answeredAt === null && changedIds.some((id) => String(id).includes(entry.needle))) {
            entry.answeredAt = performance.now();
          }
        }
        if (waiting().length) response.clone().text().then((text) => seen(text, "http"), () => {});
      }, () => {});
      return pending;
    };
  }
}

async function armPaint(page, color, needle) {
  await page.evaluate(({ wanted, callback }) => {
    const probe = window.__mvPaintProbe;
    const entry = { needle: callback, answeredAt: null, arrivedAt: null, channel: null, paintedAt: null };
    probe.colors[wanted] = entry;
    const painted = () => {
      const plot = document.querySelector("#crystal-graph .js-plotly-plot");
      const data = (plot && (plot._fullData || plot.data)) || [];
      return data.some((trace) => String(
        trace && (trace.color || (trace.marker && trace.marker.color)) || "",
      ).toLowerCase() === wanted);
    };
    const tick = () => {
      if (probe.colors[wanted] !== entry) return;
      if (painted()) {
        entry.paintedAt = performance.now();
        return;
      }
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }, { wanted: color.toLowerCase(), callback: needle });
}

async function waitForPaint(page, color) {
  const wanted = color.toLowerCase();
  try {
    await page.waitForFunction((key) => {
      const entry = window.__mvPaintProbe.colors[key];
      return !!entry && entry.paintedAt !== null;
    }, wanted, { timeout: 20000 });
  } catch (error) {
    const entry = await page.evaluate((key) => window.__mvPaintProbe.colors[key], wanted);
    fail(`figure never painted ${color}: ${JSON.stringify(entry)}`);
  }
  const entry = await page.evaluate((key) => window.__mvPaintProbe.colors[key], wanted);
  const round = (value) => Math.round(value);
  if (entry.answeredAt === null) fail(`probe did not see the colour callback answer: ${JSON.stringify(entry)}`);
  // A colour that arrived by a payload the probe could not read still has
  // to meet the 400 ms from the callback answer.
  const from = entry.arrivedAt === null ? entry.answeredAt : entry.arrivedAt;
  const timings = {
    build_ms: entry.arrivedAt === null ? null : round(entry.arrivedAt - entry.answeredAt),
    handoff_ms: round(entry.paintedAt - from),
    total_ms: round(entry.paintedAt - entry.answeredAt),
    channel: entry.channel,
  };
  if (entry.paintedAt - from > PAINT_BUDGET_MS) {
    fail(`figure did not paint ${color} within ${PAINT_BUDGET_MS}ms of its frame arriving ${JSON.stringify(timings)}`);
  }
  if (entry.paintedAt - entry.answeredAt > BUILD_BUDGET_MS) {
    fail(`figure did not paint ${color} within ${BUILD_BUDGET_MS}ms of the colour callback ${JSON.stringify(timings)}`);
  }
  console.log(`paint ${color} ${JSON.stringify(timings)}`);
  return timings;
}

async function setDashColor(page, locator, value, needle) {
  await armPaint(page, value, needle);
  const response = page.waitForResponse((item) => changed(item, needle), { timeout: 20000 });
  await locator.evaluate((node, next) => {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    setter.call(node, next);
    node.dispatchEvent(new Event("input", { bubbles: true }));
    node.dispatchEvent(new Event("change", { bubbles: true }));
  }, value);
  await response;
}

async function chooseOption(page, menuText) {
  const option = page.locator("label.dash-dropdown-option").filter({
    hasText: new RegExp("^" + menuText + "$"),
  });
  await option.waitFor({ state: "visible", timeout: 10000 });
  await option.click();
}

async function openKind(page, container, currentLabel) {
  const button = page.locator(container + " button.dash-dropdown").filter({
    hasText: currentLabel,
  }).first();
  await button.scrollIntoViewIfNeeded();
  await button.click();
}

function layoutValues(layout) {
  const found = [];
  const visit = (node) => {
    if (!node || typeof node !== "object") return;
    if (Array.isArray(node)) {
      node.forEach(visit);
      return;
    }
    const props = node.props || {};
    const id = props.id;
    if (id && typeof id === "object" && id.group_id && id.type) {
      found.push({
        type: id.type,
        group_id: id.group_id,
        value: props.value === undefined ? null : props.value,
      });
    }
    visit(props.children);
    visit(node.children);
  };
  visit(layout);
  return found;
}

function traceReport(data, color) {
  const wanted = String(color).toLowerCase();
  const hits = [];
  for (const trace of data || []) {
    const paint = String(trace.color || trace.marker && trace.marker.color || "").toLowerCase();
    if (paint !== wanted) continue;
    const xs = trace.x || [];
    const ys = trace.y || [];
    const zs = trace.z || [];
    let sx = 0;
    let sy = 0;
    let sz = 0;
    const n = Math.min(xs.length, ys.length, zs.length);
    for (let i = 0; i < n; i += 1) {
      sx += Number(xs[i]);
      sy += Number(ys[i]);
      sz += Number(zs[i]);
    }
    hits.push({
      n,
      mean: n ? [sx / n, sy / n, sz / n] : null,
      name: trace.name || trace.type || "",
    });
  }
  return hits;
}

(async () => {
  const browser = await chromium.launch({
    executablePath: chrome,
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1100 } });
  await context.tracing.start({ screenshots: true, snapshots: true });
  await context.addInitScript({ path: assertionsPath });
  await context.addInitScript(paintProbeScript);
  const page = await context.newPage();
  const artifacts = process.env.MATTERVIS_BROWSER_ARTIFACTS || "";
  let failed = false;
  try {
    await page.goto(base + "/", { waitUntil: "domcontentloaded" });
    await page.waitForSelector("#crystal-graph .js-plotly-plot", { timeout: 90000 });
    await page.waitForSelector("#atom-groups-add-btn");

    const addAtoms = page.waitForResponse((response) => changed(response, "atom-groups-add-btn"), { timeout: 20000 });
    await page.locator("#atom-groups-add-btn").click();
    await addAtoms;

    await openKind(page, "#atom-groups-rows-container", "all atoms");
    const kindChange = page.waitForResponse((response) => changed(response, "ag-row-kind"), { timeout: 20000 });
    await chooseOption(page, "by element");
    await kindChange;
    const atomPicker = page.locator("#atom-groups-rows-container button.dash-dropdown").filter({
      hasText: "Pick elements",
    });
    try {
      await atomPicker.waitFor({ state: "visible", timeout: 4000 });
    } catch (error) {
      const text = await page.locator("#atom-groups-rows-container").innerText();
      fail("by-element picker is not visible after choosing it:\n" + text);
    }
    let state = await stateOf(page);
    const pendingAtom = (state.atom_groups || []).find((group) => group.selector && "elements" in group.selector && !(group.selector.elements || []).length);
    if (!pendingAtom) {
      fail("empty by-element rule was not persisted: " + JSON.stringify(state.atom_groups));
    }
    if ((state.atom_groups || []).some((group) => group.selector && group.selector.all && group.id === pendingAtom.id)) {
      fail("empty by-element rule was rewritten to all");
    }

    await atomPicker.click();
    const elementChange = page.waitForResponse((response) => changed(response, "ag-row-elements"), { timeout: 20000 });
    await chooseOption(page, "C");
    await elementChange;
    await page.keyboard.press("Escape");

    const color = page.locator("#atom-groups-rows-container input[type='color']").first();
    await setDashColor(page, color, "#00ffcc", "ag-row-color");
    await waitForPaint(page, "#00ffcc");
    state = await stateOf(page);
    const carbonRule = (state.atom_groups || []).find((group) => (group.selector.elements || []).includes("C"));
    if (!carbonRule) fail("carbon element rule missing after picker: " + JSON.stringify(state.atom_groups));
    const colors = await page.evaluate(() => {
      const plot = document.querySelector("#crystal-graph .js-plotly-plot");
      return (plot && (plot._fullData || plot.data)) || [];
    });
    const carbonPaint = traceReport(colors, "#00ffcc");
    if (!carbonPaint.length) fail("figure has no #00ffcc trace after colouring carbon");
    const carbonMean = carbonPaint[0].mean;
    // C sits near x=8 or 9.5, y=10. O sits near y=11.4. The override mesh
    // centroid must stay with the carbons.
    if (!carbonMean || carbonMean[1] > 10.6) {
      fail("override colour is not on the carbon atoms: " + JSON.stringify(carbonPaint));
    }
    if (artifacts) {
      fs.mkdirSync(artifacts, { recursive: true });
      await page.screenshot({
        path: path.join(artifacts, "selector-carbon.png"),
        fullPage: true,
      });
    }

    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector("#atom-groups-rows-container", { timeout: 60000 });
    state = await stateOf(page);
    const reloaded = (state.atom_groups || []).find((group) => (group.selector.elements || []).includes("C"));
    if (!reloaded) fail("carbon rule did not survive reload: " + JSON.stringify(state.atom_groups));
    await waitForSelected(page, "ag-row-elements", reloaded.id, ["C"]);

    const removeAtoms = page.waitForResponse((response) => changed(response, "ag-row-delete"), { timeout: 20000 });
    await page.locator("#atom-groups-rows-container button[title='Remove this group rule']").click();
    await removeAtoms;
    state = await stateOf(page);
    if ((state.atom_groups || []).some((group) => group.id === reloaded.id)) {
      fail("removed atom rule is still in state");
    }

    const addBonds = page.waitForResponse((response) => changed(response, "bond-groups-add-btn"), { timeout: 20000 });
    await page.locator("#bond-groups-add-btn").click();
    await addBonds;
    await openKind(page, "#bond-groups-rows-container", "all bonds");
    const bondKind = page.waitForResponse((response) => changed(response, "bg-row-kind"), { timeout: 20000 });
    await chooseOption(page, "between elements");
    await bondKind;
    const bondPicker = page.locator("#bond-groups-rows-container button.dash-dropdown").nth(1);
    try {
      await bondPicker.waitFor({ state: "visible", timeout: 4000 });
    } catch (error) {
      const text = await page.locator("#bond-groups-rows-container").innerText();
      fail("between-elements picker is not visible:\n" + text);
    }
    state = await stateOf(page);
    const pendingBond = (state.bond_groups || []).find((group) => group.selector && "between_elements" in group.selector);
    if (!pendingBond) fail("empty between-elements rule missing: " + JSON.stringify(state.bond_groups));
    if (pendingBond.selector.all) fail("empty between-elements rule became all: " + JSON.stringify(pendingBond));
    if ((pendingBond.selector.between_elements || []).length !== 0) {
      fail("endpoint list was not empty: " + JSON.stringify(pendingBond));
    }

    await bondPicker.click();
    let bondElements = page.waitForResponse((response) => changed(response, "bg-row-elements"), { timeout: 20000 });
    await chooseOption(page, "C");
    await bondElements;
    await page.keyboard.press("Escape");
    await bondPicker.click();
    bondElements = page.waitForResponse((response) => changed(response, "bg-row-elements"), { timeout: 20000 });
    await chooseOption(page, "O");
    await bondElements;

    await page.keyboard.press("Escape");
    const bondColor = page.locator("#bond-groups-rows-container input[type='color']").first();
    await setDashColor(page, bondColor, "#ff00aa", "bg-row-color");
    await waitForPaint(page, "#ff00aa");
    state = await stateOf(page);
    const pair = (state.bond_groups || []).find((group) => {
      const values = group.selector.between_elements || [];
      return values.includes("C") && values.includes("O");
    });
    if (!pair) fail("C-O endpoint rule missing: " + JSON.stringify(state.bond_groups));
    const bondTraces = await page.evaluate(() => {
      const plot = document.querySelector("#crystal-graph .js-plotly-plot");
      return (plot && (plot._fullData || plot.data)) || [];
    });
    const bondPaint = traceReport(bondTraces, "#ff00aa");
    if (!bondPaint.length) fail("figure has no #ff00aa trace for the C-O bond rule");
    // C-O runs from (8, 10, 10) to (8, 11.4, 10). C-C stays on y=10.
    // A bond mesh coloured only for C-O has mean y above the carbon row.
    const bondMean = bondPaint[0].mean;
    if (!bondMean || bondMean[1] < 10.4) {
      fail("bond override colour is not on the C-O bond: " + JSON.stringify(bondPaint));
    }
    if (artifacts) {
      fs.mkdirSync(artifacts, { recursive: true });
      await page.screenshot({
        path: path.join(artifacts, "selector-targeting.png"),
        fullPage: true,
      });
    }

    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector("#bond-groups-rows-container", { timeout: 60000 });
    state = await stateOf(page);
    const bondReloaded = (state.bond_groups || []).find((group) => {
      const values = (group.selector && group.selector.between_elements) || [];
      return values.includes("C") && values.includes("O");
    });
    if (!bondReloaded) fail("C-O bond rule did not survive reload: " + JSON.stringify(state.bond_groups));
    await waitForSelected(page, "bg-row-elements", bondReloaded.id, ["C", "O"]);
    const removeBonds = page.waitForResponse((response) => changed(response, "bg-row-delete"), { timeout: 20000 });
    await page.locator("#bond-groups-rows-container button[title='Remove this bond-group rule']").click();
    await removeBonds;
    state = await stateOf(page);
    if ((state.bond_groups || []).length !== 0) {
      fail("bond rule was not removed: " + JSON.stringify(state.bond_groups));
    }
    console.log("selector controls ok");
  } catch (error) {
    failed = true;
    if (artifacts) {
      fs.mkdirSync(artifacts, { recursive: true });
      await page.screenshot({ path: path.join(artifacts, "selector-failure.png"), fullPage: true }).catch(() => {});
      await page.evaluate(() => {
        const rows = document.querySelector("#bond-groups-rows-container, #atom-groups-rows-container");
        return rows ? rows.outerHTML : document.body.outerHTML;
      }).then((html) => {
        fs.writeFileSync(path.join(artifacts, "selector-target.html"), html || "", "utf8");
      }).catch(() => {});
      await stateOf(page).then((live) => {
        fs.writeFileSync(path.join(artifacts, "selector-state.json"), JSON.stringify(live, null, 2), "utf8");
      }).catch(() => {});
      await page.evaluate(async (url) => {
        const response = await fetch(url + "/_dash-layout", { cache: "no-store" });
        return response.ok ? response.json() : { status: response.status };
      }, base).then((layout) => {
        fs.writeFileSync(path.join(artifacts, "selector-layout.json"), JSON.stringify(layoutValues(layout), null, 2), "utf8");
      }).catch(() => {});
      await context.tracing.stop({ path: path.join(artifacts, "selector-trace.zip") }).catch(() => {});
    }
    throw error;
  } finally {
    if (!failed) await context.tracing.stop().catch(() => {});
    await browser.close();
  }
})().catch((error) => {
  console.error(error && error.stack ? error.stack : error);
  process.exit(1);
});
