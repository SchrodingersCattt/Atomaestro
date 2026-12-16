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

module.exports = async function runIdleCensus(page, settledView) {
  await settledView(page);
  // The journal fallback runs until the socket delivers a real view
  // envelope; only then is the page in the healthy steady state.
  await page.waitForFunction(() => window.__mattervisFigureFallbackActive === false, null, {timeout: 30000});
  const counts = {};
  let total = 0;
  const onRequest = (request) => {
    let pathname = "";
    try { pathname = new URL(request.url()).pathname; } catch (_) { return; }
    if (pathname !== "/_dash-update-component") return;
    let payload = {};
    try { payload = request.postDataJSON() || {}; } catch (_) {}
    const changed = (payload.changedPropIds || []).map(String).sort();
    const key = changed.join(",") || String(payload.output || "?");
    counts[key] = (counts[key] || 0) + 1;
    total += 1;
  };
  page.on("request", onRequest);
  await page.waitForTimeout(IDLE_SECONDS * 1000);
  page.off("request", onRequest);
  const count = (prefix) => Object.keys(counts)
    .filter((key) => key.split(",").some((prop) => prop.startsWith(prefix)))
    .reduce((sum, key) => sum + counts[key], 0);
  const report = JSON.stringify({seconds: IDLE_SECONDS, total, counts});
  if (count("perf-log-poll.")) fail("the collapsed server log polled while idle " + report);
  if (count("state-sync-figure.")) fail("a healthy figure socket ran the HTTP figure fallback " + report);
  if (count("state-sync-probe.") > IDLE_SECONDS + 2) fail("the state-sync probe ran faster than once per second " + report);
  if (total > IDLE_SECONDS * 1.5 + 4) fail("the idle page sent too many Dash requests " + report);
  console.log("idle census " + report);
};
