const assert = require("node:assert/strict");
const test = require("node:test");
const {assess} = require("./soak_report");

const environment = {platform: "win32", headed: true, physical: true, renderer: "ANGLE (NVIDIA)"};
const frames = ms => Array(100).fill(ms);
const rows = Array(6).fill({rssBytes: 1, nodes: 5});
const workload = {dragMs: 30000, mixedMs: 600000, orbits: 7, visibleWindowChecks: 14, severe: 0, maxMs: 33};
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
  assert.equal(run({workload: {...workload, visibleWindowChecks: 13}}).status, "unverified");
  assert.equal(run({workload: {...workload, visibleWindowChecks: undefined}}).status, "unverified");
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

test("render audit counts gated calls separately, preserving Plotly and releasing listeners", () => {
  const vm = require("node:vm");
  const {EventEmitter} = require("node:events");
  const install = require("./soak_render_audit");
  const gd = new EventEmitter();
  gd.layout = {meta: {mattervis_render: {scene_id: "A", camera_revision: 2}}};
  gd.__mvRenderQueueState = {running: true, parked: true};
  const result = Promise.resolve(gd);
  const react = Object.assign(function (node) {
    assert.equal(this, window.Plotly);
    assert.equal(node, gd);
    return result;
  }, {__mattervisRenderGate: true});
  const listeners = {};
  const window = {Plotly: {react}, soak: {reacts: 0},
    addEventListener(kind, fn) { listeners[kind] = fn; }};
  const document = {querySelector: () => gd, addEventListener() {},
    visibilityState: "visible", hasFocus: () => false};
  vm.runInNewContext("(" + install + ")()", {window, document, performance, location: {origin: "http://localhost"}});
  assert.equal(window.Plotly.react.__mattervisRenderGate, true);
  for (let i = 0; i < 8; i++) window.Plotly.react(gd, [], gd.layout);
  window.framesHeld = {};
  window.beginRenderAudit();
  assert.equal(window.Plotly.react(gd, {layout: gd.layout, data: []}), result);
  const audit = window.framesHeld.finish();
  assert.equal(window.soak.reacts, 9);
  assert.equal(audit.events[0].parked, true);
  assert.equal(audit.events[0].incoming[3], 2);
  assert.ok(audit.events[0].stack.length);
  assert.equal(audit.pre.length, 4);
  assert.equal(audit.beforeplots, 0);
  assert.equal(audit.frameAdmissionObserved, false);
  window.framesHeld = {};
  window.beginRenderAudit();
  listeners.blur();
  gd.__mvFrameReactStartedAt = Date.now();
  gd.__mvInsideFrameReact = 1;
  gd.emit("plotly_beforeplot");
  gd.__mvInsideFrameReact = 0;
  gd.emit("plotly_beforeplot");
  const admitted = window.framesHeld.finish();
  assert.equal(admitted.events[0].kind, "blur");
  assert.equal(admitted.events[0].focused, false);
  assert.equal(admitted.events[0].visibility, "visible");
  assert.equal(admitted.frameAdmissionObserved, true);
  assert.equal(admitted.beforeplots, 2);
  assert.equal(admitted.beforeplotsInFrame, 1);
  window.framesHeld = {};
  window.beginRenderAudit();
  for (let i = 0; i < 40; i++) gd.emit("plotly_afterplot");
  const second = window.framesHeld.finish();
  assert.equal(second.afterplots, 40);
  assert.equal(second.events.length, 24);
  assert.equal(second.dropped, 16);
  assert.equal(gd.listenerCount("plotly_afterplot"), 0);
  assert.equal(gd.listenerCount("plotly_beforeplot"), 0);
});
