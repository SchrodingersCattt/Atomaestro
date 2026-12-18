/* Only a full, foreground, physical Windows run can satisfy the hardware gate.
 * Keep comparison logic independent of Playwright so boundary cases are testable. */
const limits = {p95Ms: 33, severeMs: 1000, lateOverEarly: 1.2, minFramesPerWindow: 100, minCheckpoints: 6};

function stats(values) {
  const sorted = [...values].sort((a, b) => a - b);
  const at = p => sorted[Math.ceil(p * sorted.length) - 1] ?? null;
  return {n: sorted.length, p50: at(.5), p95: at(.95), maxMs: sorted.at(-1) ?? null,
    severe: sorted.filter(ms => ms >= limits.severeMs).length};
}

function trends(rows) {
  if (!rows.length) return {};
  return Object.fromEntries(Object.keys(rows[0]).map(key => {
    const values = rows.map(row => row[key]);
    const cut = Math.floor(values.length / 3);
    const medians = [values.slice(0, cut), values.slice(cut, -cut), values.slice(-cut)]
      .map(group => stats(group).p50);
    const growing = medians[0] < medians[1] && medians[1] < medians[2];
    return [key, {medians, growing, valid: values.every(Number.isFinite)}];
  }));
}

function assess({drag, early, late, closed, mixed, environment, hidden, errors, workload}) {
  const initial = stats(drag), first = stats(early), last = stats(late);
  const ratio = first.p95 > 0 && last.p95 > 0 ? last.p95 / first.p95 : null;
  const reasons = [...errors];
  for (const [name, window] of Object.entries({drag: initial, early: first, late: last})) {
    if (window.n < limits.minFramesPerWindow || !(window.p95 > 0)) reasons.push(name + ".samples");
    if (window.severe) reasons.push(name + ".stall");
    if (window.p95 > limits.p95Ms) reasons.push(name + ".p95");
  }
  if (ratio === null || ratio > limits.lateOverEarly) reasons.push("lateOverEarly");
  const resources = {};
  for (const [name, rows] of Object.entries({closed, mixed})) {
    if (rows.length < limits.minCheckpoints) reasons.push(name + ".checkpoints");
    const fields = trends(rows);
    resources[name] = {n: rows.length, fields};
    for (const [key, field] of Object.entries(fields)) {
      if (field.growing || !field.valid) reasons.push(name + "." + key);
    }
  }
  const {platform, headed, physical, renderer} = environment;
  // Include middle and boundary-crossing gestures outside both P95 windows.
  // Never infer a stall from the time between separate gestures.
  if (workload?.severe) reasons.push("held.stall");
  const complete = workload?.dragMs >= 30000 && workload?.mixedMs >= 600000
    && workload.orbits === mixed.length + 1 && workload.severe === 0
    && workload.maxMs > 0 && workload.maxMs < limits.severeMs;
  const eligible = !!complete && workload.visibleWindowChecks === 2 * workload.orbits
    && !environment.smoke && !!resources.mixed.fields.rssBytes && platform === "win32" && headed && physical && !hidden && !!renderer
    && !/swiftshader|software|llvmpipe|warp|basic render/i.test(renderer);
  return {environment, status: reasons.length ? "fail" : eligible ? "pass" : "unverified",
    eligible, hidden, limits, reasons, workload, drag: initial, early: first, late: last, ratio, resources};
}

module.exports = {stats, assess, limits};
