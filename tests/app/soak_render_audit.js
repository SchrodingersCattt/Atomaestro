/* Runs in Chromium. Keep scalar observations only, never figure/graph references.
 * The outer react count includes requests that the application later parks
 * or drops. The frame witness and Plotly events help tell them apart. */
module.exports = function installRenderAudit() {
  const pre = [];
  let tracking = true;
  const clocks = layout => {
    const r = layout?.meta?.mattervis_render;
    return r && [r.scene_id, r.scene_generation, r.render_revision, r.camera_revision];
  };
  const graph = () => document.querySelector("#crystal-graph .js-plotly-plot");
  let lastTransition = null;
  function snapshot(gd) {
    const q = gd?.__mvRenderQueueState;
    return {at: Date.now(), t: performance.now(), hidden: document.hidden,
      visibility: document.visibilityState, focused: document.hasFocus(),
      gestureKind: window.__mvGestureKind, endedAt: window.__mvGestureEndedAt,
      replay: !!gd?.layout?.meta?.mattervis_replay,
      frameStartedAt: gd?.__mvFrameReactStartedAt ?? null,
      frameDepth: Number(gd?.__mvInsideFrameReact || 0),
      mounted: clocks(gd?.layout), inFlight: !!gd?.__mvInFlightFrame,
      running: !!q?.running, parked: !!q?.parked, gesture: window.__mvGestureSerial};
  }
  function record(event) {
    const audit = window.framesHeld?.audit;
    if (audit) {
      if (audit.events.length < 24) audit.events.push(event);
      else audit.dropped++;
    } else {
      if (pre.length === 4) pre.shift();
      pre.push(event);
    }
  }
  for (const kind of ["visibilitychange", "freeze", "resume", "blur", "focus"]) {
    const target = kind === "blur" || kind === "focus" ? window : document;
    target.addEventListener(kind, () => {
      lastTransition = {kind, ...snapshot(graph())};
      record(lastTransition);
    });
  }
  document.addEventListener("pointerdown", () => record({kind: "down", ...snapshot(graph())}), true);
  document.addEventListener("pointerup", () => record({kind: "up", ...snapshot(graph())}), true);
  document.addEventListener("pointercancel", () => record({kind: "cancel", ...snapshot(graph())}), true);
  const react = window.Plotly.react;
  window.Plotly.react = new Proxy(react, {
    apply(target, self, args) {
      const seq = ++window.soak.reacts;
      const gd = typeof args[0] === "string" ? document.getElementById(args[0]) : args[0];
      const object = !Array.isArray(args[1]);
      const layout = object ? args[1]?.layout : args[2];
      const event = {kind: "react", seq, ...snapshot(gd), graph: gd?.id,
        incoming: clocks(layout), object, traces: (object ? args[1]?.data : args[1])?.length};
      event.incomingReplay = !!layout?.meta?.mattervis_replay;
      const ui = l => l?.scene?.uirevision ?? l?.uirevision;
      event.sameUIRevision = ui(layout) === ui(gd?.layout);
      if (tracking) {
        event.stack = String(new Error().stack).split("\n").slice(2, 8)
          .map(line => line.replace(location.origin, "").slice(0, 220));
      }
      record(event);
      return Reflect.apply(target, self, args);
    },
  });
  window.postRenderAudit = () => {
    tracking = false;
    return pre.slice();
  };
  window.beginRenderAudit = () => {
    tracking = true;
    const gd = graph();
    const audit = {pre: pre.splice(0), start: snapshot(gd), events: [], dropped: 0, beforeplots: 0, afterplots: 0};
    audit.lastTransition = lastTransition;
    audit.beforeplotsInFrame = 0;
    const before = () => {
      audit.beforeplots++;
      if (gd.__mvInsideFrameReact) audit.beforeplotsInFrame++;
      record({kind: "beforeplot", ...snapshot(gd)});
    };
    const after = () => { audit.afterplots++; record({kind: "afterplot", ...snapshot(gd)}); };
    const relayout = data => record({kind: "relayout", keys: Object.keys(data || {}).slice(0, 8), ...snapshot(gd)});
    gd.on("plotly_relayout", relayout);
    gd.on("plotly_beforeplot", before);
    gd.on("plotly_afterplot", after);
    window.framesHeld.audit = audit;
    window.framesHeld.finish = () => {
      gd.removeListener("plotly_relayout", relayout);
      gd.removeListener("plotly_beforeplot", before);
      gd.removeListener("plotly_afterplot", after);
      audit.end = snapshot(gd);
      // The existing gate stamps the mounted graph immediately before
      // calling Plotly. It covers typed full figures (react or newPlot),
      // not every graph on the page. No rewrite of the render gate.
      audit.sameGraph = graph() === gd;
      audit.frameAdmissionObserved = audit.end.frameStartedAt !== audit.start.frameStartedAt;
      audit.witness = (gd.__mvFrameWitness || []).slice(-4).map(r => ({
        at: r.at, decision: r.decision, scene: r.scene_id, render: r.render_revision, camera: r.camera_revision,
      }));
      return audit;
    };
  };
};
