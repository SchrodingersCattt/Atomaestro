/* Issue 411: an idle page with a healthy figure socket stays cheap.
 *
 * Counts every Dash request for a fixed idle window after the first paint
 * has settled. A collapsed server log must not poll, a healthy socket must
 * not run the HTTP figure fallback, and the one state-sync probe stays at
 * about one request per second.
 */
const IDLE_SECONDS = 15;

function fail(message) {
  throw new Error(message);
}

// Load-time state commits (first control sync, scene catalog, frame panel)
// still cascade for a few seconds after the first paint. Idle starts once
// only the probe has been seen for this long.
const QUIET_MS = 3000;
const QUIET_DEADLINE_MS = 45000;

function dashKey(request) {
  let pathname = "";
  try { pathname = new URL(request.url()).pathname; } catch (_) { return null; }
  if (pathname !== "/_dash-update-component") return null;
  let payload = {};
  try { payload = request.postDataJSON() || {}; } catch (_) {}
  const changed = (payload.changedPropIds || []).map(String).sort();
  return changed.join(",") || String(payload.output || "?");
}

module.exports = async function runIdleCensus(page, settledView, seconds = IDLE_SECONDS) {
  await settledView(page);
  // The journal fallback runs until the socket delivers a real view
  // envelope; only then is the page in the healthy steady state.
  await page.waitForFunction(() => window.__mattervisFigureFallbackActive === false, null, {timeout: 30000});
  let lastBusy = Date.now();
  const loadTail = {};
  const onLoadRequest = (request) => {
    const key = dashKey(request);
    if (!key || key === "state-sync-probe.data") return;
    loadTail[key] = (loadTail[key] || 0) + 1;
    lastBusy = Date.now();
  };
  page.on("request", onLoadRequest);
  const quietBy = Date.now() + QUIET_DEADLINE_MS;
  while (Date.now() - lastBusy < QUIET_MS) {
    if (Date.now() > quietBy) {
      page.off("request", onLoadRequest);
      fail("the page never went quiet after loading " + JSON.stringify(loadTail));
    }
    await page.waitForTimeout(250);
  }
  page.off("request", onLoadRequest);
  const counts = {};
  let total = 0, journalReads = 0;
  const onRequest = (request) => {
    if (new URL(request.url()).pathname === "/api/v2/view-updates") journalReads++;
    const key = dashKey(request);
    if (!key) return;
    counts[key] = (counts[key] || 0) + 1;
    total += 1;
  };
  page.on("request", onRequest);
  await page.waitForTimeout(seconds * 1000);
  page.off("request", onRequest);
  const count = (prefix) => Object.keys(counts)
    .filter((key) => key.split(",").some((prop) => prop.startsWith(prefix)))
    .reduce((sum, key) => sum + counts[key], 0);
  const report = JSON.stringify({seconds, total, counts, journalReads, loadTail});
  if (count("perf-log-poll.")) fail("the collapsed server log polled while idle " + report);
  if (count("state-sync-figure.")) fail("a healthy figure socket ran the HTTP figure fallback " + report);
  if (count("state-sync-probe.") > seconds + 2) fail("the state-sync probe ran faster than once per second " + report);
  if (total > seconds * 1.5 + 4) fail("the idle page sent too many Dash requests " + report);
  console.log(seconds === IDLE_SECONDS ? "idle census " + report : JSON.stringify({phase: "idle", ...JSON.parse(report)}));
  return {journalReads};
};
