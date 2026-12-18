const assert = require("node:assert/strict");
const test = require("node:test");
const {assess} = require("./soak_report");

const environment = {platform: "win32", headed: true, physical: true, renderer: "ANGLE (NVIDIA)"};
const frames = ms => Array(100).fill(ms);
const rows = Array(6).fill({rssBytes: 1, nodes: 5});
const workload = {dragMs: 30000, mixedMs: 600000, orbits: 7, severe: 0, maxMs: 33};
const run = overrides => assess({environment, workload, drag: frames(33), early: frames(25), late: frames(30),
  closed: rows, mixed: rows, hidden: false, errors: [], ...overrides});

test("inclusive windows, sample minimum and ratio", () => {
  assert.equal(run().status, "pass");
  assert.deepEqual(run({early: frames(25).slice(1)}).reasons, ["early.samples"]);
  assert.deepEqual(run({drag: frames(34), late: frames(31)}).reasons, ["drag.p95", "lateOverEarly"]);
  assert.equal(run({errors: ["close.1"]}).status, "fail");
});

test("resource screen requires comparable checkpoints", () => {
  assert.deepEqual(run({closed: rows.slice(1)}).reasons, ["closed.checkpoints"]);
  const mixed = rows.map((row, i) => ({...row, nodes: i}));
  assert.deepEqual(run({mixed}).reasons, ["mixed.nodes"]);
  mixed[1].nodes = undefined;
  assert.equal(run({mixed}).status, "fail");
});

test("unverified hardware cannot pass", () => {
  for (const change of [{platform: "linux"}, {headed: false}, {physical: false},
    {renderer: null}, {renderer: "ANGLE (SwiftShader Device)"}]) {
    assert.equal(run({environment: {...environment, ...change}}).status, "unverified");
  }
  assert.equal(run({hidden: true}).status, "unverified");
  assert.equal(run({mixed: rows.map(() => ({nodes: 5}))}).status, "unverified");
});

test("a four-second stall fails even when P95 and ratio pass", () => {
  const late = Array(999).fill(16.67).concat(4000);
  const report = run({early: frames(16.67), late});
  assert.equal(report.late.p95, 16.67);
  assert.equal(report.ratio, 1);
  assert.equal(report.status, "fail");
  assert.deepEqual(report.reasons, ["late.stall"]);
  assert.equal(report.late.maxMs, 4000);
  assert.equal(report.late.severe, 1);
});

test("all held segments count, with a full run required for eligibility", () => {
  assert.equal(run({workload: undefined}).status, "unverified");
  assert.equal(run({workload: {...workload, mixedMs: 599999}}).status, "unverified");
  assert.equal(run({environment: {...environment, smoke: true}}).status, "unverified");
  assert.equal(run({workload: {...workload, maxMs: 999}}).status, "pass");
  assert.deepEqual(run({workload: {...workload, maxMs: 1000, severe: 1}}).reasons, ["held.stall"]);
});
