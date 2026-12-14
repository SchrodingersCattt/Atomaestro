/* Idle state-sync gate (issue 411).

The browser clock ``state-sync-clock`` ticks here, in the page. It is not a
server request. Each tick decides two things:

* Figure fallback. ``state-sync-figure`` is written only while the figure
  fallback in ``mattervis.js`` is active (``__mattervisFigureFallbackActive``).
  That flag is set before the WebSocket has delivered a real view message
  and again after the socket closes or fails; it is cleared by the first
  real view envelope. A socket that is merely open does not clear it. With
  a healthy figure socket this gate writes nothing, so the Dash HTTP figure
  fallback does not run at all.
* State probe. ``state-sync-probe`` asks the server, in one small request,
  whether the selected scene's controls, its source-frame panel or this
  page's extension focus have anything to deliver. The server answers by
  waking only the consumer that has work. While the figure socket is
  healthy the probe is sent at most once per ``PROBE_MS``. A WebSocket
  message that carries a new server ``version`` sends it at once (at most
  once per ``NOTIFY_MIN_MS``), so an Agent edit does not wait for the
  next probe. Without a healthy socket the probe follows every clock tick,
  which is the cadence the old interval had.

A disabled ``agent-state-poll`` still pauses this gate: callers and tests
that pause polling keep pausing every background state request. The clock
latches that flag. A WebSocket ``version`` that arrives while it is paused
is remembered and does not write ``state-sync-probe``; the next tick after
polling resumes sends that probe.
*/
(function (root) {
  "use strict";

  var PROBE_MS = 1000;
  var NOTIFY_MIN_MS = 250;
  var SENTINEL_ID = "state-sync-sentinel";
  var gate = {
    lastProbe: -Infinity,
    notified: 0,
    seen: 0,
    version: null,
    seq: 0,
    paused: false,
  };

  function clock() {
    return Date.now();
  }

  function wake(previous, now) {
    gate.seq += 1;
    var n = Number(previous && previous.n) || 0;
    return {n: n + 1, seq: gate.seq, at: now};
  }

  /* Pure decision used by the clientside callback and the contract test. */
  function decide(input) {
    var now = Number(input.now);
    var paused = !!input.paused;
    var fallback = !!input.fallback;
    if (paused) return {probe: false, figure: false};
    var notified = Number(input.notified || 0) !== Number(input.seen || 0);
    var due = now - Number(input.lastProbe) >= PROBE_MS;
    return {probe: fallback || notified || due, figure: fallback};
  }

  function tick(probe, figure, paused) {
    gate.paused = !!paused;
    var clientside = root.dash_clientside || {};
    var skip = clientside.no_update;
    var now = clock();
    var verdict = decide({
      now: now,
      paused: paused,
      fallback: root.__mattervisFigureFallbackActive,
      notified: gate.notified,
      seen: gate.seen,
      lastProbe: gate.lastProbe,
    });
    var probeOut = skip;
    var figureOut = skip;
    if (verdict.probe) {
      gate.lastProbe = now;
      gate.seen = gate.notified;
      probeOut = wake(probe, now);
    }
    if (verdict.figure) figureOut = wake(figure, now);
    return [probeOut, figureOut];
  }

  /* Called by the figure WebSocket for every message. A changed server
   * version is the existing change notification; it moves the probe
   * forward instead of waiting for the reconciliation period. */
  function noteServerVersion(version) {
    if (version === undefined || version === null) return false;
    if (gate.version === version) return false;
    gate.version = version;
    gate.notified += 1;
    if (gate.paused) return true;
    var now = clock();
    if (now - gate.lastProbe < NOTIFY_MIN_MS) return true;
    var clientside = root.dash_clientside;
    var documentRef = root.document;
    if (!clientside || typeof clientside.set_props !== "function") return true;
    if (!documentRef || !documentRef.getElementById || !documentRef.getElementById(SENTINEL_ID)) return true;
    try {
      gate.lastProbe = now;
      gate.seen = gate.notified;
      clientside.set_props("state-sync-probe", {data: wake(null, now)});
    } catch (error) {
      /* The next clock tick sends the probe instead. */
      gate.lastProbe = -Infinity;
    }
    return true;
  }

  root.MatterVisStateSync = {
    PROBE_MS: PROBE_MS,
    NOTIFY_MIN_MS: NOTIFY_MIN_MS,
    decide: decide,
    tick: tick,
    noteServerVersion: noteServerVersion,
    _gate: gate,
  };
})(typeof window !== "undefined" ? window : globalThis);
