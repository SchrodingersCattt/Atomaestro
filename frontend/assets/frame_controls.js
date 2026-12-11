/* Source-frame scrubbing and playback for multi-frame inputs.

A source frame is one stored structure of a trajectory or of a Mercury
document. It is not a Plotly animation frame and not a camera frame. This
controller turns the slider, the index input, Play and the fixed playback
tick into at most one outstanding ``source-frame-request``. Playback asks
for the next frame only after the server acknowledged the previous request
and the canvas shows that committed frame (or after a bounded wait), so a
slow load or render lowers the rate instead of queueing requests.

Nothing here writes the camera, the figure or the poll fence. A manual pick
pauses playback. Mercury documents (kind "document") never play. */
(function (root) {
  "use strict";

  /* Longest wait for the canvas to show a committed frame before playback
   * moves on anyway (for example when the figure was already on screen). */
  var PAINT_WAIT_LIMIT_MS = 15000;
  /* A request with no acknowledgement after this long no longer blocks the
   * next one (a dropped response must not stall playback forever). */
  var REQUEST_WAIT_LIMIT_MS = 30000;
  var PRIORITY = [
    "source-frame-play",
    "source-frame-timer",
    "source-frame-slider",
    "source-frame-input",
  ];

  var ackSeen = {seq: null, at: 0};
  var issued = {seq: null, at: 0};

  function asIndex(value) {
    if (value === null || value === undefined || value === "") return null;
    var number = Number(value);
    return Number.isFinite(number) && Math.floor(number) === number ? number : null;
  }

  function seqOf(item) {
    return item && typeof item === "object" ? Number(item.seq || 0) : 0;
  }

  function pending(request, ack, now) {
    if (seqOf(request) <= seqOf(ack)) return false;
    if (issued.seq === seqOf(request) && now - issued.at >= REQUEST_WAIT_LIMIT_MS) return false;
    return true;
  }

  function failed(request, ack) {
    return !!(ack && request && seqOf(ack) === seqOf(request) && ack.ok === false);
  }

  /* Index the scene shows: the latest acknowledged request when it is the
   * one this page sent last, else the panel's committed copy. */
  function committed(store, request, ack) {
    if (ack && ack.ok && request && seqOf(ack) === seqOf(request)
        && String(ack.scene_id || "") === String(store.scene_id || "")
        && asIndex(ack.index) !== null) {
      return Number(ack.index);
    }
    return asIndex(store.index) || 0;
  }

  function nextRequest(store, request, index) {
    return {scene_id: String(store.scene_id || ""), index: index, seq: seqOf(request) + 1};
  }

  function shownRender(doc) {
    var host = doc && typeof doc.getElementById === "function" ? doc.getElementById("crystal-graph") : null;
    if (!host) return null;
    var gd = host.classList && host.classList.contains("js-plotly-plot")
      ? host
      : (typeof host.querySelector === "function" ? host.querySelector(".js-plotly-plot") : null);
    var meta = gd && gd.layout ? gd.layout.meta : null;
    if (typeof meta === "string") {
      try { meta = JSON.parse(meta); } catch (error) { meta = null; }
    }
    return meta && typeof meta === "object" && meta.mattervis_render ? meta.mattervis_render : null;
  }

  /* True when the canvas shows the acknowledged frame's geometry. */
  function painted(ack, now, doc) {
    if (!ack || !ack.ok) return true;
    if (ackSeen.seq !== seqOf(ack)) ackSeen = {seq: seqOf(ack), at: now};
    if (now - ackSeen.at >= PAINT_WAIT_LIMIT_MS) return true;
    var shown = shownRender(doc);
    if (!shown || String(shown.scene_id || "") !== String(ack.scene_id || "")) return false;
    return Number(shown.geometry_version || 0) >= Number(ack.geometry_version || 0);
  }

  /* Pure decision: returns {request, playing}; request undefined = none. */
  function decide(event) {
    var store = event.store;
    var playing = !!event.playing;
    var keep = {request: undefined, playing: playing};
    if (!store || typeof store !== "object" || !(Number(store.count) > 1)) {
      return {request: undefined, playing: false};
    }
    var count = Number(store.count);
    var canPlay = store.kind === "trajectory";
    var request = event.request;
    var sameScene = !request || String(request.scene_id || "") === String(store.scene_id || "");
    var busy = pending(request, event.ack, event.now);
    if (event.trigger === "source-frame-play") {
      if (!canPlay || playing) return {request: undefined, playing: false};
      if (committed(store, request, event.ack) >= count - 1) {
        return {request: nextRequest(store, request, 0), playing: true};
      }
      return {request: undefined, playing: true};
    }
    if (event.trigger === "source-frame-timer") {
      if (!playing) return keep;
      if (!canPlay || !sameScene) return {request: undefined, playing: false};
      if (busy) return keep;
      if (failed(request, event.ack)) return {request: undefined, playing: false};
      if (!event.painted) return keep;
      var target = committed(store, request, event.ack) + 1;
      if (target >= count) return {request: undefined, playing: false};
      return {request: nextRequest(store, request, target), playing: true};
    }
    if (event.trigger === "source-frame-slider" || event.trigger === "source-frame-input") {
      var value = asIndex(event.trigger === "source-frame-slider" ? event.slider : event.input);
      if (value === null || value < 0 || value >= count) return keep;
      if (busy && sameScene && asIndex(request.index) === value) return keep;
      if (!busy && value === committed(store, request, event.ack)) return keep;
      return {request: nextRequest(store, request, value), playing: false};
    }
    return keep;
  }

  function trigger() {
    var clientside = root.dash_clientside;
    var context = clientside && clientside.callback_context;
    var triggered = (context && context.triggered) || [];
    var ids = [];
    for (var i = 0; i < triggered.length; i += 1) {
      ids.push(String((triggered[i] && triggered[i].prop_id) || "").split(".")[0]);
    }
    for (var j = 0; j < PRIORITY.length; j += 1) {
      if (ids.indexOf(PRIORITY[j]) !== -1) return PRIORITY[j];
    }
    return ids[0] || "";
  }

  /* Dash clientside entry: [request, timer disabled, Play label]. */
  function drive(sliderValue, inputValue, store, request, ack, timerDisabled) {
    var clientside = root.dash_clientside || {};
    var skip = clientside.no_update;
    var now = Date.now();
    var playing = timerDisabled === false;
    var decision = decide({
      trigger: trigger(),
      slider: sliderValue,
      input: inputValue,
      store: store,
      request: request,
      ack: ack,
      playing: playing,
      now: now,
      painted: painted(ack, now, root.document),
    });
    if (decision.request !== undefined) issued = {seq: decision.request.seq, at: now};
    var changed = decision.playing !== playing;
    return [
      decision.request === undefined ? skip : decision.request,
      changed ? !decision.playing : skip,
      changed ? (decision.playing ? "Pause" : "Play") : skip,
    ];
  }

  root.MatterVisFrameControls = {
    decide: decide,
    drive: drive,
    painted: painted,
    shownRender: shownRender,
    PAINT_WAIT_LIMIT_MS: PAINT_WAIT_LIMIT_MS,
    REQUEST_WAIT_LIMIT_MS: REQUEST_WAIT_LIMIT_MS,
  };
})(typeof window !== "undefined" ? window : globalThis);
