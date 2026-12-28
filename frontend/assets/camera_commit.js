/* Camera persistence transport: Plotly owns the gesture, the server gets
 * the final pose.
 *
 * The relayout classifier in ``mat_viewer/app/camera_clientside.py``
 * decides whether a camera relayout is a user pose and which scene,
 * scene generation and camera revision it belongs to. It hands every
 * accepted pose to this queue instead of writing ``camera-capture-store``
 * directly. The queue decides when the pose is sent:
 *
 * - "live": a pose while the pointer is still down. It is held until
 *   pointer-up. Plotly's own mouseup commit normally replaces it.
 * - "wheel": a wheel zoom pose. It is held until no wheel pose arrived
 *   for WHEEL_SETTLE_MS (one trailing commit per burst).
 * - "now": a pointer follow-up or a settled pose. It is sent as soon as
 *   no other commit is in flight.
 *
 * At most one capture request is in flight per page, and each scene has at
 * most one pending pose. A newer pose for the same scene replaces the
 * pending one (latest wins). Dotted relayouts with the same scene,
 * generation and revision are merged so the pending pose is complete.
 * A pose with a different fence replaces the pending pose instead of
 * merging with it.
 *
 * The queue does not decide correctness. Every capture keeps the fences the
 * classifier stamped, and ``_persist_relayout_camera`` still compares them
 * under the backend lock. A pending pose is dropped early when the accepted
 * camera for its scene already carries a newer camera revision or another
 * scene generation (Fit, Reset, projection, a refit, a scene reload): the
 * server would reject it anyway.
 *
 * Flush/discard policy:
 * - A pending pose is only ever sent to the scene it was captured on.
 *   Switching tabs does not retarget it.
 * - Any pointerdown (a tab click, a toolbar button, a new drag) and page
 *   hide flush every pending pose, oldest scene first.
 * - pointercancel discards poses that were captured while the pointer was
 *   still down; the canvas paints the accepted camera after a cancel.
 *
 * The request is tracked by observing the Dash POST whose changed prop is
 * ``camera-capture-store.data``. The slot is freed once that response has
 * been read or if no request starts within REQUEST_START_TIMEOUT_MS.
 * Abort a stalled fetch at REQUEST_SETTLE_TIMEOUT_MS and wait for settlement
 * before dispatching another. Abort cannot undo a server write. Each pose
 * carries ``commit_seq`` and ``commit_page``. The sequence counts sends
 * for this page load. ``commit_page`` is ``window.__mvClientId``, minted
 * once per load and shared with the poll fence, so a refresh or another
 * browser starts again at 1. The server remembers the highest sequence
 * for that page, scene and scene generation. Ordinary drags still do not
 * advance ``camera_revision``.
 *
 * ``forget(sceneId)`` drops that scene's pending pose and the spacing
 * record used to separate dotted commits. Scene eviction calls it when the
 * catalog closes the scene. A request already in flight is left to finish;
 * its acknowledgement does not recreate the spacing record.
 */
(function () {
  "use strict";
  var root = typeof window !== "undefined" ? window : globalThis;
  var CAPTURE_STORE = "camera-capture-store";
  var CAPTURE_PROP = CAPTURE_STORE + ".data";
  /* A wheel burst is complete once no wheel pose arrived for this long. */
  var WHEEL_SETTLE_MS = 250;
  /* Plotly emits the pointer's mouseup commit just after pointerup. A pose
   * captured while the button was down waits this long so that commit can
   * replace it. */
  var POINTER_SETTLE_MS = 120;
  /* Spacing between two dotted commits for one scene. The server drops a
   * dotted relayout that arrives within ``_camera_commit_min_interval_s``
   * (callbacks_view.py) of the previous commit for that scene. */
  var MIN_SPACING_MS = 300;
  /* A handed-off commit whose request never started frees the slot. */
  var REQUEST_START_TIMEOUT_MS = 1500;
  /* A started request that never settles frees the slot eventually. */
  var REQUEST_SETTLE_TIMEOUT_MS = 15000;
  /* Let Dash apply the capture response before the next request for the
   * same callback starts; a newer request would drop that response. */
  var ACK_DRAIN_MS = 50;
  var GROUPS = ["eye", "center", "up"];
  var AXES = ["x", "y", "z"];

  function isObject(value) {
    return !!value && typeof value === "object" && !Array.isArray(value);
  }

  function wholeCamera(relayout) {
    if (!isObject(relayout)) return null;
    if (isObject(relayout["scene.camera"])) return relayout["scene.camera"];
    if (isObject(relayout.scene) && isObject(relayout.scene.camera)) return relayout.scene.camera;
    return null;
  }

  function parseCamera(relayout) {
    var whole = wholeCamera(relayout);
    var camera = {};
    if (whole) {
      GROUPS.forEach(function (group) {
        if (isObject(whole[group])) camera[group] = Object.assign({}, whole[group]);
      });
      if (isObject(whole.projection) && whole.projection.type) {
        camera.projection = {type: whole.projection.type};
      }
      return {whole: true, camera: camera};
    }
    GROUPS.forEach(function (group) {
      var value = relayout["scene.camera." + group];
      var target = null;
      if (isObject(value)) target = Object.assign({}, value);
      AXES.forEach(function (axis) {
        var key = "scene.camera." + group + "." + axis;
        if (Object.prototype.hasOwnProperty.call(relayout, key)) {
          target = target || {};
          target[axis] = relayout[key];
        }
      });
      if (target) camera[group] = target;
    });
    var projection = relayout["scene.camera.projection"];
    if (isObject(projection) && projection.type) camera.projection = {type: projection.type};
    if (relayout["scene.camera.projection.type"]) {
      camera.projection = {type: relayout["scene.camera.projection.type"]};
    }
    return {whole: false, camera: camera};
  }

  /* Merge a newer relayout into an older one for the same fence. A newer
   * whole camera is the complete pose and wins outright. */
  function mergeRelayout(older, newer) {
    if (!isObject(older) || wholeCamera(newer)) return newer;
    var a = parseCamera(older);
    var b = parseCamera(newer);
    var camera = {};
    GROUPS.forEach(function (group) {
      if (a.camera[group] || b.camera[group]) {
        camera[group] = Object.assign({}, a.camera[group] || {}, b.camera[group] || {});
      }
    });
    var projection = b.camera.projection || a.camera.projection;
    if (projection) camera.projection = {type: projection.type};
    if (a.whole) return {"scene.camera": camera};
    var dotted = {};
    GROUPS.forEach(function (group) {
      if (camera[group]) dotted["scene.camera." + group] = camera[group];
    });
    if (projection) dotted["scene.camera.projection.type"] = projection.type;
    return dotted;
  }

  function sameFence(left, right) {
    return String(left.scene_id) === String(right.scene_id) &&
      String(left.scene_generation) === String(right.scene_generation) &&
      String(left.camera_revision) === String(right.camera_revision);
  }

  function mergeCapture(older, newer) {
    if (!older || !sameFence(older, newer)) return newer;
    var out = Object.assign({}, newer);
    out.relayout = mergeRelayout(older.relayout, newer.relayout);
    return out;
  }

  function setPropsAvailable() {
    var clientside = root.dash_clientside;
    return !!(clientside && typeof clientside.set_props === "function");
  }

  function defaultSend(capture) {
    if (!setPropsAvailable()) return false;
    root.dash_clientside.set_props(CAPTURE_STORE, {data: capture});
    return true;
  }

  function createQueue(options) {
    var opts = options || {};
    var now = opts.now || function () { return Date.now(); };
    var later = opts.setTimeout || function (fn, ms) { return root.setTimeout(fn, ms); };
    var cancel = opts.clearTimeout || function (id) { root.clearTimeout(id); };
    var send = opts.send || defaultSend;
    var canQueue = opts.send ? function () { return true; } : setPropsAvailable;
    var pending = {};
    var order = [];
    var timers = {};
    var settledAt = {};
    var closed = {};
    var commitSeq = 0;
    var inflight = null;
    var spacingTimer = null;
    var stats = {offered: 0, sent: 0, superseded: 0, discarded: 0, acked: 0, timeouts: 0};

    function clearTimer(id) {
      if (timers[id] !== undefined) {
        cancel(timers[id]);
        delete timers[id];
      }
    }

    function remove(id) {
      clearTimer(id);
      delete pending[id];
      var index = order.indexOf(id);
      if (index >= 0) order.splice(index, 1);
    }

    function arm(id, delay) {
      clearTimer(id);
      timers[id] = later(function () {
        delete timers[id];
        var entry = pending[id];
        if (!entry) return;
        entry.ready = true;
        pump(false);
      }, delay);
    }

    function spacingWait(id, capture) {
      if (wholeCamera(capture.relayout)) return 0;
      var last = settledAt[id];
      if (!last) return 0;
      var wait = last + MIN_SPACING_MS - now();
      return wait > 0 ? wait : 0;
    }

    function armSpacing(wait) {
      if (spacingTimer !== null) return;
      spacingTimer = later(function () {
        spacingTimer = null;
        pump(false);
      }, wait);
    }

    function release() {
      if (!inflight) return;
      cancel(inflight.timer);
      var id = inflight.scene_id;
      if (!closed[id]) settledAt[id] = now();
      inflight = null;
      pump(false);
    }

    function pageId() {
      if (!root.__mvClientId) {
        root.__mvClientId = "mv-" + Math.random().toString(36).slice(2, 12);
      }
      return root.__mvClientId;
    }

    function dispatch(capture, inline) {
      commitSeq += 1;
      capture.commit_seq = commitSeq;
      capture.commit_page = pageId();
      var id = String(capture.scene_id);
      var token = {scene_id: id, seen: false, timer: null};
      token.timer = later(function () {
        if (inflight !== token || token.seen) return;
        stats.timeouts += 1;
        release();
      }, REQUEST_START_TIMEOUT_MS);
      inflight = token;
      stats.sent += 1;
      if (inline) return capture;
      if (!send(capture)) {
        cancel(token.timer);
        inflight = null;
      }
      return null;
    }

    /* Send the oldest ready pose when the slot is free. ``inline`` means
     * the caller is the Dash relayout callback, which returns the capture
     * as its own output. */
    function pump(inline) {
      if (inflight) return null;
      for (var i = 0; i < order.length; i++) {
        var id = order[i];
        var entry = pending[id];
        if (!entry || !entry.ready) continue;
        var wait = spacingWait(id, entry.capture);
        if (wait > 0) {
          armSpacing(wait);
          continue;
        }
        remove(id);
        return dispatch(entry.capture, inline);
      }
      return null;
    }

    function offer(capture, mode) {
      if (!capture || !capture.scene_id) return capture;
      if (!canQueue()) return capture;
      stats.offered += 1;
      var id = String(capture.scene_id);
      delete closed[id];
      var entry = pending[id];
      if (entry) {
        stats.superseded += 1;
        entry.capture = mergeCapture(entry.capture, capture);
      } else {
        entry = pending[id] = {capture: capture, ready: false, mode: mode};
        order.push(id);
      }
      entry.mode = mode;
      if (mode === "wheel") {
        entry.ready = false;
        arm(id, WHEEL_SETTLE_MS);
      } else if (mode === "live") {
        entry.ready = false;
        clearTimer(id);
      } else {
        entry.ready = true;
        clearTimer(id);
      }
      return pump(true);
    }

    function flush() {
      order.forEach(function (id) {
        clearTimer(id);
        if (pending[id]) pending[id].ready = true;
      });
      return pump(false);
    }

    function noteGestureEnd(kind) {
      order.slice().forEach(function (id) {
        var entry = pending[id];
        if (!entry || entry.mode !== "live") return;
        if (kind === "cancel") {
          stats.discarded += 1;
          remove(id);
          return;
        }
        arm(id, POINTER_SETTLE_MS);
      });
    }

    /* The accepted camera for ``id`` changed. A pending pose stamped with an
     * older revision or another generation cannot be stored any more. */
    function noteServerCamera(id, accepted) {
      var key = String(id || "");
      var entry = pending[key];
      if (!entry || !accepted) return;
      var capture = entry.capture;
      var stale = false;
      var serverRevision = Number(accepted.camera_revision);
      var poseRevision = Number(capture.camera_revision);
      if (Number.isFinite(serverRevision) && Number.isFinite(poseRevision) && poseRevision < serverRevision) {
        stale = true;
      }
      var generation = accepted.scene_generation;
      if (generation !== undefined && generation !== null && generation !== "" &&
          capture.scene_generation !== undefined && capture.scene_generation !== null &&
          String(capture.scene_generation) !== String(generation)) {
        stale = true;
      }
      if (!stale) return;
      stats.discarded += 1;
      remove(key);
    }

    function noteRequestStarted(abort) {
      if (!inflight) return null;
      var token = inflight;
      token.seen = true;
      cancel(token.timer);
      token.timer = later(function () {
        if (inflight !== token) return;
        stats.timeouts += 1;
        if (abort) abort();
        else release();
      }, REQUEST_SETTLE_TIMEOUT_MS);
      return token;
    }

    function noteRequestSettled(token) {
      if (!token || inflight !== token) return;
      stats.acked += 1;
      release();
    }

    function forget(sceneId) {
      var id = String(sceneId || "");
      if (!id) return;
      closed[id] = true;
      if (pending[id]) {
        stats.discarded += 1;
        remove(id);
      }
      delete settledAt[id];
    }

    function snapshot() {
      return {
        inflight: inflight ? inflight.scene_id : null,
        pending: order.map(function (id) {
          return {scene_id: id, mode: pending[id].mode, ready: !!pending[id].ready};
        }),
        stats: Object.assign({}, stats),
      };
    }

    return {
      offer: offer,
      flush: flush,
      noteGestureEnd: noteGestureEnd,
      noteServerCamera: noteServerCamera,
      noteRequestStarted: noteRequestStarted,
      noteRequestSettled: noteRequestSettled,
      forget: forget,
      snapshot: snapshot,
    };
  }

  function changesCapture(bodyText) {
    if (!bodyText || bodyText.indexOf(CAPTURE_PROP) === -1) return false;
    try {
      var changed = JSON.parse(bodyText).changedPropIds || [];
      return changed.indexOf(CAPTURE_PROP) !== -1;
    } catch (error) {
      return false;
    }
  }

  root.MatterVisCameraCommit = {
    create: createQueue,
    mergeRelayout: mergeRelayout,
    changesCapture: changesCapture,
    constants: {
      WHEEL_SETTLE_MS: WHEEL_SETTLE_MS,
      POINTER_SETTLE_MS: POINTER_SETTLE_MS,
      MIN_SPACING_MS: MIN_SPACING_MS,
      REQUEST_START_TIMEOUT_MS: REQUEST_START_TIMEOUT_MS,
      REQUEST_SETTLE_TIMEOUT_MS: REQUEST_SETTLE_TIMEOUT_MS,
      ACK_DRAIN_MS: ACK_DRAIN_MS,
    },
  };
  if (root.__mvCameraCommitQueue) return;
  var queue = createQueue();
  root.__mvCameraCommitQueue = queue;
  root.__mvCameraCommitDiag = function () { return queue.snapshot(); };

  if (typeof root.fetch === "function" && !root.fetch.__mvCameraCommit) {
    var originalFetch = root.fetch;
    var wrapped = function (input, init) {
      var url = typeof input === "string" ? input : (input && input.url) || "";
      var bodyText = init && typeof init.body === "string" ? init.body : "";
      var token = null;
      if (String(url).indexOf("_dash-update-component") !== -1 && changesCapture(bodyText)) {
        var controller = root.AbortController && new root.AbortController();
        var upstream = init.signal || (input && input.signal);
        var abort = function () { controller.abort(); };
        token = queue.noteRequestStarted(controller ? abort : null);
        if (controller && token) {
          if (upstream && upstream.aborted) abort();
          else if (upstream) upstream.addEventListener("abort", abort, {once: true});
          init = Object.assign({}, init, {signal: controller.signal});
        }
      }
      var result = token && controller ? originalFetch.call(this, input, init) : originalFetch.apply(this, arguments);
      if (!token || !result || typeof result.then !== "function") return result;
      var settle = function () {
        if (controller && upstream) upstream.removeEventListener("abort", abort);
        root.setTimeout(function () { queue.noteRequestSettled(token); }, ACK_DRAIN_MS);
      };
      /* Read a clone so Dash still owns the body. This callback is
       * registered before Dash's own, so the clone is taken first. */
      result.then(function (response) {
        var drained = response && typeof response.clone === "function"
          ? response.clone().text() : null;
        return Promise.resolve(drained).then(settle, settle);
      }, settle);
      return result;
    };
    wrapped.__mvCameraCommit = true;
    root.fetch = wrapped;
  }

  var doc = root.document;
  if (doc && typeof doc.addEventListener === "function") {
    doc.addEventListener("pointerdown", function () { queue.flush(); }, true);
    doc.addEventListener("pointerup", function () { queue.noteGestureEnd("pointer"); }, true);
    doc.addEventListener("pointercancel", function () { queue.noteGestureEnd("cancel"); }, true);
    doc.addEventListener("visibilitychange", function () {
      if (doc.visibilityState === "hidden") queue.flush();
    });
  }
  if (typeof root.addEventListener === "function") {
    root.addEventListener("pagehide", function () { queue.flush(); });
  }
})();
