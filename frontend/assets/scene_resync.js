/* Scene resync owner: at most one live journal resync chain per page.
 *
 * A scene switch asks the view-update journal for that scene's newest
 * complete frame:
 *
 *   GET /api/v2/view-updates?since=0&scene_id=<scene>
 *
 * `since=0` is deliberate. The canvas being switched to may need a frame
 * this page already received and rejected against the previous scene, so
 * a per-scene cursor would hide exactly the frame the switch needs. The
 * request is scene-filtered and the journal is bounded on the server.
 *
 * Tab pointer intent, the observed DOM selection and programmatic
 * selection all call `start`. The owner keeps one chain:
 * {scene, generation, controller, timer, deadline, attempt}.
 *
 * - A different scene supersedes the live chain: its fetch is aborted, its
 *   retry and deadline timers are cleared, and a response that still
 *   arrives (abort can lose the race) is ignored by the generation check.
 *   Abort does not undo anything the server already did for the request.
 * - The same scene while its chain is live joins that chain.
 * - The chain ends when its response carries the scene's complete frame,
 *   on a terminal response, when the scene is closed (`forget`), at the
 *   attempt cap (40, or 120 while the server reports the frame pending),
 *   or at the wall-clock deadline. The deadline also aborts a fetch that
 *   never answers. A frame painted by Dash or the WebSocket does not end
 *   the chain early: the journal frame this chain delivers is also the one
 *   parked for replay if Dash then repaints the previous scene's figure.
 *
 * Delivery belongs to the caller. mattervis.js passes payloads through the
 * transport fence it already uses for WebSocket frames; this module adds no
 * render gate of its own.
 */
(function (root) {
  "use strict";
  if (root.MatterVisSceneResync && typeof root.MatterVisSceneResync.start === "function") return;

  var RETRY_MS = 250;
  var MAX_ATTEMPTS = 40;
  var MAX_PENDING_ATTEMPTS = 120;
  var DEADLINE_MS = 60000;
  var STALE = {};

  var chain = null;
  var generation = 0;
  var stats = {
    started: 0, joined: 0, superseded: 0, aborted: 0, fetches: 0,
    stale_responses: 0, completed: 0, terminal: 0,
    exhausted: 0, expired: 0, closed: 0, cancelled: 0, unavailable: 0,
  };

  function now() { return Date.now(); }
  function publish() {
    var census = root.__mvCensus = root.__mvCensus || {};
    census.resyncLive = chain ? 1 : 0;
    census.resyncStarted = stats.started;
    census.resyncAborted = stats.aborted;
    census.resyncStale = stats.stale_responses;
  }
  function isCurrent(target) { return !!target && chain === target && !target.done; }

  function finish(target, outcome) {
    if (!target || target.done) return;
    target.done = true;
    target.outcome = outcome;
    if (target.timer !== null) { clearTimeout(target.timer); target.timer = null; }
    if (target.deadlineTimer !== null) { clearTimeout(target.deadlineTimer); target.deadlineTimer = null; }
    if (target.inFlight) {
      target.inFlight = false;
      if (target.controller) {
        try { target.controller.abort(); } catch (_) {}
        stats.aborted += 1;
      }
    }
    target.controller = null;
    if (chain === target) chain = null;
    if (Object.prototype.hasOwnProperty.call(stats, outcome)) stats[outcome] += 1;
    publish();
  }

  function scheduleRetry(target, pending) {
    if (!isCurrent(target)) return;
    var cap = pending ? MAX_PENDING_ATTEMPTS : MAX_ATTEMPTS;
    if (target.attempt >= cap) {
      if (pending && root.console && root.console.warn) {
        root.console.warn("MatterVis scene resync timed out", target.scene);
      }
      finish(target, "exhausted");
      return;
    }
    target.attempt += 1;
    target.timer = setTimeout(function () {
      target.timer = null;
      request(target);
    }, RETRY_MS);
  }

  function settle(target) {
    target.inFlight = false;
    target.controller = null;
  }

  function request(target) {
    if (!isCurrent(target)) return;
    var fetcher = root.fetch;
    if (typeof fetcher !== "function") { finish(target, "unavailable"); return; }
    var Controller = root.AbortController;
    var controller = null;
    if (typeof Controller === "function") {
      try { controller = new Controller(); } catch (_) { controller = null; }
    }
    var init = {credentials: "same-origin"};
    if (controller && controller.signal) init.signal = controller.signal;
    target.controller = controller;
    target.inFlight = true;
    stats.fetches += 1;
    var url = "/api/v2/view-updates?since=0&scene_id=" + encodeURIComponent(target.scene);
    var pending;
    try { pending = fetcher.call(root, url, init); } catch (error) { pending = Promise.reject(error); }
    Promise.resolve(pending).then(function (response) {
      if (!isCurrent(target)) return STALE;
      return response && response.ok ? response.json() : null;
    }).then(function (body) {
      if (body === STALE || !isCurrent(target)) {
        stats.stale_responses += 1;
        publish();
        return;
      }
      settle(target);
      var verdict = target.deliver ? target.deliver(target.scene, body) : {status: "done"};
      // Delivery can satisfy or supersede this chain synchronously.
      if (!isCurrent(target)) return;
      var status = verdict && verdict.status;
      if (status === "done") { finish(target, "completed"); return; }
      if (status === "stop") { finish(target, "terminal"); return; }
      scheduleRetry(target, !!(verdict && verdict.pending));
    }).catch(function () {
      // An aborted fetch rejects here after its chain has already ended.
      if (!isCurrent(target)) {
        stats.stale_responses += 1;
        publish();
        return;
      }
      settle(target);
      scheduleRetry(target, false);
    });
  }

  function start(sceneId, deliver) {
    if (sceneId === null || sceneId === undefined || sceneId === "") return null;
    var key = String(sceneId);
    if (isCurrent(chain) && chain.scene === key) {
      if (typeof deliver === "function") chain.deliver = deliver;
      stats.joined += 1;
      publish();
      return chain.generation;
    }
    if (chain) finish(chain, "superseded");
    if (typeof root.fetch !== "function") { publish(); return null; }
    generation += 1;
    var target = {
      scene: key,
      generation: generation,
      deliver: typeof deliver === "function" ? deliver : null,
      attempt: 0,
      timer: null,
      deadlineTimer: null,
      deadline: now() + DEADLINE_MS,
      controller: null,
      inFlight: false,
      done: false,
      outcome: null,
    };
    chain = target;
    stats.started += 1;
    target.deadlineTimer = setTimeout(function () {
      target.deadlineTimer = null;
      finish(target, "expired");
    }, DEADLINE_MS);
    publish();
    request(target);
    return target.generation;
  }

  function endFor(sceneId, outcome) {
    if (!isCurrent(chain)) return false;
    if (sceneId !== undefined && String(sceneId) !== chain.scene) return false;
    finish(chain, outcome);
    return true;
  }

  function snapshot() {
    var copy = {};
    Object.keys(stats).forEach(function (key) { copy[key] = stats[key]; });
    return {
      live: chain ? 1 : 0,
      scene: chain ? chain.scene : null,
      generation: chain ? chain.generation : generation,
      attempt: chain ? chain.attempt : 0,
      in_flight: !!(chain && chain.inFlight),
      retry_pending: !!(chain && chain.timer !== null),
      deadline: chain ? chain.deadline : null,
      stats: copy,
    };
  }

  root.MatterVisSceneResync = {
    start: start,
    /* The scene left the catalog. */
    forget: function (sceneId) { return endFor(sceneId, "closed"); },
    cancel: function () { return endFor(undefined, "cancelled"); },
    snapshot: snapshot,
    limits: {
      retry_ms: RETRY_MS,
      max_attempts: MAX_ATTEMPTS,
      max_pending_attempts: MAX_PENDING_ATTEMPTS,
      deadline_ms: DEADLINE_MS,
    },
  };
  publish();
})(window);
