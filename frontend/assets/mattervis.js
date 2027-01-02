/* MatterVis — unified frontend module.
 *
 * Consolidates shared utilities, a single MutationObserver, and
 * per-feature handlers that previously lived in 9 separate IIFE files
 * each with their own observer + duplicate utilities.
 */
(function () {
  // ── Shared utilities (was duplicated in 3+ files) ──────────────
  function graphDiv() {
    const root = document.getElementById("crystal-graph");
    return root ? root.querySelector(".js-plotly-plot") : null;
  }

  function decodeCustomdata(cd) {
    if (!Array.isArray(cd) || cd.length === 0) return null;
    const kind = cd[0];
    if (kind === "atom") return { kind:"atom", index:cd[1], label:cd[2], element:cd[3], is_minor:!!cd[4], fragment_label:cd[5]||"", id:cd[6]||("atom:index:"+cd[1]), source_index:cd[7], image_shift:cd[8], disorder_group:cd[9], part:cd[10]||"" };
    if (kind === "polyhedron") return { kind:"polyhedron", spec_id:cd[1], fragment_label:cd[2]||"", is_anchor:!!cd[3], id:cd[4]||("polyhedron:"+cd[1]+":"+cd[2]), source_index:cd[5], image_shift:cd[6] };
    if (kind === "bond") return { kind:"bond", label_pair:cd[1], element_pair:cd[2], is_minor:!!cd[3], id:cd[4]||("bond:"+cd[1]), endpoint_ids:[cd[5],cd[6]] };
    if (kind === "facet") return { kind:"facet", id:String(cd[1]||""), miller:cd[2], parent_id:"morphology:bfdh-morphology" };
    return null;
  }

  // Mesh3d has used both pointNumber and pointIndex in Plotly event payloads
  // across releases.  Some versions also expose the underlying cell as
  // faceNumber/faceIndex.  Always prefer an explicit face ordinal and never
  // let null coerce to zero: a zero fallback would select the first facet for
  // clicks whose event did not carry an ordinal at all.
  function meshFaceOrdinal(point) {
    if (!point || typeof point !== "object") return -1;
    const keys = ["faceNumber", "faceIndex", "pointNumber", "pointIndex"];
    for (let i = 0; i < keys.length; i++) {
      const raw = point[keys[i]];
      if (raw === undefined || raw === null || raw === "") continue;
      const value = Number(raw);
      if (Number.isInteger(value) && value >= 0) return value;
    }
    return -1;
  }

  function faceIdAt(meta, point) {
    const faceIds = meta && Array.isArray(meta.face_ids) ? meta.face_ids : [];
    const vertexIds = meta && Array.isArray(meta.vertex_face_ids) ? meta.vertex_face_ids : [];
    if (!point || typeof point !== "object") return null;
    // Plotly's faceNumber/faceIndex are triangle ordinals.  In releases
    // exposing only pointNumber/pointIndex, those values are vertex ordinals
    // and must use the explicit per-vertex map emitted by MatterVis.
    const hasFaceOrdinal = point.faceNumber !== undefined && point.faceNumber !== null && point.faceNumber !== ""
      || point.faceIndex !== undefined && point.faceIndex !== null && point.faceIndex !== "";
    const ordinal = meshFaceOrdinal(point);
    const ids = hasFaceOrdinal || !vertexIds.length ? faceIds : vertexIds;
    return ordinal >= 0 && ordinal < ids.length && ids[ordinal]
      ? String(ids[ordinal])
      : null;
  }

  function setDashStore(id, data) {
    if (!window.dash_clientside || typeof window.dash_clientside.set_props !== "function") return false;
    try { window.dash_clientside.set_props(id, {data:data}); return true; }
    catch (_) { return false; }
  }

  /* A graph binding owns the listeners it adds. dispose() removes every
   * one of them; a handler wrapped by add() does nothing once disposed. */
  function listenerOwner() {
    const entries = [];
    const owner = {
      live: true,
      add: function (target, type, handler, options) {
        if (!target || typeof target.addEventListener !== "function") return;
        const wrapped = function (event) { if (owner.live) return handler(event); };
        target.addEventListener(type, wrapped, options);
        entries.push({target: target, type: type, handler: wrapped, options: options});
      },
      count: function () { return entries.length; },
      dispose: function () {
        owner.live = false;
        entries.splice(0).forEach(function (entry) {
          try { entry.target.removeEventListener(entry.type, entry.handler, entry.options); } catch (_) {}
        });
        if (typeof owner.cleanup === "function") {
          try { owner.cleanup(); } catch (_) {}
        }
      },
    };
    return owner;
  }

  // ── Interaction state (graph_interaction_store.js) ─────────────
  const INTERACTION_SETTLE_MS = 40;
  let interactionActive = false, settleTimer = null, gestureGeneration = 0;
  let interactionSettled = Promise.resolve(), endInteraction = null;
  let pendingFigurePush = null;
  const pendingFigureByScene = Object.create(null);
  const latestFigureSeqByScene = Object.create(null);
  let sceneTabIntentId = null, sceneTabIntentAt = 0;
  let sceneTabIntentSource = null;
  const pendingFigureRetryTimers = Object.create(null);
  let renderServerEpoch = null;
  const expectedRenderRevisionByScene = Object.create(null);
  const expectedCameraRevisionByScene = Object.create(null);
  const expectedSceneGenerationByScene = Object.create(null);
  const MAX_RENDER_QUEUE = 32;

  function incomingTracesForWitness(args, objectFigure) {
    if (objectFigure && args[1]) return Array.isArray(args[1].data) ? args[1].data : [];
    return Array.isArray(args[1]) ? args[1] : [];
  }
  function traceCensus(traces) {
    const list = Array.isArray(traces) ? traces : [];
    let coordinates = 0;
    let visibleCoordinates = 0;
    list.forEach(function (trace) {
      const x = trace && trace.x;
      const count = x && typeof x.length === "number" ? x.length : 0;
      coordinates += count;
      if (trace && trace.visible !== false && count) visibleCoordinates += count;
    });
    return {traces: list.length, coordinates: coordinates, visible_coordinates: visibleCoordinates};
  }
  function witnessCamera(layout) {
    const camera = layout && layout.scene && layout.scene.camera;
    if (!camera || typeof camera !== "object") return null;
    const projection = camera.projection;
    return {
      eye: camera.eye || null,
      center: camera.center || null,
      up: camera.up || null,
      projection: projection && (projection.type || projection) || null,
    };
  }
  function witnessUirevision(layout) {
    if (!layout) return null;
    if (layout.scene && layout.scene.uirevision !== undefined) return layout.scene.uirevision;
    return layout.uirevision !== undefined ? layout.uirevision : null;
  }
  /* The last complete-frame decisions stay on the graph node that Plotly
   * already mounted. The diagnostic module writes the attribute; this
   * function only describes the frame. It does not choose a selection or
   * whether the frame is painted. A disabled witness records nothing. */
  function noteFrameWitness(gd, layout, traces, decision) {
    try {
      const witness = window.MatterVisFrameWitness;
      if (!gd || !witness || typeof witness.note !== "function") return;
      if (typeof witness.enabled === "function" && !witness.enabled()) return;
      const render = renderMetadataFromLayout(layout);
      witness.note(gd, {
        at: new Date().toISOString(),
        decision: decision,
        scene_id: render && render.scene_id || null,
        scene_generation: render && render.scene_generation !== undefined ? render.scene_generation : null,
        render_revision: render && render.render_revision !== undefined ? Number(render.render_revision) : null,
        camera_revision: render && render.camera_revision !== undefined ? Number(render.camera_revision || 0) : null,
        server_started_at: render && render.server_started_at || null,
        uirevision: witnessUirevision(layout),
        incoming: traceCensus(traces),
        canvas: traceCensus(gd.data),
        camera: witnessCamera(layout),
        delivered: gd.__mvDeliveredFrame || null,
      });
    } catch (_) {}
  }

  /* Plotly work is asynchronous.  Keep one bounded FIFO per graph so a
   * burst of camera commands or duplicate Dash/WS frames cannot grow an
   * unbounded promise chain.  Dropped entries are already superseded by a
   * newer frame; resolving them lets their callers recover and continue. */
  function frameSupersedes(next, queued) {
    if (!next || !queued || !next.scene || next.scene !== queued.scene) return false;
    if (queued.pending && !next.pending) return true;
    if (next.pending && !queued.pending) return false;
    if (next.generation !== queued.generation) return next.generation > queued.generation;
    if (next.revision !== queued.revision) return next.revision > queued.revision;
    if (next.camera !== queued.camera) return next.camera > queued.camera;
    return true;
  }
  function loadingPlaceholder(layout) {
    return !!(layout && layout.meta && layout.meta.mattervis_pending);
  }
  function enqueueRender(gd, task, options) {
    if (!gd || typeof task !== "function") return Promise.resolve(gd);
    let queue = gd.__mvRenderQueueState;
    if (!queue) {
      queue = {items: [], running: false, last: Promise.resolve(gd)};
      gd.__mvRenderQueueState = queue;
    }
    if (queue.items.length >= MAX_RENDER_QUEUE) {
      const dropped = queue.items.splice(0);
      dropped.forEach(function (item) {
        if (options && options.rejectDropped) item.reject(new Error("render queue overflow"));
        else item.resolve(gd);
      });
    }
    // A newer committed frame replaces one for the same scene that has not
    // started. Newer is a higher scene generation, or the same generation
    // and a higher render or camera revision. Empty data is not that
    // comparison. A loading placeholder does not replace a committed frame.
    if (options && options.supersede) {
      const next = options.supersede;
      queue.items = queue.items.filter(function (item) {
        if (!frameSupersedes(next, item.supersede)) return true;
        item.resolve(gd);
        return false;
      });
    }
    const result = new Promise(function (resolve, reject) {
      queue.items.push({
        task: task,
        resolve: resolve,
        reject: reject,
        isCurrent: options && options.isCurrent,
        frameKey: options && options.frameKey,
        supersede: options && options.supersede,
      });
    });
    queue.last = result.catch(function () { return gd; });
    gd.__mvRenderQueue = queue.last;
    function pump() {
      if (queue.running || !queue.items.length) return;
      const item = queue.items.shift();
      if (item.isCurrent && !item.isCurrent()) {
        item.reject(new Error("stale render command"));
        pump();
        return;
      }
      queue.running = true;
      Promise.resolve().then(item.task).then(item.resolve, item.reject).then(function () {
        queue.running = false;
        pump();
      }, function () {
        queue.running = false;
        pump();
      });
    }
    pump();
    return result;
  }
  /* Set only around a relayout issued by the queue task that is already
   * running. External relayouts see a running queue and wait behind it. */
  function runAsQueueOwner(gd, fn) {
    const state = gd && gd.__mvRenderQueueState;
    if (!state || !state.running) return fn();
    const previous = state.reentrantToken;
    const token = {};
    state.reentrantToken = token;
    let value;
    try {
      value = fn();
    } catch (err) {
      if (state.reentrantToken === token) state.reentrantToken = previous;
      throw err;
    }
    const finish = function () {
      if (state.reentrantToken === token) state.reentrantToken = previous;
    };
    if (value && typeof value.then === "function") {
      return value.then(function (result) { finish(); return result; }, function (err) { finish(); throw err; });
    }
    finish();
    return value;
  }
  window.MatterVisRenderQueue = window.MatterVisRenderQueue || {
    enqueue: enqueueRender,
    maxPending: MAX_RENDER_QUEUE,
  };
  function figurePushIsCurrent(p) {
    return !!(p && typeof p.isCurrent === "function" && p.isCurrent());
  }
  /* Plotly has never drawn into this node: no layout, no full layout and no
   * event emitter. Only dcc.Graph's own call can mount it; the typed
   * submitter needs a mounted .js-plotly-plot and returns without one. */
  function graphNeverMounted(gd) {
    return !!(gd && typeof gd === "object" && !gd._fullLayout && !gd.layout &&
      typeof gd.on !== "function");
  }
  function sceneIdFromTabNode(node) {
    if (!node || !node.id) return null;
    // Compact scene chips use a JSON id on their select button, while
    // dcc.Tab wrappers use the scene-tab-* convention.
    if (node.id[0] === "{" || node.id[0] === "[") {
      try {
        const parsed = JSON.parse(node.id);
        if (parsed && parsed.scene_id) return String(parsed.scene_id);
      } catch (_) {}
    }
    if (node.id.indexOf("scene-tab-") !== 0) return null;
    if (node.id.indexOf("scene-tab-close-") === 0) return null;
    if (node.id === "scene-tabs" || node.id === "scene-tab-close-row") return null;
    // Labels are nested inside the dcc.Tab and carry their own stable id.
    if (node.id.indexOf("scene-tab-label-") === 0) {
      return node.id.slice("scene-tab-label-".length);
    }
    return node.id.slice("scene-tab-".length);
  }
  function noteSceneTabIntent(target) {
    const node = target && target.closest ? target.closest("[id^='scene-tab-']") : null;
    const sceneId = sceneIdFromTabNode(node);
    if (!sceneId) return;
    sceneTabIntentId = sceneId;
    sceneTabIntentAt = Date.now();
    sceneTabIntentSource = "pointer";
    if (typeof window.MatterVisInvalidateSemanticHover === "function") {
      window.MatterVisInvalidateSemanticHover();
    }
    resyncScene(sceneId);
  }
  function sceneResyncPayloads(rows) {
    // The journal for one scene can end on a camera envelope. That envelope
    // cannot paint a canvas that is still showing another scene, and the
    // geometry frame is an earlier row. Deliver the newest figure first,
    // then a later camera envelope so the pose is not left behind.
    const list = Array.isArray(rows) ? rows : [];
    let figureIndex = -1;
    for (let index = list.length - 1; index >= 0; index -= 1) {
      const item = list[index];
      if (item && item.figure && item.figure.data) {
        figureIndex = index;
        break;
      }
    }
    if (figureIndex < 0) return list.length ? [list[list.length - 1]] : [];
    const payloads = [list[figureIndex]];
    const latest = list[list.length - 1];
    if (latest && latest !== list[figureIndex]) payloads.push(latest);
    return payloads;
  }
  /* One journal response for the scene being resynced. The owner in
   * scene_resync.js does the fetch, the single retry timer, cancellation
   * and the deadline; this decides what the response means for the page. */
  function sceneResyncVerdict(sceneId, body) {
    const rows = (body && body.updates || []).filter(function (item) {
      return item && String(item.scene_id || "") === String(sceneId) && (item.figure || item.type === "view_update" || item.type === "render_error");
    });
    const payloads = sceneResyncPayloads(rows);
    const pending = !!(body && body.pending);
    const hasFigure = payloads.some(function (item) {
      return item && item.figure && item.figure.data;
    });
    if (body && body.terminal) return {status: "stop"};
    const canSubmit = !!(window.MatterVisViewUpdates && typeof window.MatterVisViewUpdates.submit === "function");
    if (payloads.length && canSubmit) {
      // Feed resync frames through the same scene/sequence fence as the
      // live transport.  A rapid tab switch can make the selected scene
      // change between the fetch and submit; calling the typed submitter
      // directly would drop that frame as "stale" with no retry, leaving
      // the newly selected canvas on the previous scene.
      payloads.forEach(function (payload) {
        if (typeof window.__mvHandleFigurePayload === "function") {
          window.__mvHandleFigurePayload(payload);
        } else {
          Promise.resolve(window.MatterVisViewUpdates.submit(payload)).catch(function (error) {
            console.error("MatterVis scene resync failed", error);
          });
        }
      });
    }
    // A camera envelope cannot paint a canvas that still shows another
    // scene. Keep asking until the geometry frame is in the journal; the
    // owner caps the attempts and the wall-clock wait.
    return hasFigure && canSubmit ? {status: "done"} : {status: "retry", pending: pending};
  }
  /* Every entry point (tab pointer intent, observed DOM selection,
   * programmatic selection) funnels into the page's single resync owner.
   * A new scene supersedes and aborts the previous chain; the same scene
   * joins the live chain. */
  function resyncScene(sceneId) {
    if (!sceneId) return;
    const owner = window.MatterVisSceneResync;
    if (!owner || typeof owner.start !== "function") return;
    owner.start(String(sceneId), sceneResyncVerdict);
  }
  function sceneTabNodeForId(sceneId) {
    if (sceneId === null || sceneId === undefined || sceneId === "") return null;
    const root = document.getElementById("scene-tabs");
    if (!root || typeof root.querySelectorAll !== "function") return null;
    const wanted = String(sceneId);
    const nodes = root.querySelectorAll("[id^='scene-tab-']");
    for (let index = 0; index < nodes.length; index += 1) {
      const node = nodes[index];
      if (sceneIdFromTabNode(node) === wanted) return node;
    }
    return null;
  }
  function selectedSceneTabId() {
    const root = document.getElementById("scene-tabs");
    if (!root || typeof root.querySelector !== "function") return null;
    // The compact chip is the visible selector.  Hidden dcc.Tab wrappers can
    // retain a stale selected class while Dash applies the chip change; query
    // the chip first so scroll/routing follows the scene the user sees.
    const selected = root.querySelector(".scene-tab-chip--selected .tab-select") ||
      root.querySelector("[aria-selected='true'], .tab--selected, .dash-tab--selected, .rc-tabs-tab-active");
    if (!selected) return null;
    const node = sceneIdFromTabNode(selected)
      ? selected
      : (selected.closest ? selected.closest("[id^='scene-tab-']") : null);
    return sceneIdFromTabNode(node);
  }
  // One catalog read. HTML data-display-name is a projection written from
  // the same catalog; tab text is never the name.
  const sceneCatalogLabels = Object.create(null);
  let notedSceneLabel = "";
  function rememberSceneCatalog(message) {
    if (!message || !Array.isArray(message.scenes)) return;
    Object.keys(sceneCatalogLabels).forEach(function (key) {
      delete sceneCatalogLabels[key];
    });
    message.scenes.forEach(function (scene) {
      if (!scene || scene.id === undefined || scene.id === null || scene.id === "") return;
      sceneCatalogLabels[String(scene.id)] = String(scene.label || "").trim();
    });
  }
  function catalogLabelFor(sceneId) {
    if (sceneId === undefined || sceneId === null || sceneId === "") return "";
    const label = sceneCatalogLabels[String(sceneId)];
    return label ? String(label) : "";
  }
  function attributeText(node, name) {
    if (!node || typeof node.getAttribute !== "function") return null;
    var present = typeof node.hasAttribute === "function"
      ? node.hasAttribute(name)
      : node.getAttribute(name) != null;
    if (!present) return null;
    return String(node.getAttribute(name)).trim();
  }
  function projectedDisplayName(node) {
    var named = attributeText(node, "data-display-name");
    if (named !== null) return named;
    if (node && typeof node.querySelector === "function") {
      named = attributeText(node.querySelector("[data-display-name]"), "data-display-name");
      if (named !== null) return named;
    }
    return null;
  }
  function projectedDisplayNameForScene(sceneId) {
    if (sceneId === null || sceneId === undefined || sceneId === "") return null;
    if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") return null;
    var nodes = document.querySelectorAll("[data-scene-id]");
    if (!nodes || !nodes.length) return null;
    var wanted = String(sceneId);
    for (var index = 0; index < nodes.length; index += 1) {
      var node = nodes[index];
      if (attributeText(node, "data-scene-id") !== wanted) continue;
      var named = attributeText(node, "data-display-name");
      if (named !== null) return named;
    }
    return null;
  }
  function sceneLabelFor(sceneId, node) {
    var fromCatalog = catalogLabelFor(sceneId);
    if (fromCatalog) return fromCatalog;
    var projected = projectedDisplayName(node);
    if (projected !== null) return projected;
    return projectedDisplayNameForScene(sceneId);
  }
  function renderedProjectionLabel(tab) {
    // Staleness check only. The catalog message supplies the replacement
    // name; this reads the projection currently painted on the tab.
    var projected = projectedDisplayName(tab);
    if (projected !== null) return projected;
    var sceneId = null;
    if (tab && typeof tab.id === "string" &&
        tab.id.indexOf("scene-tab-") === 0 &&
        tab.id.indexOf("scene-tab-close-") !== 0 &&
        tab.id.indexOf("scene-tab-label-") !== 0 &&
        tab.id !== "scene-tabs") {
      sceneId = tab.id.slice("scene-tab-".length);
    }
    projected = projectedDisplayNameForScene(sceneId);
    if (projected !== null) return projected;
    if (!tab) return null;
    var text = typeof tab.querySelector === "function" ? tab.querySelector(".scene-tab-text") : null;
    if (text) return String(text.textContent || "").trim();
    if (typeof tab.textContent === "string") {
      var raw = String(tab.textContent).replace(/\s+/g, " ").trim();
      return raw || null;
    }
    return null;
  }
  window.MatterVisSceneLabels = {
    remember: rememberSceneCatalog,
    labelFor: sceneLabelFor,
    catalogLabel: catalogLabelFor,
  };
  // Keep the last real DOM selection so attribute churn on a tab (for
  // example, a tooltip/class update) cannot repeatedly scroll the active tab.
  // A null selection is transient while Dash swaps tab nodes; retain the last
  // known scene so that clearing and restoring the same selection is a no-op.
  function noteLoadedScene(sceneId, node) {
    const status = document.getElementById("upload-status");
    if (!status) return;
    const current = String(status.textContent || "").trim();
    if (/^Uploading\b/.test(current)) return;
    const tab = node || sceneTabNodeForId(sceneId);
    const label = sceneLabelFor(sceneId, tab);
    if (!label) return;
    notedSceneLabel = label;
    status.textContent = "Loaded: " + label;
    status.style.color = "#047857";
    status.className = "";
  }
  let observedSceneTabId = null;
  let pendingSceneTabScrollId = null;
  let lastScrolledSceneId = null;
  function syncSceneTabSelection(schedule) {
    const current = selectedSceneTabId();
    if (!current) return;
    const changed = observedSceneTabId !== null &&
      String(current) !== String(observedSceneTabId);
    observedSceneTabId = String(current);
    if (changed && pendingSceneTabScrollId !== null &&
        String(current) !== String(pendingSceneTabScrollId)) {
      pendingSceneTabScrollId = null;
    }
    const pendingMatches = pendingSceneTabScrollId !== null &&
      String(current) === String(pendingSceneTabScrollId);
    // A Dash tab can report its old selected class for several turns after
    // the browser has already requested a new scene. Re-fetch that scene's
    // newest frame at the DOM selection barrier so a frame rejected against
    // the old canvas is not lost.
    if (changed) {
      resyncScene(String(current));
      noteLoadedScene(String(current));
    }
    if (schedule && String(current) !== lastScrolledSceneId &&
        (changed || pendingMatches)) {
      scheduleSceneTabScroll(current);
    }
  }
  function scrollSceneTabIntoView(sceneId) {
    const root = document.getElementById("scene-tabs");
    if (!root) return false;
    const hasExplicitSceneId = sceneId !== null && sceneId !== undefined && sceneId !== "";
    let tab = hasExplicitSceneId ? sceneTabNodeForId(sceneId) : null;
    // An upload selects its new scene before Dash paints the corresponding
    // tab node. Never fall back to the old selected tab in that gap: doing so
    // consumes the scroll request and leaves the new tab off-screen forever.
    if (!tab && hasExplicitSceneId) return false;
    if (!tab && typeof root.querySelector === "function") {
      const selected = root.querySelector(
        "[aria-selected='true'], .tab--selected, .dash-tab--selected, .rc-tabs-tab-active, .scene-tab-chip--selected .tab-select"
      );
      tab = selected && (sceneIdFromTabNode(selected)
        ? selected
        : (selected.closest ? selected.closest("[id^='scene-tab-']") : null));
    }
    if (!tab || typeof tab.scrollIntoView !== "function") return false;
    // ``nearest`` keeps the side panel stationary and only moves the tab
    // strip when the selected tab is outside its horizontal viewport.
    tab.scrollIntoView({block: "nearest", inline: "nearest"});
    const scrolledSceneId = sceneIdFromTabNode(tab);
    if (scrolledSceneId) {
      lastScrolledSceneId = String(scrolledSceneId);
      if (String(pendingSceneTabScrollId) === lastScrolledSceneId) {
        pendingSceneTabScrollId = null;
      }
    }
    return true;
  }
  function scheduleSceneTabScroll(sceneId) {
    const run = function () {
      if (sceneId !== null && sceneId !== undefined && sceneId !== "" &&
          String(sceneId) === lastScrolledSceneId) return;
      scrollSceneTabIntoView(sceneId);
    };
    if (typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(run);
    } else {
      setTimeout(run, 0);
    }
  }
  function selectedSceneId() {
    const root = document.getElementById("scene-tabs");
    const intentAge = sceneTabIntentId ? Date.now() - sceneTabIntentAt : Infinity;
    const intentLive = sceneTabIntentId && intentAge < 10000;
    // Prefer the visible chip over stale hidden tab classes during a Dash
    // handoff; otherwise a frame for the newly clicked scene is fenced
    // against the previous tab until the next unrelated click.
    const selected = root && (root.querySelector(".scene-tab-chip--selected .tab-select") ||
      root.querySelector("[aria-selected='true'], .tab--selected, .dash-tab--selected, .rc-tabs-tab-active"));
    const node = selected
      ? (sceneIdFromTabNode(selected)
        ? selected
        : (selected.closest ? selected.closest("[id^='scene-tab-']") : null))
      : null;
    const domSceneId = sceneIdFromTabNode(node);
    // A pointer click is an optimistic intent until Dash paints the selected
    // class. Once the DOM reports a different selection (for example after an
    // upload calls set_props), the old intent must be discarded immediately;
    // keeping it for ten seconds routes the new figure to the old tab.
    if (domSceneId) {
      if (sceneTabIntentSource === "programmatic" &&
          String(domSceneId) !== String(sceneTabIntentId)) {
        // Upload completion is an authoritative server selection.  Keep it
        // ahead of the old DOM selection until Dash paints the new tab;
        // otherwise a frame arriving during that gap is routed to the old
        // scene and the queued frame is never flushed.
        return sceneTabIntentId;
      }
      if (intentLive && String(domSceneId) === String(sceneTabIntentId)) {
        sceneTabIntentSource = null;
        return sceneTabIntentId;
      }
      // Preserve a pointer-selected tab's optimistic intent for the full
      // handoff window. Rapid scene switches can leave Dash's selected class
      // on the previous tab while the complete frame is already available;
      // expiring this intent after 750 ms strands that frame on the old
      // canvas. A newer pointer click replaces the intent immediately.
      if (intentLive && sceneTabIntentSource === "pointer") return sceneTabIntentId;
      // Preserve a just-clicked tab's optimistic intent for the short window
      // before Dash applies its selected class. Older intents are stale when
      // a programmatic upload selection changes the value.
      if (intentLive && intentAge < 750) return sceneTabIntentId;
      if (sceneTabIntentId && String(domSceneId) !== String(sceneTabIntentId)) {
        sceneTabIntentId = null;
        sceneTabIntentAt = 0;
        sceneTabIntentSource = null;
      }
      return domSceneId;
    }
    return intentLive || sceneTabIntentSource === "programmatic" ? sceneTabIntentId : null;
  }
  window.MatterVisSelectScene = function (sceneId) {
    if (sceneId === null || sceneId === undefined || sceneId === "") return;
    sceneTabIntentId = String(sceneId);
    sceneTabIntentAt = Date.now();
    sceneTabIntentSource = "programmatic";
    // Record the selected scene for the poll fence without opening a new
    // epoch. An in-flight poll for the previous tab is then stale, while
    // the scene-tab sync that follows this call still applies.
    window.__mvSelectedSceneId = String(sceneId);
    resyncScene(sceneTabIntentId);
  };
  function fastViewMetadata() {
    const node = document.getElementById("fast-view-metadata");
    const text = node ? (node.textContent||"").trim() : "";
    if (!text) return null;
    try {
      const value=JSON.parse(text);
      if (value&&typeof value==="object") rememberExpectedRender(value, false);
      return value&&typeof value==="object"?value:null;
    }
    catch(_) { return null; }
  }
  function rememberExpectedRender(value, allowEpochChange) {
    if (!value||typeof value!=="object") return;
    const epoch=value.server_started_at?String(value.server_started_at):null;
    if (epoch&&renderServerEpoch&&epoch!==renderServerEpoch) {
      if (!allowEpochChange) return;
      Object.keys(expectedRenderRevisionByScene).forEach(function(key){delete expectedRenderRevisionByScene[key];});
      Object.keys(expectedCameraRevisionByScene).forEach(function(key){delete expectedCameraRevisionByScene[key];});
      Object.keys(expectedSceneGenerationByScene).forEach(function(key){delete expectedSceneGenerationByScene[key];});
    }
    if (epoch) renderServerEpoch=epoch;
    if (!value.scene_id) return;
    const revision=Number(value.render_revision);
    if (!Number.isFinite(revision)) return;
    const key=String(value.scene_id);
    let previous=expectedRenderRevisionByScene[key];
    const cameraRevision=Number(value.camera_revision||0);
    const generation=String(value.scene_generation||"");
    const priorGeneration=expectedSceneGenerationByScene[key];
    if (priorGeneration!==undefined && priorGeneration!==generation) {
      const priorNumber=Number(priorGeneration), nextNumber=Number(generation);
      /* Scene generations are monotonic within one server epoch. An older
       * payload must never replace the expectation established by fast
       * metadata for the same scene. */
      if (!allowEpochChange || (Number.isFinite(priorNumber)&&Number.isFinite(nextNumber)&&nextNumber<priorNumber)) return;
      delete expectedRenderRevisionByScene[key];
      delete expectedCameraRevisionByScene[key];
      previous=null;
    }
    expectedSceneGenerationByScene[key]=generation;
    const priorCamera=expectedCameraRevisionByScene[key];
    if (priorCamera===undefined || cameraRevision>priorCamera) expectedCameraRevisionByScene[key]=cameraRevision;
    if (!previous||revision>previous.revision||(revision===previous.revision&&cameraRevision>previous.cameraRevision)) {
      expectedRenderRevisionByScene[key]={revision:revision,cameraRevision:cameraRevision};
    }
    // A frame may already be parked because this revision had not arrived.
    // Wake its handoff immediately instead of waiting out the backoff.
    // isCurrent reads this same metadata, and a flush already on the stack
    // is the apply for that frame. Doing either again from here recurses
    // or drops the settle guard the stale-repaint replay depends on.
    if (rememberExpectedRender._flushing || flushQueuedSceneFigure._active) return;
    const parked = pendingFigureByScene[key];
    if (!parked || parked._delivering || typeof parked.isCurrent !== "function") return;
    if (typeof flushQueuedSceneFigure !== "function") return;
    rememberExpectedRender._flushing = true;
    let ready = false;
    try { ready = !!parked.isCurrent(); }
    finally { rememberExpectedRender._flushing = false; }
    if (!ready) return;
    const attempt = Number(parked.handoffAttempts || 0);
    if (pendingFigureRetryTimers[key]) {
      clearTimeout(pendingFigureRetryTimers[key]);
      delete pendingFigureRetryTimers[key];
    }
    pendingFigureRetryTimers[key] = setTimeout(function () {
      delete pendingFigureRetryTimers[key];
      flushQueuedSceneFigure(key, attempt);
    }, 0);
  }
  function currentSceneId() {
    const tabScene = selectedSceneId();
    if (tabScene) return tabScene;
    const metadata = fastViewMetadata();
    return metadata&&metadata.scene_id ? String(metadata.scene_id) : null;
  }
  function sceneFrameNeedsReplay(sceneId) {
    const wanted = sceneId ? String(sceneId) : "";
    if (!wanted) return false;
    const selected = currentSceneId();
    const shown = canvasSceneId();
    return !!(selected && String(selected) === wanted && shown && String(shown) !== wanted);
  }
  window.MatterVisExpectedRender = function (sceneId) {
    const key = sceneId === null || sceneId === undefined ? "" : String(sceneId);
    if (!key) return null;
    const generation = expectedSceneGenerationByScene[key];
    const revision = expectedRenderRevisionByScene[key];
    const camera = expectedCameraRevisionByScene[key];
    if (generation === undefined && !revision && camera === undefined) return null;
    return {
      scene_generation: generation,
      render_revision: revision ? revision.revision : null,
      camera_revision: camera === undefined ? (revision ? revision.cameraRevision : null) : camera,
    };
  };
  // The shared view submitter runs in a separate asset and needs the same
  // optimistic tab intent while Plotly is still displaying the previous
  // scene.  Upload completion uses this hook before Dash paints the new tab.
  window.MatterVisCurrentScene = function () { return currentSceneId(); };
  window.__mattervisFigureDiagnostics = function () {
    const gd = graphDiv();
    const render = renderMetadataFromLayout(gd && gd.layout);
    return {
      currentSceneId: currentSceneId(),
      pendingFigureByScene: Object.keys(pendingFigureByScene),
      pendingFigureRetryTimers: Object.keys(pendingFigureRetryTimers),
      render: render ? {
        scene_id: render.scene_id || null,
        render_revision: Number(render.render_revision || 0),
        display_version: Number(render.display_version || 0),
      } : null,
    };
  };
  function currentRenderRevision() {
    const m = fastViewMetadata();
    const sceneId = currentSceneId();
    if (sceneId&&expectedRenderRevisionByScene[sceneId]) return expectedRenderRevisionByScene[sceneId].revision;
    if (!m || !m.scene_id || (sceneId && String(m.scene_id)!==sceneId)) return null;
    const revision=Number(m.render_revision);
    return Number.isFinite(revision)?revision:null;
  }
  function renderMetadataFromLayout(layout) {
    if (!layout || typeof layout!=="object") return null;
    let meta=layout.meta;
    if (typeof meta==="string") { try { meta=JSON.parse(meta); } catch(_) { return null; } }
    const render=meta&&typeof meta==="object"?meta.mattervis_render:null;
    return render&&typeof render==="object"?render:null;
  }
  function canvasSceneId() {
    const gd = graphDiv();
    const render = renderMetadataFromLayout(gd && gd.layout);
    return render && render.scene_id ? String(render.scene_id) : "";
  }
  function frameCameraIsStale(render, gd) {
    if (!render || !gd) return false;
    const shown = renderMetadataFromLayout(gd.layout);
    const shownScene = shown && shown.scene_id ? String(shown.scene_id) : "";
    const incomingScene = render.scene_id ? String(render.scene_id) : "";
    /* The graph clock is the pose from the last visit to this scene. A
     * complete frame that replaces another scene is the geometry for that
     * pose. Rejecting it because the baked camera revision is older leaves
     * the previous structure on the canvas. The acknowledged camera is
     * applied after these traces. The same comparison still drops an older
     * camera over a fit that is already painted for this scene. */
    if (incomingScene && shownScene && incomingScene !== shownScene) return false;
    const epoch = gd && gd.__mvCameraRevisionEpoch;
    const sameEpoch = !epoch || !render.server_started_at || String(epoch) === String(render.server_started_at);
    const scope = String(render.scene_id || "") + ":" +
      String(render.scene_generation === undefined ? "" : render.scene_generation);
    return !!(sameEpoch && gd && gd.__mvCameraRevisionScope === scope &&
      Number(render.camera_revision || 0) < Number(gd.__mvCameraRevision));
  }
  function figureMetadataIsCurrent(render, gd) {
    if (!render) return true;
    const sceneId=currentSceneId();
    if (sceneId&&render.scene_id&&String(render.scene_id)!==sceneId) return false;
    /* A background build for a scene the user did not select must not
     * replace the structure already on the canvas. */
    if (!sceneId && render.scene_id && canvasSceneId() && String(render.scene_id)!==canvasSceneId()) return false;
    const replacingScene = !!(render.scene_id && canvasSceneId() && String(render.scene_id) !== canvasSceneId());
    const targetScene = render.scene_id ? String(render.scene_id) : sceneId;
    const targetExpected = targetScene && window.MatterVisExpectedRender
      ? window.MatterVisExpectedRender(targetScene) : null;
    const expected=currentRenderRevision();
    const revision=Number(render.render_revision);
    if (expected!==null && !replacingScene && (!Number.isFinite(revision)||revision<expected)) return false;
    if (targetExpected) {
      if (targetExpected.scene_generation !== undefined && targetExpected.scene_generation !== null &&
          String(render.scene_generation||"") !== String(targetExpected.scene_generation)) return false;
      const hasGeneration = render.scene_generation !== undefined && render.scene_generation !== null && render.scene_generation !== "";
      if (targetExpected.render_revision !== null && targetExpected.render_revision !== undefined &&
          (!replacingScene || hasGeneration) &&
          (!Number.isFinite(revision) || revision < Number(targetExpected.render_revision))) return false;
      /* Replacing the canvas may reuse a geometry body whose baked camera
       * revision is behind the confirmed pose. The camera envelope that
       * follows paints that pose. Rejecting the body here leaves the
       * previous molecule on screen. */
      if (!replacingScene &&
          targetExpected.camera_revision !== null && targetExpected.camera_revision !== undefined &&
          Number(render.camera_revision||0) < Number(targetExpected.camera_revision)) return false;
    }
    if (!replacingScene) {
      const expectedState=sceneId&&expectedRenderRevisionByScene[sceneId];
      if (expectedState&&Number(render.camera_revision||0)<expectedState.cameraRevision) return false;
      if (sceneId&&expectedCameraRevisionByScene[sceneId]!==undefined && Number(render.camera_revision||0)<expectedCameraRevisionByScene[sceneId]) return false;
      if (sceneId&&expectedSceneGenerationByScene[sceneId]!==undefined && String(render.scene_generation||"")!==expectedSceneGenerationByScene[sceneId]) return false;
    }
    if (renderServerEpoch&&render.server_started_at&&renderServerEpoch!==String(render.server_started_at)) return false;
    /* Camera-only delivery can precede the next Dash metadata paint. Check
     * its scoped clock again when a queued full frame actually executes. */
    if (frameCameraIsStale(render, gd)) return false;
    return true;
  }
  function finiteCameraVector(value) {
    if (!value || typeof value !== "object") return null;
    function num(index, name) {
      if (value[name] !== undefined && value[name] !== null) return Number(value[name]);
      return Number(value[index]);
    }
    const point = {x: num(0, "x"), y: num(1, "y"), z: num(2, "z")};
    return [point.x, point.y, point.z].every(Number.isFinite) ? point : null;
  }
  /* Expand only the camera fields that were actually supplied. A partial
   * pose must not be dropped, and an omitted projection must not replace
   * the live one. A payload with no usable field is left unchanged. */
  function partialCameraPatch(camera) {
    if (!camera || typeof camera !== "object" || Array.isArray(camera)) return null;
    const patch = {};
    ["eye", "center", "up"].forEach(function (part) {
      if (!Object.prototype.hasOwnProperty.call(camera, part)) return;
      const point = finiteCameraVector(camera[part]);
      if (point) patch["scene.camera." + part] = point;
    });
    if (Object.prototype.hasOwnProperty.call(camera, "projection") && camera.projection != null && camera.projection !== "") {
      const projection = camera.projection.type || camera.projection;
      if (projection) patch["scene.camera.projection.type"] = String(projection);
    }
    return Object.keys(patch).length ? patch : null;
  }
  function dottedCameraUpdate(camera) {
    const patch = partialCameraPatch(camera);
    if (!patch || !patch["scene.camera.eye"] || !patch["scene.camera.center"] || !patch["scene.camera.up"]) return null;
    return patch;
  }
  /* A whole scene.camera value is an editType "camera" relayout: Plotly calls
   * setViewport and does not run Scene.plot. Dotted keys, including
   * projection.type, are calc updates and redraw the meshes. Explicit dotted
   * keys already on the update win over the expanded whole-camera fields. */
  function expandWholeCameraRelayout(update) {
    if (!update || typeof update !== "object" || Array.isArray(update)) return update;
    const hasTop = update["scene.camera"] && typeof update["scene.camera"] === "object" && !Array.isArray(update["scene.camera"]);
    const hasNested = update.scene && update.scene.camera && typeof update.scene.camera === "object" && !Array.isArray(update.scene.camera);
    if (!hasTop && !hasNested) return update;
    const dotted = {};
    let expandedAny = false;
    function absorb(camera) {
      const part = partialCameraPatch(camera);
      if (!part) return;
      expandedAny = true;
      Object.keys(part).forEach(function (key) { dotted[key] = part[key]; });
    }
    if (hasNested) absorb(update.scene.camera);
    if (hasTop) absorb(update["scene.camera"]);
    if (!expandedAny) return update;
    const expanded = Object.assign({}, update);
    if (hasTop) delete expanded["scene.camera"];
    if (hasNested) {
      expanded.scene = Object.assign({}, expanded.scene);
      delete expanded.scene.camera;
      if (!Object.keys(expanded.scene).length) delete expanded.scene;
    }
    Object.keys(dotted).forEach(function (key) {
      if (!Object.prototype.hasOwnProperty.call(update, key)) expanded[key] = dotted[key];
    });
    return expanded;
  }
  function rendererDiag(kind, detail) {
    const ring = window.__mvRendererDiag || (window.__mvRendererDiag = []);
    ring.push({at: Date.now(), kind: kind, detail: detail || null});
    if (ring.length > 20) ring.splice(0, ring.length - 20);
  }
  function coordinateValues(value) {
    if (!value) return false;
    if (Array.isArray(value) || (typeof ArrayBuffer !== "undefined" && ArrayBuffer.isView && ArrayBuffer.isView(value))) return value.length > 0;
    return typeof value === "object" && typeof value.bdata === "string" && value.bdata.length > 0 && !!value.dtype;
  }
  function visible3dData(gd) {
    const data = gd && Array.isArray(gd.data) ? gd.data : [];
    return data.some(function (trace) {
      if (!trace || trace.visible === false || trace.visible === "legendonly") return false;
      const type = String(trace.type || "").toLowerCase();
      if (type === "mesh3d") return coordinateValues(trace.x) && coordinateValues(trace.i);
      if (type === "scatter3d" || type === "cone" || type === "streamtube" || type === "surface" || type === "volume" || type === "isosurface") {
        return coordinateValues(trace.x) || coordinateValues(trace.y) || coordinateValues(trace.z);
      }
      return false;
    });
  }
  /* Plotly.js 4.1.1 private gl3d fields. A different published version must
   * not choose the projection split or the empty-renderer path from them.
   * Hosts that omit Plotly.version, including the node doubles, still read
   * the fields those doubles installed. */
  var PLOTLY_GL3D_PRIVATE_VERSION = "4.1.1";
  function plotlyPrivateStateAllowed() {
    const version = window.Plotly && window.Plotly.version;
    if (version == null || version === "") return true;
    if (String(version) === PLOTLY_GL3D_PRIVATE_VERSION) return true;
    rendererDiag("plotly-private-skipped", {version: String(version)});
    return false;
  }
  /* Explicitly empty gl3d state while input traces still exist. Hosts that
   * do not expose scene.traces and glplot.objects are left to the data check. */
  function liveRendererEmpty(gd) {
    if (!plotlyPrivateStateAllowed()) return false;
    const scene = gd && gd._fullLayout && gd._fullLayout.scene && gd._fullLayout.scene._scene;
    const plot = scene && scene.glplot;
    if (!plot || !scene.traces || typeof scene.traces !== "object" || Array.isArray(scene.traces) || !Array.isArray(plot.objects)) return false;
    const canvas = plot.canvas;
    const gl = canvas && canvas.__mvGL;
    if (plot.contextLost) return true;
    if (gl && typeof gl.isContextLost === "function" && gl.isContextLost()) return true;
    return Object.keys(scene.traces).length === 0 || plot.objects.length === 0;
  }
  /* gl3d keeps the previous scene's axis box until a later relayout rebuilds
   * it. The follow-up is part of the frame task. A rejected relayout is a
   * failed delivery, not a frame that was adopted. */
  function sceneBoxRelayout(sceneLayout) {
    if (!sceneLayout || typeof sceneLayout !== "object") return null;
    const patch = {};
    if (sceneLayout.camera) {
      try { patch["scene.camera"] = JSON.parse(JSON.stringify(sceneLayout.camera)); }
      catch (_) { return null; }
    }
    ["xaxis", "yaxis", "zaxis"].forEach(function (axis) {
      const range = sceneLayout[axis] && sceneLayout[axis].range;
      if (Array.isArray(range) && range.length >= 2) {
        patch["scene." + axis + ".range"] = [range[0], range[1]];
      }
    });
    if (sceneLayout.aspectmode) patch["scene.aspectmode"] = sceneLayout.aspectmode;
    if (sceneLayout.aspectratio) {
      try { patch["scene.aspectratio"] = JSON.parse(JSON.stringify(sceneLayout.aspectratio)); }
      catch (_) {}
    }
    if (sceneLayout.uirevision !== undefined) patch["scene.uirevision"] = sceneLayout.uirevision;
    return Object.keys(patch).length ? patch : null;
  }
  function adoptMountedSceneBox(gd, sceneLayout) {
    const patch = sceneBoxRelayout(sceneLayout);
    if (!gd || !patch || !window.Plotly || typeof window.Plotly.relayout !== "function") {
      return Promise.reject(new Error("scene box was not adopted"));
    }
    const emit = gd.emit;
    if (typeof emit === "function") {
      gd.emit = function (eventName) {
        if (eventName === "plotly_relayout") return gd;
        return emit.apply(this, arguments);
      };
    }
    gd.__mvAdoptingSceneBox = true;
    const clear = function () {
      gd.__mvAdoptingSceneBox = false;
      if (typeof emit === "function") gd.emit = emit;
    };
    let pending;
    try { pending = runAsQueueOwner(gd, function () { return window.Plotly.relayout(gd, patch); }); }
    catch (err) {
      clear();
      return Promise.reject(err instanceof Error ? err : new Error("scene box was not adopted"));
    }
    return Promise.resolve(pending).then(function (value) {
      clear();
      return value;
    }, function (err) {
      clear();
      return Promise.reject(err instanceof Error ? err : new Error("scene box was not adopted"));
    });
  }
  window.MatterVisSceneBox = {patch: sceneBoxRelayout, adopt: adoptMountedSceneBox};
  function installPlotlyRenderGate() {
    if (!window.Plotly) { setTimeout(installPlotlyRenderGate,25); return; }
    function relayoutTouchesCamera(update) {
      if (!update || typeof update !== "object") return false;
      if (update["scene.camera"] || (update.scene && update.scene.camera)) return true;
      return Object.keys(update).some(function (key) { return key.indexOf("scene.camera.") === 0; });
    }
    function isSizeOnlyRelayout(update) {
      if (!update || typeof update !== "object" || Array.isArray(update)) return false;
      const keys = Object.keys(update);
      if (!keys.length) return false;
      return keys.every(function (key) {
        return key === "width" || key === "height" || key === "autosize";
      });
    }
    function axisClose(left, right) {
      function num(value, index, name) {
        if (!value) return NaN;
        if (value[name] !== undefined && value[name] !== null) return Number(value[name]);
        return Number(value[index]);
      }
      return ["x", "y", "z"].every(function (name, index) {
        const a = num(left, index, name);
        const b = num(right, index, name);
        return Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) <= 0.05;
      });
    }
    function camerasClose(left, right) {
      if (!left || !right) return false;
      if (!axisClose(left.eye, right.eye) || !axisClose(left.center, right.center) || !axisClose(left.up, right.up)) return false;
      const leftProjection = left.projection && (left.projection.type || left.projection);
      const rightProjection = right.projection && (right.projection.type || right.projection);
      return !leftProjection || !rightProjection || String(leftProjection) === String(rightProjection);
    }
    function posePartDiffers(left, right) {
      function num(value, index, name) {
        if (!value) return NaN;
        if (Array.isArray(value)) return Number(value[index]);
        if (value[name] !== undefined && value[name] !== null) return Number(value[name]);
        return Number(value[index]);
      }
      const axes = ["x", "y", "z"];
      return axes.some(function (name, index) {
        const a = num(left, index, name);
        const b = num(right, index, name);
        return Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) > 1e-6;
      });
    }
    function rememberedPoseOwnsClock(render, gd, snapshot) {
      const book = window.__mvServerCameraByScene;
      const sceneId = render && render.scene_id ? String(render.scene_id) : "";
      const saved = book && sceneId ? book[sceneId] : null;
      if (!saved || !saved.camera || !snapshot) return false;
      const revision = Number(gd && gd.__mvCameraRevision);
      if (!Number.isFinite(revision) || Number(saved.camera_revision) !== revision) return false;
      if (saved.scene_generation !== undefined && saved.scene_generation !== null &&
          render && render.scene_generation !== undefined && render.scene_generation !== null &&
          String(saved.scene_generation) !== String(render.scene_generation)) return false;
      const clockEpoch = gd && gd.__mvCameraRevisionEpoch != null && gd.__mvCameraRevisionEpoch !== ""
        ? String(gd.__mvCameraRevisionEpoch) : "";
      const savedEpoch = saved.server_started_at != null && saved.server_started_at !== ""
        ? String(saved.server_started_at) : "";
      if (clockEpoch && savedEpoch && clockEpoch !== savedEpoch) return false;
      if (clockEpoch && !savedEpoch) return false;
      return posePartDiffers(saved.camera.eye, snapshot.eye) ||
        posePartDiffers(saved.camera.center, snapshot.center) ||
        posePartDiffers(saved.camera.up, snapshot.up);
    }
    /* A wheel can leave the orbit radius at the previous distance after
     * the server has the new eye. A same-revision frame would otherwise
     * copy that stale gl eye over the layout and paint it again. */
    function layoutOwnsUnadoptedWheel(gd, layoutCamera, liveCamera) {
      const pending = window.__mvUnadoptedWheel;
      if (!pending || !pending.camera || !layoutCamera || !liveCamera) return false;
      if (sameSceneDragInProgress(gd)) return false;
      const render = renderMetadataFromLayout(gd && gd.layout);
      const sceneId = render && render.scene_id ? String(render.scene_id) : "";
      if (!sceneId || String(pending.sceneId || "") !== sceneId ||
          !acceptedCameraFitsMount(pending, render, sceneId)) return false;
      if (camerasClose(liveCamera, pending.camera)) {
        window.__mvUnadoptedWheel = null;
        return false;
      }
      return camerasClose(layoutCamera, pending.camera);
    }
    /* A boolean would drop to false when the first of two overlapping
     * camera relayouts settles, and the foreign-scene restore would run
     * against the one that is still in flight. */
    function holdCameraRelayout() {
      window.__mvAllowCameraRelayout = Number(window.__mvAllowCameraRelayout || 0) + 1;
    }
    function releaseCameraRelayout() {
      window.__mvAllowCameraRelayout = Math.max(0, Number(window.__mvAllowCameraRelayout || 0) - 1);
    }
    function cameraOnlyPatch(camera) {
      return dottedCameraUpdate(camera);
    }
    function projectionName(camera) {
      if (!camera || camera.projection == null || camera.projection === "") return "";
      const value = camera.projection.type || camera.projection;
      return value ? String(value) : "";
    }
    function finiteAxisRanges(scene) {
      if (!scene) return null;
      const names = ["xaxis", "yaxis", "zaxis"];
      const ranges = [];
      for (let i = 0; i < names.length; i += 1) {
        const axis = scene[names[i]];
        const range = axis && axis.range;
        if (!Array.isArray(range) || range.length < 2) return null;
        const lo = Number(range[0]);
        const hi = Number(range[1]);
        if (!Number.isFinite(lo) || !Number.isFinite(hi)) return null;
        ranges.push([lo, hi]);
      }
      return ranges;
    }
    function axisRangesDiffer(left, right) {
      if (!left || !right) return false;
      for (let i = 0; i < 3; i += 1) {
        if (Math.abs(left[i][0] - right[i][0]) > 1e-6) return true;
        if (Math.abs(left[i][1] - right[i][1]) > 1e-6) return true;
      }
      return false;
    }
    /* Plotly gl3d 4.1.1 Scene.plot installs the incoming fullSceneLayout and
     * calls setViewport before it updates dataScale. A projection change
     * redraws the previous glplot there, and that redraw's computeTickMarks
     * writes the previous glRange/dataScale back into the new axis ranges.
     * The clip box is then those stale ranges times the new scale, which
     * can sit entirely outside the new meshes. Split only the reused-scene
     * case where the projection and the axis ranges both change: draw the
     * new geometry while the projection is still the live one, then apply
     * the requested projection after dataScale and the clip box agree. */
    /* Plotly's setViewport compares camera.projection.type === "orthographic"
     * with the live controller's _ortho flag. The flag is the projection
     * that redraw will see. A layout camera or getCamera() reading can still
     * name the other projection after an abandoned geometry draw. */
    function liveProjectionType(gd) {
      const liveNamed = function () {
        const live = window.mattervisCurrentCamera && window.mattervisCurrentCamera(gd);
        const named = projectionName(live);
        if (named === "orthographic" || named === "perspective") return named;
        return "";
      };
      if (!plotlyPrivateStateAllowed()) return liveNamed();
      const scene = gd && gd._fullLayout && gd._fullLayout.scene && gd._fullLayout.scene._scene;
      const controllers = scene ? [scene.camera, scene.glplot && scene.glplot.camera] : [];
      for (let i = 0; i < controllers.length; i += 1) {
        const controller = controllers[i];
        if (controller && typeof controller._ortho === "boolean") {
          return controller._ortho ? "orthographic" : "perspective";
        }
      }
      const live = window.mattervisCurrentCamera && window.mattervisCurrentCamera(gd);
      const named = projectionName(live);
      if (named === "orthographic" || named === "perspective") return named;
      return "";
    }
    /* An omitted projection is perspective: setViewport sets newOrtho from
     * cameraData.projection.type === "orthographic", which is false when the
     * camera or its projection was left out. */
    function incomingProjectionType(layout) {
      if (!layout || !layout.scene) return "";
      const named = projectionName(layout.scene.camera);
      if (named === "orthographic" || named === "perspective") return named;
      const camera = layout.scene.camera;
      const omitted = !camera || camera.projection == null || camera.projection === "" || named === "";
      return omitted ? "perspective" : "";
    }
    function projectionRangeSplit(gd, layout) {
      if (!plotlyPrivateStateAllowed()) return null;
      const scene = gd && gd._fullLayout && gd._fullLayout.scene && gd._fullLayout.scene._scene;
      if (!scene || !scene.glplot || !layout || !layout.scene) return null;
      const incomingType = incomingProjectionType(layout);
      const liveType = liveProjectionType(gd);
      if ((incomingType !== "orthographic" && incomingType !== "perspective") ||
          (liveType !== "orthographic" && liveType !== "perspective") ||
          incomingType === liveType) return null;
      const currentScene = (gd._fullLayout && gd._fullLayout.scene) || (gd.layout && gd.layout.scene);
      if (!axisRangesDiffer(finiteAxisRanges(currentScene), finiteAxisRanges(layout.scene))) return null;
      return {liveType: liveType, incomingType: incomingType};
    }
    /* The projection follow-up's setViewport redraws the previous glplot
     * before dataScale changes and can write that clip back into the
     * axis ranges. Putting the intended ranges back, without the
     * projection, runs Scene.plot while the projection stays put so
     * the clip box is rebuilt from those ranges. */
    function axisRangeRepairPatch(sceneLayout) {
      if (!sceneLayout) return null;
      const patch = {};
      ["x", "y", "z"].forEach(function (axis) {
        const pair = sceneLayout[axis + "axis"] && sceneLayout[axis + "axis"].range;
        if (!Array.isArray(pair) || pair.length < 2) return;
        const lo = Number(pair[0]);
        const hi = Number(pair[1]);
        if (!Number.isFinite(lo) || !Number.isFinite(hi)) return;
        patch["scene." + axis + "axis.range"] = [lo, hi];
      });
      return Object.keys(patch).length === 3 ? patch : null;
    }
    function layoutWithProjection(layout, projectionType) {
      const scene = Object.assign({}, layout.scene);
      ["xaxis", "yaxis", "zaxis"].forEach(function (name) {
        const axis = scene[name];
        if (!axis || typeof axis !== "object") return;
        const copy = Object.assign({}, axis);
        if (Array.isArray(axis.range)) copy.range = axis.range.slice();
        scene[name] = copy;
      });
      const camera = Object.assign({}, scene.camera || {});
      camera.projection = {type: projectionType};
      scene.camera = camera;
      return Object.assign({}, layout, {scene: scene});
    }
    function suppressCameraCapture(gd) {
      if (!gd || typeof gd.emit !== "function") return function () {};
      const emit = gd.emit;
      gd.emit = function (eventName, data) {
        if (eventName === "plotly_relayout" && relayoutTouchesCamera(data)) return gd;
        return emit.apply(this, arguments);
      };
      return function () {
        if (gd.emit !== emit) gd.emit = emit;
      };
    }
    /* The geometry react and the projection relayout are one FIFO task.
     * A tab or epoch change that lands while the geometry call is in
     * flight must not receive the trailing projection. A newer camera
     * revision is not this fence: that command is replayed after the
     * frame releases the queue. */
    function projectionFollowStillCurrent(render) {
      if (!render) return false;
      const selected = typeof currentSceneId === "function" ? currentSceneId() : null;
      if (selected && render.scene_id && String(selected) !== String(render.scene_id)) return false;
      if (renderServerEpoch && render.server_started_at &&
          String(renderServerEpoch) !== String(render.server_started_at)) return false;
      const key = render.scene_id ? String(render.scene_id) : "";
      if (key && expectedSceneGenerationByScene[key] !== undefined &&
          String(render.scene_generation || "") !== String(expectedSceneGenerationByScene[key])) return false;
      return true;
    }
    function gestureMatchesMountedScene(gd) {
      const render = renderMetadataFromLayout(gd && gd.layout);
      const canvasId = render && render.scene_id ? String(render.scene_id) : "";
      const gestureId = window.__mvGestureSceneId ? String(window.__mvGestureSceneId) : "";
      if (!gestureId || !canvasId || gestureId !== canvasId) return false;
      /* A remount can reuse the scene id with a new generation, and a
       * restarted server can reuse both. The drag eye belongs only to the
       * generation and session stamped at pointer-down. */
      if (canvasRevisionScope(gestureId, window.__mvGestureSceneGeneration) !==
          canvasRevisionScope(canvasId, render.scene_generation)) return false;
      const gestureEpoch = window.__mvGestureServerEpoch != null ? String(window.__mvGestureServerEpoch) : "";
      const canvasEpoch = render.server_started_at != null ? String(render.server_started_at) : "";
      if (gestureEpoch && canvasEpoch && gestureEpoch !== canvasEpoch) return false;
      return true;
    }
    function sameSceneDragInProgress(gd) {
      if (window.__mvGestureEndedAt) return false;
      return gestureMatchesMountedScene(gd);
    }
    // dcc.Graph mirrors a relayout's entire scene into figure, then calls
    // Plotly.react even when the server revisions did not change. Keep
    // intermediate poses on Plotly's live channel. Pointerup capture stamps
    // the end before Plotly emits the final relayout on mouseup.
    function bindLivePoseEvents(gd) {
      const emit = gd.emit;
      if (typeof emit !== "function" || emit === gd.__mvLivePoseEmit) return;
      gd.__mvLivePoseEmit = gd.emit = function (name, data) {
        if (name === "plotly_relayout" && data && window.__mvGestureKind === "pointer" &&
            sameSceneDragInProgress(gd) && !newerCameraCommand(gd) &&
            !window.__mvProgrammaticCameraDepth && !gd.__mvApplyingServerCamera &&
            !gd.__mvOwnedRelayoutDepth && !gd.__mvRestoringDrag) {
          const keys = Object.keys(data);
          const projection = data["scene.camera"]?.projection?.type;
          const live = gd._fullLayout?.scene?.camera?.projection?.type;
          if (keys.length && (!projection || projection === live) &&
              keys.every(key => /^scene[.]camera(?:[.](eye|center|up)(?:[.][xyz])?)?$/.test(key))) {
            return emit.call(this, "plotly_relayouting", data);
          }
        }
        return emit.apply(this, arguments);
      };
    }
    function newerCameraCommand(gd) {
      const render = renderMetadataFromLayout(gd && gd.layout);
      if (!render) return false;
      const live = scopedLiveRevision(gd, render.scene_id, render.scene_generation, render.server_started_at);
      const gestureRev = Number(window.__mvGestureCameraRevision);
      return Number.isFinite(live) && Number.isFinite(gestureRev) && live > gestureRev;
    }
    /* The sample belongs to one pointer gesture and one scene generation
     * and server session. A later press must not restore it before that
     * press has sampled its own eye. */
    function dragSampleKey() {
      return [
        String(window.__mvGestureSerial || 0),
        String(window.__mvGestureSceneId || ""),
        window.__mvGestureSceneGeneration == null ? "" : String(window.__mvGestureSceneGeneration),
        window.__mvGestureServerEpoch != null ? String(window.__mvGestureServerEpoch) : ""
      ].join("|");
    }
    function retireDragSample() {
      window.__mvGestureSerial = Number(window.__mvGestureSerial || 0) + 1;
      window.__mvInProgressDragCamera = null;
    }
    function dragSampleCamera() {
      const saved = window.__mvInProgressDragCamera;
      if (!saved || !saved.camera || saved.key !== dragSampleKey()) return null;
      return saved.camera;
    }
    function noteInProgressDrag(gd) {
      if (!sameSceneDragInProgress(gd) || !window.mattervisCurrentCamera) return;
      const camera = window.mattervisCurrentCamera(gd);
      if (!camera || !camera.eye || !camera.center || !camera.up) return;
      try {
        window.__mvInProgressDragCamera = {
          camera: JSON.parse(JSON.stringify(camera)),
          key: dragSampleKey()
        };
      } catch (_) {}
    }
    function restoreInProgressDrag(gd) {
      if (!gd || gd.__mvRestoringDrag || !window.Plotly || typeof window.Plotly.relayout !== "function") return Promise.resolve();
      const inProgress = sameSceneDragInProgress(gd);
      /* A figure react that started before pointer-up captured the pre-drag
       * camera and can finish after the button is up. That completion is
       * still this gesture: put the sampled eye back. A react that starts
       * after pointer-up copies the committed camera itself. A size replot
       * after pointer-up does not use this path. */
      const ended = Number(window.__mvGestureEndedAt || 0);
      const reactStarted = Number(gd.__mvFrameReactStartedAt || 0);
      /* Relayouts inside the overlapping figure are that figure. A
       * camera relayout after pointer-up, outside that figure, is a
       * newer pose (the offscreen repair, a refit) and keeps the eye. */
      const externalMatches = Number(gd.__mvExternalRelayouts || 0) === Number(gd.__mvGestureExternalRelayouts || 0);
      const frameOverlappedGesture = !!(
        ended && reactStarted && reactStarted < ended && externalMatches && gestureMatchesMountedScene(gd)
      );
      if ((!inProgress && !frameOverlappedGesture) || newerCameraCommand(gd)) return Promise.resolve();
      const saved = dragSampleCamera();
      if (!saved) return Promise.resolve();
      const now = window.mattervisCurrentCamera ? window.mattervisCurrentCamera(gd) : null;
      if (!now || camerasClose(now, saved)) return Promise.resolve();
      const patch = cameraOnlyPatch(saved);
      if (!patch) return Promise.resolve();
      /* Dash can deliver this relayout after the flag below has
       * cleared. The eye stays on the window so that late callback
       * still recognizes the sample and does not store it. The
       * pointer's own mouseup is the whole scene.camera and is kept. */
      if (saved.eye) window.__mvDragRestoreEye = saved.eye;
      gd.__mvRestoringDrag = true;
      let pending = null;
      try { pending = runAsQueueOwner(gd, function () { return window.Plotly.relayout(gd, patch); }); }
      catch (_) { gd.__mvRestoringDrag = false; return Promise.resolve(); }
      const clear = function () { gd.__mvRestoringDrag = false; };
      if (pending && typeof pending.then === "function") return pending.then(clear, clear);
      clear();
      return Promise.resolve();
    }
    window.__mvNoteInProgressDrag = noteInProgressDrag;
    window.__mvRestoreInProgressDrag = restoreInProgressDrag;
    window.__mvRetireDragSample = retireDragSample;
    function wheelPoseOverBook(sceneId, ack, mounted) {
      const pending = window.__mvUnadoptedWheel;
      if (!pending || !pending.camera || String(pending.sceneId || "") !== String(sceneId || "")) return ack;
      if (!acceptedCameraFitsMount(pending, mounted, sceneId)) return ack;
      const pendingRevision = Number(pending.camera_revision);
      const ackRevision = ack ? Number(ack.camera_revision) : NaN;
      if (Number.isFinite(pendingRevision) && Number.isFinite(ackRevision) && ackRevision > pendingRevision) {
        window.__mvUnadoptedWheel = null;
        return ack;
      }
      if (ack && ack.camera && camerasClose(ack.camera, pending.camera)) {
        window.__mvUnadoptedWheel = null;
        return ack;
      }
      return {
        camera: pending.camera,
        camera_revision: Number.isFinite(pendingRevision) ? pendingRevision : (ack ? ack.camera_revision : 0),
        scene_generation: pending.scene_generation,
        server_started_at: pending.server_started_at,
      };
    }
    /* A camera this figure can take: the same scene, generation and
     * server session, a revision not behind the one on screen, and a
     * full eye, center and up. */
    function acceptedCameraFitsMount(entry, mounted, sceneId) {
      if (!entry || !entry.camera || !cameraOnlyPatch(entry.camera)) return false;
      if (!mounted || String(mounted.scene_id || "") !== String(sceneId || "")) return false;
      if (entry.scene_id !== undefined && entry.scene_id !== null &&
          String(entry.scene_id) !== String(sceneId || "")) return false;
      if (entry.scene_generation !== undefined && entry.scene_generation !== null &&
          mounted.scene_generation !== undefined && mounted.scene_generation !== null &&
          String(entry.scene_generation) !== String(mounted.scene_generation)) return false;
      const revision = Number(entry.camera_revision);
      if (Number.isFinite(revision) && revision < Number(mounted.camera_revision || 0)) return false;
      if (mounted.server_started_at && entry.server_started_at &&
          String(mounted.server_started_at) !== String(entry.server_started_at)) return false;
      return true;
    }
    // Plotly reuses a graph div across mounts. Capture the clocks by value
    // before enqueuing a relayout or waiting for its controller to settle.
    function cameraOwnerCurrent(owner, gd) {
      const current = renderMetadataFromLayout(gd.layout);
      return !!(current && String(owner.scene_id) === String(current.scene_id) &&
        String(owner.scene_generation) === String(current.scene_generation) &&
        String(owner.server_started_at) === String(current.server_started_at) &&
        Number(owner.camera_revision || 0) >= Number(current.camera_revision || 0) &&
        !frameCameraIsStale(owner, gd));
    }
    function applyServerCamera(sceneId, fallback) {
      const book = window.__mvServerCameraByScene;
      const graph = graphDiv();
      if (!graph || !window.Plotly || graph.__mvApplyingServerCamera || sameSceneDragInProgress(graph)) return Promise.resolve();
      const mounted = renderMetadataFromLayout(graph.layout);
      let ack = wheelPoseOverBook(sceneId, book && book[String(sceneId || "")], mounted);
      /* A Fit or Reset may have painted without writing the book. A
       * release without a commit can still use its pointer-down pose. */
      if (!acceptedCameraFitsMount(ack, mounted, sceneId)) ack = fallback;
      if (!acceptedCameraFitsMount(ack, mounted, sceneId)) return Promise.resolve();
      const painted = window.mattervisCurrentCamera ? window.mattervisCurrentCamera(graph) : null;
      if (painted && camerasClose(painted, ack.camera)) return Promise.resolve();
      const patch = cameraOnlyPatch(ack.camera);
      if (!patch) return Promise.resolve();
      /* Plotly keeps the WebGL camera while scene.uirevision is unchanged.
       * A drag does not advance camera_revision, so the published token
       * still matches and a dotted eye/center write is ignored. Tie the
       * token to this pose. Replace only the ack suffix so the token
       * does not grow on every return. */
      const currentUi = graph.layout && graph.layout.scene && graph.layout.scene.uirevision;
      const uiBase = String(currentUi || "scene").split("#ack")[0];
      const eye = patch["scene.camera.eye"];
      const center = patch["scene.camera.center"];
      patch["scene.uirevision"] = uiBase + "#ack" + [eye.x, eye.y, eye.z, center.x, center.y, center.z].map(function (value) {
        return Number(value).toFixed(4);
      }).join(",");
      const owner = Object.assign({}, mounted, {camera_revision: ack.camera_revision});
      if (!cameraOwnerCurrent(owner, graph)) return Promise.resolve();
      graph.__mvApplyingServerCamera = true;
      graph.__mvOwnedRelayoutDepth = Number(graph.__mvOwnedRelayoutDepth || 0) + 1;
      window.__mvProgrammaticCameraDepth = Number(window.__mvProgrammaticCameraDepth || 0) + 1;
      if (eye) window.__mvProgrammaticCameraStamp = {eye: eye, at: Date.now()};
      const clear = function () {
        graph.__mvApplyingServerCamera = false;
        graph.__mvOwnedRelayoutDepth = Math.max(0, Number(graph.__mvOwnedRelayoutDepth || 1) - 1);
        window.__mvProgrammaticCameraDepth = Math.max(0, Number(window.__mvProgrammaticCameraDepth || 1) - 1);
      };
      let pending = null;
      try { pending = runAsQueueOwner(graph, function () { return window.Plotly.relayout(graph, patch); }); }
      catch (err) {
        clear();
        return Promise.reject(err);
      }
      return Promise.resolve(pending).then(function (value) {
        clear();
        /* A dotted eye relayout can leave the orbit radius at the
         * previous distance. The controller eye is what a later read
         * and the next tab return paint. */
        const cameraApi = window.MatterVisViewCamera;
        if (cameraApi && typeof cameraApi.commitControllerPose === "function") {
          const scene = graph._fullLayout && graph._fullLayout.scene && graph._fullLayout.scene._scene;
          const controller = scene && (scene.camera || (scene.glplot && scene.glplot.camera));
          /* The book may have been the previous distance when this
           * relayout started. A wheel that landed while it was in
           * flight is the pose to leave on the controller. */
          const current = renderMetadataFromLayout(graph.layout);
          if (graph !== graphDiv() || !cameraOwnerCurrent(owner, graph) || sameSceneDragInProgress(graph)) return value;
          const latest = wheelPoseOverBook(sceneId, (window.__mvServerCameraByScene || {})[String(sceneId || "")], current);
          const pose = acceptedCameraFitsMount(latest, current, sceneId) ? latest.camera : ack.camera;
          cameraApi.commitControllerPose(controller, pose);
        }
        return value;
      }, function (err) {
        clear();
        return Promise.reject(err);
      });
    }
    window.__mvApplyServerCamera = applyServerCamera;
    /* A width/height relayout is a full gl3d replot: it emits plotly_relayout
     * and calls setViewport. Dash keeps only the latest relayoutData, so that
     * size event can hide the offscreen camera payload and the replot can
     * paint the pre-refit camera again. Drop the size event, then put back a
     * camera command the replot moved. An in-progress drag has no command yet;
     * put its live camera back only when the mounted generation and, when
     * both sides have one, the server session still match the gesture.
     * A Reset that arrives during the replot still wins. */
    function restoreCommandedCamera(gd, before, commandAtStart) {
      if (!window.Plotly || typeof window.Plotly.relayout !== "function") return Promise.resolve();
      const latest = gd && gd.__mvLatestCamera;
      const commandArrived = !!(latest && latest !== commandAtStart);
      const after = window.mattervisCurrentCamera ? window.mattervisCurrentCamera(gd) : null;
      const commandWins = commandArrived || newerCameraCommand(gd);
      /* This relayout puts back a camera the size replot moved. Dash's
       * relayoutData callback must not treat it as a user camera edit. */
      function ownedRelayout(patch) {
        if (!patch) return Promise.resolve();
        const emit = gd && typeof gd.emit === "function" ? gd.emit : null;
        if (gd) gd.__mvRestoringDrag = true;
        if (emit) {
          gd.emit = function (eventName) {
            if (eventName === "plotly_relayout") return gd;
            return emit.apply(this, arguments);
          };
        }
        const restoreEmit = function () {
          if (emit && gd.emit !== emit) gd.emit = emit;
          if (gd) gd.__mvRestoringDrag = false;
        };
        let pending;
        try {
          pending = window.Plotly.relayout(gd, patch);
        } catch (err) {
          restoreEmit();
          return Promise.reject(err);
        }
        return Promise.resolve(pending).then(function (value) {
          restoreEmit();
          return value;
        }, function (err) {
          restoreEmit();
          return Promise.reject(err);
        });
      }
      if (!commandWins && sameSceneDragInProgress(gd)) {
        const sampled = dragSampleCamera();
        const dragPose = sampled && !camerasClose(after, sampled) ? sampled : before;
        if (dragPose && !camerasClose(after, dragPose)) {
          if (dragPose.eye) window.__mvDragRestoreEye = dragPose.eye;
          return ownedRelayout(cameraOnlyPatch(dragPose)).catch(function () {});
        }
      }
      if (!latest || !latest.snapshot) return Promise.resolve();
      if (camerasClose(after, latest.snapshot)) return Promise.resolve();
      const commandWasLive = camerasClose(before, latest.snapshot);
      /* A revision that is already ahead did not have to arrive inside this
       * size wrap. The captured pre-replot eye must not replace it. */
      if (!commandArrived && !commandWasLive && !newerCameraCommand(gd)) return Promise.resolve();
      return ownedRelayout(cameraOnlyPatch(latest.snapshot)).catch(function () {});
    }
    function wrap(name) {
      const original=window.Plotly[name];
      if (typeof original!=="function"||original.__mattervisRenderGate) return;
      const wrapped=function() {
        const args=Array.prototype.slice.call(arguments);
        if (name === "relayout") {
          const relayoutGraph = typeof args[0] === "string" ? document.getElementById(args[0]) : args[0];
          if (relayoutGraph && !relayoutGraph.__mvRestoringDrag && !relayoutGraph.__mvInsideFrameReact) {
            relayoutGraph.__mvExternalRelayouts = Number(relayoutGraph.__mvExternalRelayouts || 0) + 1;
          }
        }
        let layout=null;
        const fullFigure=name==="newPlot"||name==="react";
        const objectFigure=fullFigure&&args[1]&&!Array.isArray(args[1])&&typeof args[1]==="object";
        if (fullFigure) layout=objectFigure?args[1].layout:args[2];
        else if (name==="update") layout=args[2];
        else if (name==="relayout") {
          if (typeof args[1] === "string") {
            const keyed = {};
            keyed[args[1]] = args[2];
            args.splice(2, 1);
            args[1] = keyed;
          }
          layout = args[1];
        }
        const render=renderMetadataFromLayout(layout);
        const target=typeof args[0]==="string"?document.getElementById(args[0]):args[0];
        const incomingTraces = fullFigure
          ? (objectFigure
            ? (Array.isArray(args[1].data) ? args[1].data : [])
            : (Array.isArray(args[1]) ? args[1] : []))
          : [];
        // Dash can replay a figure prop without MatterVis render metadata.
        // Once a live canvas belongs to a scene, an untyped call must not
        // replace it when the selected scene has moved on, and an untyped
        // call with no traces must not clear it. A typed complete frame is
        // applied even when it has no atom coordinates.
        if (fullFigure && target && !render) {
          const shown = renderMetadataFromLayout(target.layout);
          const selected = typeof currentSceneId === "function" ? currentSceneId() : null;
          if (shown && shown.scene_id && selected && String(shown.scene_id) !== String(selected)) {
            noteFrameWitness(target, target.layout, incomingTracesForWitness(args, objectFigure), "untyped-other-scene");
            return Promise.resolve(target);
          }
          if (shown && shown.scene_id && !incomingTraces.length) return Promise.resolve(target);
        }
        if (fullFigure && render && loadingPlaceholder(layout) && target) {
          const shownNow = renderMetadataFromLayout(target.layout);
          const shownPending = !!(target.layout && target.layout.meta && target.layout.meta.mattervis_pending);
          const selectedNow = typeof currentSceneId === "function" ? currentSceneId() : null;
          if (shownNow && shownNow.scene_id && !shownPending && selectedNow &&
              String(shownNow.scene_id) === String(selectedNow) &&
              String(render.scene_id) === String(selectedNow)) {
            return Promise.resolve(target);
          }
        }
        if (name==="relayout" && layout) {
          const gd=typeof args[0]==="string"?document.getElementById(args[0]):args[0];
          if (gd && gd.__mvAdoptingSceneBox) return original.apply(this, args);
          if (typeof refreshSettledGestureStamp === "function") refreshSettledGestureStamp(gd, layout);
          const shown=renderMetadataFromLayout(gd && gd.layout);
          const canvasId=shown && shown.scene_id ? String(shown.scene_id) : "";
          let gestureId=window.__mvGestureSceneId ? String(window.__mvGestureSceneId) : "";
          const gestureKind=window.__mvGestureKind ? String(window.__mvGestureKind) : "";
          if (gestureKind === "wheel" && gestureId && canvasId && gestureId !== canvasId) {
            gestureId = "";
            window.__mvGestureSceneId = "";
            window.__mvLastGestureSceneId = "";
          }
          const touchesCamera=layout["scene.camera"] || (layout.scene && layout.scene.camera) ||
            Object.keys(layout).some(function(key){return key.indexOf("scene.camera.")===0;});
          if (!window.__mvRestoreOwnedCamera && gestureId && canvasId && gestureId!==canvasId && touchesCamera) {
            // The drag belongs to another scene. Restore this canvas only
            // when its saved camera is actually its own; otherwise drop the
            // relayout so scene A's gesture cannot reframe scene B.
            if (gd && gd.__mvSceneCamera && gd.__mvSceneCameraOwner===canvasId) {
              const patch = cameraOnlyPatch(JSON.parse(JSON.stringify(gd.__mvSceneCamera)));
              if (!patch) return Promise.resolve(gd);
              const invoke = function () {
                holdCameraRelayout();
                let restored;
                try { restored = original.call(window.Plotly, gd, patch); }
                catch (err) {
                  releaseCameraRelayout();
                  throw err;
                }
                const clearAllow = function () {
                  releaseCameraRelayout();
                  if (window.MatterVisViewCamera && typeof window.MatterVisViewCamera.installContextLoss === "function") {
                    window.MatterVisViewCamera.installContextLoss(gd);
                  }
                };
                if (restored && typeof restored.then === "function") {
                  return restored.then(function (value) { clearAllow(); return value; }, function (err) { clearAllow(); throw err; });
                }
                clearAllow();
                return restored;
              };
              /* Only a relayout issued by the running queue task may run
               * inline. Any other caller waits behind that task. */
              const state = gd.__mvRenderQueueState;
              if (state && state.running && state.reentrantToken) return Promise.resolve().then(invoke);
              return enqueueRender(gd, invoke);
            }
            return Promise.resolve(gd || args[0]);
          }
        }
        if (name === "relayout") {
          const expanded = expandWholeCameraRelayout(layout);
          if (expanded !== layout) {
            layout = expanded;
            args[1] = expanded;
          }
        }
        /* Dropping dcc.Graph's first figure leaves a node without Plotly's
         * emitter. dcc.Graph then fails binding its events ("c.on is not a
         * function"), its plot queue stays rejected, and no later figure
         * prop or journal frame can mount the graph: the page stays blank.
         * Another client can advance the scene between this page's layout
         * and its first paint, so the layout's frame may already be behind.
         * Mount it anyway; the newest frame is requested once it is drawn. */
        const firstMount = !!(fullFigure && render && graphNeverMounted(target));
        if (render&&!firstMount&&!figureMetadataIsCurrent(render,target)) {
          if (fullFigure) noteFrameWitness(target, layout, incomingTracesForWitness(args, objectFigure), "stale-before-queue");
          return Promise.resolve(args[0]);
        }
        if (name === "relayout" && layout &&
            typeof window.MatterVisInvalidateSemanticHover === "function") {
          const touchesCamera = layout["scene.camera"] ||
            (layout.scene && layout.scene.camera) ||
            Object.keys(layout).some(function (key) { return key.indexOf("scene.camera.") === 0; });
          if (touchesCamera) window.MatterVisInvalidateSemanticHover();
        }
        const gd=target;
        if (fullFigure&&render&&gd) {
          const receiver=this;
          const revision=function(lay) {return lay&&lay.scene&&lay.scene.uirevision!==undefined?lay.scene.uirevision:lay&&lay.uirevision;};
          // Scene generation is part of the delivered identity. Close/undo
          // resets the render revision and can reuse the same camera
          // revision and uirevision on the same scene id.
          const key=JSON.stringify([
            render.server_started_at,
            render.scene_id,
            String(render.scene_generation||""),
            render.render_revision,
            render.camera_revision||0,
            revision(layout),
          ]);
          let frameApplied=false;
          let mountingStale=false;
            const deliver=function() {
            /* The frame waits out an in-progress pointer before drawing, but
             * it must not keep the FIFO closed while it waits. Camera
             * relayouts during that gesture have to reach Plotly. */
            if (interactionActive) {
              const state = gd.__mvRenderQueueState;
              if (state) state.parked = true;
              return interactionSettled.then(function () {
                if (state) state.parked = false;
                return deliver();
              });
            }
            const shown = renderMetadataFromLayout(gd.layout);
            const shownScene = shown && shown.scene_id ? String(shown.scene_id) : "";
            const incomingScene = render.scene_id ? String(render.scene_id) : "";
            const replayFrame = !!(layout && layout.meta && layout.meta.mattervis_replay);
            const alreadyShowing = !replayFrame && gd.__mvDeliveredFrame===key && (!incomingScene || !shownScene || incomingScene===shownScene);
            /* Do not leave the busy pill behind when a stale/duplicate frame
             * is rejected. Mark the request busy only after the frame gate
             * confirms that this Plotly call will actually run. */
            if (gd.__mvInFlightFrame===key) return gd;
            const currentAtDelivery = figureMetadataIsCurrent(render,gd);
            mountingStale = !currentAtDelivery && firstMount && graphNeverMounted(gd);
            if (!mountingStale && (!currentAtDelivery||alreadyShowing)) {
              noteFrameWitness(gd, layout, incomingTracesForWitness(args, objectFigure), alreadyShowing ? "already-showing" : "stale-at-delivery");
              return gd;
            }
            if (loadingPlaceholder(layout)) {
              const shownNow = renderMetadataFromLayout(gd.layout);
              const shownPending = !!(gd.layout && gd.layout.meta && gd.layout.meta.mattervis_pending);
              const selectedNow = typeof currentSceneId === "function" ? currentSceneId() : null;
              if (shownNow && shownNow.scene_id && !shownPending && selectedNow &&
                  String(shownNow.scene_id) === String(selectedNow) &&
                  String(render.scene_id) === String(selectedNow)) return gd;
            }
            gd.__mvInFlightFrame=key;
            const statusNode = document.getElementById("mv-render-status");
            if (statusNode) {
              statusNode.hidden = false;
              statusNode.textContent = "Rendering structure…";
              statusNode.setAttribute("data-level", "busy");
            }
            if (layout && layout.scene && render && render.scene_id && window.__mvFittedFrames) {
              const superseded = window.MatterVisViewCamera && typeof window.MatterVisViewCamera.noteFigureFrame === "function" && window.MatterVisViewCamera.noteFigureFrame(render, layout);
              const fitted = window.__mvFittedFrames[String(render.scene_id)];
              const identityOk = !window.MatterVisViewCamera || typeof window.MatterVisViewCamera.fittedIdentityMatches !== "function" || window.MatterVisViewCamera.fittedIdentityMatches(fitted, render);
              const fittedAspect = identityOk && fitted && fitted.aspectratio;
              if (!superseded && fittedAspect && Number.isFinite(Number(fittedAspect.x))) {
                layout.scene.aspectmode = "manual";
                layout.scene.aspectratio = {x: Number(fittedAspect.x), y: Number(fittedAspect.y), z: Number(fittedAspect.z)};
                const fittedRanges = fitted.ranges || {};
                ["xaxis", "yaxis", "zaxis"].forEach(function (axis) {
                  const range = fittedRanges[axis[0]];
                  if (!range || !Number.isFinite(Number(range[0])) || !Number.isFinite(Number(range[1]))) return;
                  const target = layout.scene[axis] || (layout.scene[axis] = {});
                  target.autorange = false;
                  target.range = [Number(range[0]), Number(range[1])];
                });
              }
            }
            if (layout && layout.scene) {
              gd.__mvCanonicalViewport = {
                aspectmode: layout.scene.aspectmode || null,
                aspectratio: layout.scene.aspectratio ? JSON.parse(JSON.stringify(layout.scene.aspectratio)) : null,
              };
            }
            const previous=renderMetadataFromLayout(gd.layout);
            let next=layout;
            const sameMount=!!(layout.scene&&previous&&previous.scene_id===render.scene_id&&previous.server_started_at===render.server_started_at&&String(previous.scene_generation||"")===String(render.scene_generation||""));
            /* A camera command (Fit, Reset, Recommend) stamps its revision on
             * scene.uirevision when it is applied. A frame built or cached
             * before that command can arrive afterwards with the older baked
             * camera and the unstamped token; drawing it would put the old
             * pose back under the command's revision while the fitted aspect
             * and ranges stay. Such a frame carries a camera revision older
             * than the applied command, so it keeps the live pose. A frame
             * at or past the applied revision still owns its camera. */
            /* The applied revision is scoped to scene:generation and the
             * server session, as view_camera.js stamps it. Read it here
             * without a helper: this wrapper is also loaded on its own. */
            const mountScope=String(render.scene_id||"")+":"+(render.scene_generation===undefined||render.scene_generation===null?"":String(render.scene_generation));
            const liveScope=gd.__mvCameraRevisionScope!=null?String(gd.__mvCameraRevisionScope):"";
            const liveEpoch=gd.__mvCameraRevisionEpoch!=null?String(gd.__mvCameraRevisionEpoch):"";
            const frameEpoch=render.server_started_at!=null?String(render.server_started_at):"";
            const scopeMatches=liveScope===mountScope&&!(liveEpoch&&frameEpoch&&liveEpoch!==frameEpoch);
            const appliedRevision=sameMount&&scopeMatches?Number(gd.__mvCameraRevision):NaN;
            const frameRevision=Number(render.camera_revision||0);
            /* Strictly older only: a frame (or a recovery frame) at the
             * applied revision is that command's own delivery and paints
             * its camera. */
            const frameOlder=Number.isFinite(appliedRevision)&&Number.isFinite(frameRevision)&&frameRevision<appliedRevision;
            if (sameMount&&(revision(gd.layout)===revision(layout)||frameOlder)) {
              const camera=window.mattervisCurrentCamera&&window.mattervisCurrentCamera(gd);
              if (camera && !layoutOwnsUnadoptedWheel(gd, layout.scene.camera, camera)) {
                const liveCamera=JSON.parse(JSON.stringify(camera));
                /* The live GL camera is often still the previous projection
                 * when an orthographic frame arrives under the same
                 * uirevision. Keep the commanded projection; the eye stays
                 * live so a drag is not snapped back. A wheel whose radius
                 * the controller never adopted is the exception: that
                 * layout eye is the server pose, and copying the live eye
                 * would paint the previous distance. */
                const commanded=layout.scene.camera&&layout.scene.camera.projection;
                const commandedType=commanded&&(commanded.type||commanded);
                const liveType=liveCamera.projection&&(liveCamera.projection.type||liveCamera.projection);
                if (commandedType&&String(commandedType)!==String(liveType||"")) {
                  liveCamera.projection=typeof commanded==="string"?{type:commanded}:JSON.parse(JSON.stringify(commanded));
                }
                next=Object.assign({},layout,{scene:Object.assign({},layout.scene,{camera:liveCamera})});
              }
            }
            const projectionSplit = projectionRangeSplit(gd, next);
            const plotted = projectionSplit ? layoutWithProjection(next, projectionSplit.liveType) : next;
            if (objectFigure) args[1]=Object.assign({},args[1],{layout:plotted});
            else args[2]=plotted;
            /* Hold camera relayouts inside this task so the geometry frame
             * cannot be stored as the scene pose. A tab return reuses a body
             * whose baked camera is older than the acknowledged orbit. The
             * server already owns that pose and applies it after the traces. */
            const releaseCapture = suppressCameraCapture(gd);
            /* Relayouts Plotly makes while this figure is rendering belong
             * to the figure. A camera relayout outside it is a newer pose.
             * The depth drops when this call returns. The stamp stays so a
             * Dash relayoutData delivered afterwards is still this frame,
             * including one that arrives during a wheel. */
            gd.__mvFrameReactStartedAt = Date.now();
            gd.__mvInsideFrameReact = Number(gd.__mvInsideFrameReact || 0) + 1;
            window.__mvProgrammaticCameraDepth = Number(window.__mvProgrammaticCameraDepth || 0) + 1;
            const plottedEye = plotted && plotted.scene && plotted.scene.camera && plotted.scene.camera.eye;
            if (plottedEye) window.__mvProgrammaticCameraStamp = {eye: plottedEye, at: Date.now()};
            const releaseFrameReact = function () {
              gd.__mvInsideFrameReact = Math.max(0, Number(gd.__mvInsideFrameReact || 1) - 1);
              window.__mvProgrammaticCameraDepth = Math.max(0, Number(window.__mvProgrammaticCameraDepth || 1) - 1);
            };
            let pending;
            try {
              pending = original.apply(receiver, args);
            } catch (err) {
              releaseFrameReact();
              if (releaseCapture) releaseCapture();
              throw err;
            }
            let projectionSettled = !projectionSplit;
            function replayGeometry() {
              const replay = args.slice();
              const stamp = "#recover" + String(Date.now());
              function bump(lay) {
                if (!lay || typeof lay !== "object") return lay;
                const copy = Object.assign({}, lay);
                copy.datarevision = String(copy.datarevision || "") + stamp;
                return copy;
              }
              if (objectFigure && replay[1] && typeof replay[1] === "object") {
                const figure = Object.assign({}, replay[1]);
                if (Array.isArray(figure.data)) figure.data = figure.data.slice();
                figure.layout = bump(figure.layout);
                replay[1] = figure;
              } else {
                if (Array.isArray(replay[1])) replay[1] = replay[1].slice();
                replay[2] = bump(replay[2]);
              }
              gd.__mvInsideFrameReact = Number(gd.__mvInsideFrameReact || 0) + 1;
              let replayed;
              try {
                replayed = original.apply(receiver, replay);
              } catch (err) {
                gd.__mvInsideFrameReact = Math.max(0, Number(gd.__mvInsideFrameReact || 1) - 1);
                throw err;
              }
              return Promise.resolve(replayed).then(function (value) {
                gd.__mvInsideFrameReact = Math.max(0, Number(gd.__mvInsideFrameReact || 1) - 1);
                return value;
              }, function (err) {
                gd.__mvInsideFrameReact = Math.max(0, Number(gd.__mvInsideFrameReact || 1) - 1);
                throw err;
              });
            }
            function clearRenderStatus() {
              const done = document.getElementById("mv-render-status");
              if (!done) return;
              const level = done.getAttribute("data-level");
              if (level === "busy" || level === "error") {
                done.hidden = true;
                done.textContent = "";
                done.setAttribute("data-level", "");
              }
            }
            function emptyRendererFailure() {
              gd.__mvDeliveredFrame = undefined;
              const failed = document.getElementById("mv-render-status");
              if (failed) {
                failed.hidden = false;
                failed.textContent = "The 3D view did not finish drawing.";
                failed.setAttribute("data-level", "error");
              }
              return Promise.reject(new Error("empty renderer"));
            }
            return Promise.resolve(pending).then(function(result) {
              releaseFrameReact();
              if (releaseCapture) releaseCapture();
              frameApplied=true;
              if (!projectionSplit) return result;
              /* A same-scene drag may still own the eye. Put that eye back
               * before the projection change, and do not enqueue either
               * call: both must finish before this FIFO task releases. */
              return restoreInProgressDrag(gd).then(function () {
                if (!projectionFollowStillCurrent(render)) return result;
                const rawRelayout = window.Plotly.relayout && window.Plotly.relayout.__mattervisOriginal;
                if (typeof rawRelayout !== "function") return result;
                const releaseFollow = suppressCameraCapture(gd);
                let follow;
                try {
                  follow = rawRelayout.call(window.Plotly, gd, {
                    "scene.camera.projection.type": projectionSplit.incomingType,
                  });
                } catch (err) {
                  releaseFollow();
                  throw err;
                }
                return Promise.resolve(follow).then(function () {
                  releaseFollow();
                  const repair = axisRangeRepairPatch(next && next.scene);
                  if (!repair) {
                    projectionSettled = true;
                    return result;
                  }
                  /* A range event here is the frame finishing its own box,
                   * not a pointer gesture for Dash to store. */
                  const releaseRepair = suppressCameraCapture(gd);
                  const emit = gd.emit;
                  if (typeof emit === "function") {
                    gd.emit = function (eventName) {
                      if (eventName === "plotly_relayout") return gd;
                      return emit.apply(this, arguments);
                    };
                  }
                  const restoreEmit = function () {
                    if (typeof emit === "function" && gd.emit !== emit) gd.emit = emit;
                    releaseRepair();
                  };
                  let repaired;
                  try { repaired = rawRelayout.call(window.Plotly, gd, repair); }
                  catch (err) {
                    restoreEmit();
                    throw err;
                  }
                  return Promise.resolve(repaired).then(function () {
                    restoreEmit();
                    projectionSettled = true;
                    return result;
                  }, function (err) {
                    restoreEmit();
                    throw err;
                  });
                }, function (err) {
                  releaseFollow();
                  throw err;
                });
              });
            }, function (err) {
              releaseFrameReact();
              if (releaseCapture) releaseCapture();
              throw err;
            }).then(function (result) {
              if (gd.__mvInFlightFrame===key) gd.__mvInFlightFrame="";
              const done = document.getElementById("mv-render-status");
              if (done && done.getAttribute("data-level") === "busy") {
                done.hidden = true;
                done.textContent = "";
              }
              /* A Plotly figure replacement can leave the previous hover
               * payload alive on the recycled graph node.  Clear semantic
               * hover state after every complete frame so a right-click on
               * the new scene cannot dispatch an object from the old one. */
              if (typeof window.MatterVisInvalidateSemanticHover === "function") {
                window.MatterVisInvalidateSemanticHover();
              }
              if (typeof releaseStaleWebGL === "function") releaseStaleWebGL(gd);
              if (window.MatterVisViewCamera && typeof window.MatterVisViewCamera.installWheelZoom === "function") {
                window.MatterVisViewCamera.installWheelZoom(gd);
              }
              if (window.MatterVisViewCamera && typeof window.MatterVisViewCamera.installCanvasRefit === "function") {
                window.MatterVisViewCamera.installCanvasRefit(gd);
              }
              /* A projection relayout disposes the gl3d canvas. The loss
               * listener is bound to that canvas, so attach it again on the
               * canvas this frame left mounted. */
              if (window.MatterVisViewCamera && typeof window.MatterVisViewCamera.installContextLoss === "function") {
                window.MatterVisViewCamera.installContextLoss(gd);
              }
              /* The geometry react has already replaced the mounted figure.
               * Advance the generation even when the projection follow-up is
               * skipped, so a callback stamped with the previous generation
               * cannot still match. The delivery key stays unset until the
               * requested projection is the one on screen. */
              gd.__mvGraphGeneration=Number(gd.__mvGraphGeneration||0)+1;
              if (mountingStale) scheduleStaleMountRecovery(render);
              if (!projectionSettled) return result;
              if (visible3dData(gd) && liveRendererEmpty(gd)) {
                rendererDiag("empty-renderer", {scene: render && render.scene_id || null});
                if (!deliver.__mvRendererRetried) {
                  deliver.__mvRendererRetried = true;
                  rendererDiag("renderer-recovery", {scene: render && render.scene_id || null});
                  return Promise.resolve(replayGeometry()).then(function () {
                    if (window.MatterVisViewCamera && typeof window.MatterVisViewCamera.installContextLoss === "function") {
                      window.MatterVisViewCamera.installContextLoss(gd);
                    }
                    if (visible3dData(gd) && liveRendererEmpty(gd)) return emptyRendererFailure();
                    return confirmDelivered(result);
                  });
                }
                return emptyRendererFailure();
              }
              return confirmDelivered(result);
              function confirmDelivered(value) {
                /* The projection follow-up is the only post-react relayout
                 * the frame task issues. A same-projection react already
                 * installs the new ranges. A second scene-box relayout would
                 * redraw ranges together with a projection change, which is
                 * the clip this split exists to avoid. Fit restore and the
                 * acknowledged camera still run here, and a rejection from
                 * either one leaves the delivery key unset. */
                return Promise.resolve().then(function () {
                  const cameraApi = window.MatterVisViewCamera;
                  const fittedRestore = cameraApi && typeof cameraApi.reapplyFittedFrame === "function"
                    ? cameraApi.reapplyFittedFrame(gd)
                    : null;
                  return Promise.resolve(fittedRestore);
                }).then(function () {
                  const sceneId = render && render.scene_id ? String(render.scene_id) : "";
                  return sceneId ? applyServerCamera(sceneId) : null;
                }).then(function () {
                  clearRenderStatus();
                  bindLivePoseEvents(gd);
                  gd.__mvDeliveredFrame=key;
                  if (next && next.scene && next.scene.camera) {
                    gd.__mvSceneCamera = JSON.parse(JSON.stringify(next.scene.camera));
                    gd.__mvSceneCameraOwner = String(render.scene_id || "");
                  }
                  noteFrameWitness(gd, next, incomingTracesForWitness(args, objectFigure), "applied");
                  if (projectionSplit) return value;
                  return restoreInProgressDrag(gd).then(function () { return value; });
                });
              }
            }, function (err) {
              if (gd.__mvInFlightFrame===key) gd.__mvInFlightFrame="";
              const done = document.getElementById("mv-render-status");
              if (done && done.getAttribute("data-level") === "busy") {
                done.hidden = true;
                done.textContent = "";
              }
              throw err;
            });
          };
          // Both Dash signatures and WS pass here. Retry after failures;
          // neither receipt nor a rejected react is a delivered frame.
          const sceneKey = render && render.scene_id ? String(render.scene_id) : "";
          return enqueueRender(gd, deliver, {
            frameKey: key,
            supersede: {
              scene: sceneKey,
              generation: Number(render.scene_generation || 0),
              revision: Number(render.render_revision || 0),
              camera: Number(render.camera_revision || 0),
              pending: loadingPlaceholder(layout),
            },
          }).then(function (result) {
            /* An already-running react cannot be cancelled when a newer
             * camera abandons its queue. Restore that command after the
             * frame releases the FIFO, through the bounded camera path. */
            const latest = gd.__mvLatestCamera;
            const camera = window.MatterVisViewCamera;
            if (!frameApplied || !frameCameraIsStale(render, gd) || !latest || !camera ||
                typeof camera.applyAsync !== "function") return result;
            /* __mvLatestCamera is the last applyAsync snapshot. A drag does
             * not write it, so it can still be the command from before that
             * drag. The geometry body is behind the graph clock, and this
             * hook would paint that command over the pose applyServerCamera
             * just restored. The book owns that revision. A command newer
             * than the book still applies. */
            if (rememberedPoseOwnsClock(render, gd, latest.snapshot)) return result;
            const fittedNow = window.__mvFittedFrames && window.__mvFittedFrames[String(render.scene_id)];
            return camera.applyAsync(latest.snapshot, {
              scene_id: render.scene_id,
              scene_generation: render.scene_generation,
              camera_version: Number(gd.__mvCameraRevision),
              server_started_at: gd.__mvCameraRevisionEpoch,
              command: latest.command,
              aspectratio: fittedNow && fittedNow.aspectratio || null,
              ranges: fittedNow && fittedNow.ranges || null,
            }).then(function () { return result; }, function (error) {
              if (/stale/.test(String(error && error.message || error))) return result;
              throw error;
            });
          });
        }
        if (name === "relayout" && isSizeOnlyRelayout(layout) && target && typeof target.emit === "function") {
          const sizeTarget = target;
          const before = window.mattervisCurrentCamera ? window.mattervisCurrentCamera(sizeTarget) : null;
          const commandAtStart = sizeTarget.__mvLatestCamera || null;
          const emit = sizeTarget.emit;
          sizeTarget.emit = function (eventName, data) {
            if (eventName === "plotly_relayout" && !relayoutTouchesCamera(data)) return sizeTarget;
            return emit.apply(this, arguments);
          };
          const restoreEmit = function () {
            if (sizeTarget.emit !== emit) sizeTarget.emit = emit;
          };
          let pending;
          try {
            pending = original.apply(this, args);
          } catch (err) {
            restoreEmit();
            throw err;
          }
          return Promise.resolve(pending).then(function (result) {
            restoreEmit();
            return restoreCommandedCamera(sizeTarget, before, commandAtStart).then(function () { return result; });
          }, function (err) {
            restoreEmit();
            throw err;
          });
        }
        const allowCamera = name === "relayout" && layout && (layout["scene.camera"] || (layout.scene && layout.scene.camera) ||
          Object.keys(layout).some(function (key) { return key.indexOf("scene.camera.") === 0; }));
        /* The gl eye can already show the orbit while the stored sample
         * still holds the pre-drag pose. Sample the displayed camera at
         * the moment this relayout is requested, then put that eye back
         * before the promise the caller is awaiting resolves. A restore
         * relayout sets __mvRestoringDrag first, so it does not sample
         * the eye it is in the process of replacing. */
        const captureDrag = !!(
          allowCamera && target && !target.__mvRestoringDrag && sameSceneDragInProgress(target)
        );
        if (captureDrag && typeof window.__mvNoteInProgressDrag === "function") {
          window.__mvNoteInProgressDrag(target);
        }
        function withDragRestore(result) {
          if (!captureDrag || typeof window.__mvRestoreInProgressDrag !== "function") {
            return Promise.resolve(result);
          }
          return Promise.resolve(window.__mvRestoreInProgressDrag(target)).then(function () {
            return result;
          });
        }
        const queueState = target && target.__mvRenderQueueState;
        if (allowCamera && queueState && queueState.running && !queueState.reentrantToken && !queueState.parked) {
          const owner = Object.assign({}, renderMetadataFromLayout(target.layout));
          return enqueueRender(target, function () {
            if (owner.scene_id && !cameraOwnerCurrent(owner, target)) return target;
            return original.apply(window.Plotly, args);
          }).then(function (result) {
            if (window.MatterVisViewCamera && typeof window.MatterVisViewCamera.installContextLoss === "function") {
              window.MatterVisViewCamera.installContextLoss(target);
            }
            return withDragRestore(result);
          });
        }
        if (allowCamera) holdCameraRelayout();
        let cameraPending;
        try {
          cameraPending = original.apply(this, args);
        } catch (err) {
          if (allowCamera) releaseCameraRelayout();
          throw err;
        }
        if (!allowCamera) return cameraPending;
        const clearCameraAllow = function () { releaseCameraRelayout(); };
        return Promise.resolve(cameraPending).then(function (result) {
          clearCameraAllow();
          if (window.MatterVisViewCamera && typeof window.MatterVisViewCamera.installContextLoss === "function") {
            window.MatterVisViewCamera.installContextLoss(target);
          }
          return withDragRestore(result);
        }, function (err) {
          clearCameraAllow();
          throw err;
        });
      };
      wrapped.__mattervisRenderGate=true;
      wrapped.__mattervisOriginal=original;
      window.Plotly[name]=wrapped;
    }
    wrap("newPlot");
    wrap("react");
    wrap("update");
    wrap("relayout");
    wrap("restyle");
  }
  installPlotlyRenderGate();
  function setInteraction(active) { setDashStore("graph-interaction-store", {active:!!active, ts:Date.now()}); }
  /* Compatibility fallback for the brief asset-load window before
   * view_updates.js installs the typed submitter. Normal complete-frame
   * delivery always reaches MatterVisViewUpdates first. */
  function applyFigurePush(data, layout) {
    var gd = graphDiv(); if (!gd||!window.Plotly) return Promise.resolve();
    return window.Plotly.react(gd, data||[], layout||{}).catch(function(error) {
      console.warn("MatterVis frame delivery failed", error);
    });
  }
  function scheduleQueuedSceneFigureRetry(sceneId, attempt) {
    const key = String(sceneId || "");
    const queued = key && pendingFigureByScene[key];
    if (!key || pendingFigureRetryTimers[key] || !queued) return;
    attempt = Number(attempt || 0);
    // Preserve the handoff budget when settle detects a stale tab paint and
    // has to return to the selected-scene retry path.  Without this marker,
    // the settle fallback restarted at zero and could schedule another full
    // handoff window indefinitely.
    queued.handoffAttempts = attempt;
    // Scene-tab callbacks can spend several seconds in a Dash turn while the
    // old figure is still mounted. Keep the retry bounded, but long enough to
    // bridge that handoff instead of dropping the only complete frame.
    if (attempt >= 120) {
      const selected = typeof currentSceneId === "function" ? currentSceneId() : null;
      // The selected scene reports a missed paint and drops its frame. A
      // frame for a scene that is not selected stays parked: the duplicating
      // page can still be on the source tab when this budget ends, and
      // deleting the copy's only complete frame leaves the old title up.
      if (selected && String(selected) !== key) return;
      if (selected && String(selected) === key) {
        const message = "Scene frame was not applied";
        const statusNode = document.getElementById("mv-render-status");
        if (statusNode) {
          statusNode.hidden = false;
          statusNode.textContent = message;
          statusNode.setAttribute("data-level", "error");
        }
        window.__mvRenderStatus = {scene_id: key, level: "error", message: message};
      }
      delete pendingFigureByScene[key];
      return;
    }
    pendingFigureRetryTimers[key] = setTimeout(function () {
      delete pendingFigureRetryTimers[key];
      flushQueuedSceneFigure(key, attempt + 1);
    }, Math.min(250, 25 * (attempt + 1)));
  }
  function queuedSceneFigureMatchesCanvas(queued) {
    if (typeof graphDiv !== "function") return true;
    const gd = graphDiv();
    if (!gd || !queued || !queued.figure) return true;
    const expected = renderMetadataFromLayout(queued.figure.layout || {});
    const shown = renderMetadataFromLayout(gd.layout || {});
    // Early Plotly mounts and the small VM harness do not expose metadata.
    // Once a live layout exists, require the complete render identity so a
    // delayed Dash repaint cannot release the only parked frame too early.
    if (!expected || !shown) return true;
    return String(expected.scene_id || "") === String(shown.scene_id || "") &&
      (!expected.scene_generation || !shown.scene_generation ||
        String(expected.scene_generation) === String(shown.scene_generation)) &&
      Number(expected.render_revision || 0) === Number(shown.render_revision || 0) &&
      Number(expected.display_version || 0) === Number(shown.display_version || 0) &&
      (!expected.camera_revision || !shown.camera_revision ||
        Number(shown.camera_revision) >= Number(expected.camera_revision));
  }
  function scheduleQueuedSceneFigureSettle(sceneId, queued, settleAttempt) {
    const key = String(sceneId || "");
    if (!key || pendingFigureByScene[key] !== queued || pendingFigureRetryTimers[key]) return;
    settleAttempt = Number(settleAttempt || 0);
    // A busy Dash callback can repaint the previous figure several seconds
    // after Plotly.react resolves (especially during rapid tab switching).
    // Keep the selected frame parked long enough for that repaint to settle;
    // the per-scene retry budget remains bounded.
    if (settleAttempt >= 40) {
      delete pendingFigureByScene[key];
      return;
    }
    pendingFigureRetryTimers[key] = setTimeout(function () {
      delete pendingFigureRetryTimers[key];
      if (pendingFigureByScene[key] !== queued) return;
      if (queuedSceneFigureMatchesCanvas(queued)) {
        // Dash may repaint with its stale figure prop just after Plotly.react
        // resolves. Require several stable observations before releasing the
        // parked frame so that repaint gets a second replay if needed.
        if (settleAttempt >= 8) {
          delete pendingFigureByScene[key];
          return;
        }
        scheduleQueuedSceneFigureSettle(key, queued, settleAttempt + 1);
        return;
      }
      // The first settle observation can see the stale Dash layout before
      // Plotly.react's promise has updated the canvas. Reapply the same
      // selected frame with the settle counter advancing independently from
      // the tab handoff counter; this keeps the replay bounded and avoids
      // resetting the counter on every stale observation.
      if (typeof figurePushIsCurrent === "function" && !figurePushIsCurrent(queued)) {
        scheduleQueuedSceneFigureRetry(key, Number(queued.handoffAttempts || 0));
        return;
      }
      replayQueuedSceneFigure(key, queued, settleAttempt + 1);
    }, settleAttempt ? 100 : 250);
  }
  function clearQueuedSceneFigure(sceneId, sequence) {
    const key = String(sceneId || "");
    if (!key) return;
    const queued = pendingFigureByScene[key];
    if (!queued) return;
    const queuedSeq = Number(queued.figure_seq || queued.seq || 0);
    const directSeq = Number(sequence || 0);
    // A direct frame supersedes only an equal/newer parked frame.  If either
    // frame has no sequence, retain the parked one unless the direct frame is
    // sequenced; an unknown frame must not accidentally discard a newer one.
    if (!directSeq && queuedSeq) return;
    if (directSeq && queuedSeq && queuedSeq > directSeq) return;
    if (pendingFigureRetryTimers[key]) {
      clearTimeout(pendingFigureRetryTimers[key]);
      delete pendingFigureRetryTimers[key];
    }
    delete pendingFigureByScene[key];
  }
  function replayQueuedSceneFigure(sceneId, queued, nextSettleAttempt) {
    const key = String(sceneId || "");
    nextSettleAttempt = Number(nextSettleAttempt || 0);
    // Metadata reads during Plotly.react must not start another flush.
    // That second flush sees the canvas already matching and drops the
    // parked frame before the settle observer can catch a stale repaint.
    queued._delivering = true;
    const finishedDelivery = function () { queued._delivering = false; };
    const submitter = window.MatterVisViewUpdates &&
      typeof window.MatterVisViewUpdates.submit === "function"
      ? window.MatterVisViewUpdates.submit
      : null;
    if (submitter) {
      // Dash can repaint an older complete figure after the first submit.
      // Mark every bounded replay so the typed gate and Plotly render gate
      // may reapply an equal-key frame instead of treating it as delivered.
      queued._mvForceReplay = true;
      let submitted;
      try {
        // Re-enter the typed submitter on replay.  A parked frame may have
        // become stale while it waited for the tab handoff, so bypassing the
        // submitter here would skip its scene-generation, version, epoch and
        // delivered-key checks.
        submitted = submitter(queued);
      } catch (_) {
        finishedDelivery();
        scheduleQueuedSceneFigureRetry(key, Number(queued.handoffAttempts || 0));
        return;
      }
      if (submitted === "stale") {
        finishedDelivery();
        scheduleQueuedSceneFigureRetry(key, Number(queued.handoffAttempts || 0));
        return;
      }
      if (submitted && typeof submitted.then === "function") {
        submitted.then(function (result) {
          finishedDelivery();
          if (result === "stale") {
            scheduleQueuedSceneFigureRetry(key, Number(queued.handoffAttempts || 0));
            return;
          }
          scheduleQueuedSceneFigureSettle(key, queued, nextSettleAttempt);
        }, function () {
          finishedDelivery();
          scheduleQueuedSceneFigureRetry(key, Number(queued.handoffAttempts || 0));
        });
        return;
      }
      finishedDelivery();
      scheduleQueuedSceneFigureSettle(key, queued, nextSettleAttempt);
      return;
    }
    /* The typed submitter is normally present; retain a bounded startup
     * fallback while the separate asset is still loading. */
    const applied = applyFigurePush(queued.figure.data || [], queued.figure.layout || {});
    if (applied && typeof applied.then === "function") {
      applied.then(function () {
        finishedDelivery();
        scheduleQueuedSceneFigureSettle(key, queued, nextSettleAttempt);
      }, function () {
        finishedDelivery();
      });
    } else {
      finishedDelivery();
      scheduleQueuedSceneFigureSettle(key, queued, nextSettleAttempt);
    }
  }
  function sidebarHasScene(sceneId) {
    // A tab's figure can arrive while the sidebar still shows the previous
    // scene. Painting that figure lets a click land on the old widgets and
    // never commit. Hold the frame until the control stamp names this scene.
    // A missing stamp is the first paint and must not block.
    const doc = typeof document !== "undefined" ? document : null;
    if (!doc || typeof doc.getElementById !== "function") return true;
    const node = doc.getElementById("scene-controls-scene");
    const text = node && typeof node.textContent === "string" ? node.textContent : "";
    if (!text) return true;
    try {
      const parsed = JSON.parse(text);
      if (!parsed || !parsed.scene_id) return true;
      return String(parsed.scene_id) === String(sceneId);
    } catch (error) {
      return true;
    }
  }
  function flushQueuedSceneFigure(targetSceneId, attempt) {
    // Plotly.react reads the fast-view metadata, and that read flushes a
    // parked frame whose revision just became current. The flush already on
    // the stack is that apply; starting another one here never returns.
    if (flushQueuedSceneFigure._active) return;
    flushQueuedSceneFigure._active = true;
    try {
    const sceneId = targetSceneId ? String(targetSceneId) : currentSceneId();
    if (!sceneId) return;
    const queued = pendingFigureByScene[String(sceneId)];
    if (!queued) return;
    if (!sidebarHasScene(sceneId)) {
      scheduleQueuedSceneFigureRetry(sceneId, attempt);
      return;
    }
    if (!figurePushIsCurrent(queued)) {
      // Once the requested tab is actually selected, let the typed submitter
      // make the final complete-frame decision. The fast handoff fence can
      // still lag the selected scene's metadata by one Dash turn even though
      // the frame is valid for this canvas; refusing to submit here strands
      // the parked frame until the retry budget expires.
      if (String(currentSceneId() || "") === String(sceneId)
          && window.MatterVisViewUpdates
          && typeof window.MatterVisViewUpdates.submit === "function") {
        replayQueuedSceneFigure(sceneId, queued);
        return;
      }
      // A completed frame may beat Dash's selected-tab paint by several
      // turns. Keep the revision-0 frame parked by scene and retry the handoff
      // briefly instead of evaluating its fence only once while the previous
      // scene is still selected.
      scheduleQueuedSceneFigureRetry(sceneId, attempt);
      return;
    }
    if (pendingFigureRetryTimers[String(sceneId)]) {
      clearTimeout(pendingFigureRetryTimers[String(sceneId)]);
      delete pendingFigureRetryTimers[String(sceneId)];
    }
    // A newer frame for this scene may have arrived while the parked frame
    // waited for the selected tab.  Keep the same per-scene sequence fence
    // used by the transport path so an older parked frame cannot repaint over
    // the newer one during replay.
    const queuedSeq = Number(queued.figure_seq || queued.seq || 0);
    const seenSeq = typeof latestFigureSeqByScene !== "undefined"
      ? Number(latestFigureSeqByScene[String(sceneId)] || 0)
      : 0;
    if (queuedSeq && seenSeq && queuedSeq < seenSeq) {
      clearQueuedSceneFigure(sceneId, queuedSeq);
      return;
    }
    // A newer frame may already be visible while this parked frame was waiting
    // for the selected tab. Never let the older frame repaint over it.
    const gd = typeof graphDiv === "function" ? graphDiv() : null;
    const queuedRender = typeof renderMetadataFromLayout === "function"
      ? renderMetadataFromLayout(queued.figure.layout || {})
      : null;
    const shownRender = typeof renderMetadataFromLayout === "function"
      ? renderMetadataFromLayout(gd && gd.layout)
      : null;
    const sameSceneEpoch = queuedRender && shownRender
      && String(queuedRender.scene_id || "") === String(shownRender.scene_id || "")
      && (!queuedRender.server_started_at || !shownRender.server_started_at
        || String(queuedRender.server_started_at) === String(shownRender.server_started_at))
      && (!queuedRender.scene_generation || !shownRender.scene_generation
        || String(queuedRender.scene_generation) === String(shownRender.scene_generation));
    if (sameSceneEpoch
        && Number(shownRender.render_revision || 0) >= Number(queuedRender.render_revision || 0)
        && (!queuedRender.camera_revision || !shownRender.camera_revision
          || Number(shownRender.camera_revision) >= Number(queuedRender.camera_revision))) {
      clearQueuedSceneFigure(sceneId, Number(queued.figure_seq || queued.seq || 0));
      return;
    }
    replayQueuedSceneFigure(sceneId, queued);
    } finally {
      flushQueuedSceneFigure._active = false;
    }
  }
  /* The first mount painted a frame older than this page expects. Newer
   * frames that arrived before the mount could not be applied, and their
   * sequence is already recorded for the scene; with this scene now on the
   * canvas the duplicate fence would refuse them again. Forget that one
   * scene's sequence and resync it. The revision fences still reject older
   * frames. */
  function scheduleStaleMountRecovery(render) {
    const mounted = render && render.scene_id ? String(render.scene_id) : "";
    setTimeout(function () {
      const selected = currentSceneId();
      const key = selected ? String(selected) : mounted;
      if (!key) return;
      delete latestFigureSeqByScene[key];
      if (pendingFigureByScene[key]) flushQueuedSceneFigure(key, 0);
      resyncScene(key);
    }, 0);
  }
  // Dash applies ``scene-tabs.value`` and paints the selected tab in
  // separate turns.  A completed upload can therefore be queued by the
  // figure subscriber before the tab subtree changes; that change is an
  // attribute update and is intentionally outside the child-list observer
  // below.  Let the upload completion explicitly flush the queued frame at
  // the selection barrier, with a couple of deferred retries for the case
  // where Dash has not painted its value yet.
  window.MatterVisFlushSceneFrame = function (sceneId) {
    if (sceneId !== null && sceneId !== undefined && sceneId !== "") {
      window.MatterVisSelectScene(sceneId);
      pendingSceneTabScrollId = String(sceneId);
      if (typeof scheduleSceneTabScroll === "function") {
        scheduleSceneTabScroll(sceneId);
      }
    }
    flushQueuedSceneFigure();
    [0, 50, 250].forEach(function (delay) {
      setTimeout(flushQueuedSceneFigure, delay);
    });
  };
  function flushPendingFigurePush() {
    if (endInteraction) { endInteraction(); endInteraction=null; }
    if (!pendingFigurePush) return;
    var p = pendingFigurePush;
    pendingFigurePush = null;
    if (!figurePushIsCurrent(p)) {
      if (p.scene_id) {
        const key=String(p.scene_id);
        const previous=pendingFigureByScene[key];
        const previousSeq=Number(previous && (previous.figure_seq || previous.seq) || 0);
        const seq=Number(p.figure_seq || p.seq || 0);
        if (!previous || !previousSeq || (seq && seq >= previousSeq)) {
          pendingFigureByScene[key]=p;
          scheduleQueuedSceneFigureRetry(key, 0);
        }
      }
      return;
    }
    p._mvForceReplay = true;
    if (p.scene_id) {
      const key=String(p.scene_id);
      pendingFigureByScene[key]=p;
      replayQueuedSceneFigure(key,p);
    } else if (window.MatterVisViewUpdates && typeof window.MatterVisViewUpdates.submit === "function") {
      window.MatterVisViewUpdates.submit(p);
    } else {
      applyFigurePush(p.figure.data||[], p.figure.layout||{});
    }
  }
  function markActive() {
    gestureGeneration += 1;
    if (settleTimer) { clearTimeout(settleTimer); settleTimer = null; }
    if (!interactionActive) {
      interactionActive = true;
      interactionSettled = new Promise(function(resolve){endInteraction=resolve;});
      setInteraction(true);
    }
  }
  function markInactiveSoon() {
    const generation = gestureGeneration;
    if (settleTimer) clearTimeout(settleTimer);
    settleTimer = setTimeout(function () {
      settleTimer = null;
      if (generation !== gestureGeneration) return;
      if (interactionActive) { interactionActive = false; setInteraction(false); flushPendingFigurePush(); }
    }, INTERACTION_SETTLE_MS);
  }
  function inGraph(target) { return !!(target && target.closest && target.closest("#crystal-graph")); }

  function sceneCatalogEntries() {
    var root = document.getElementById("scene-tabs");
    if (!root || typeof root.querySelectorAll !== "function") return null;
    var nodes = root.querySelectorAll("[id^='scene-tab-']");
    var entries = [];
    for (var index = 0; index < nodes.length; index += 1) {
      var tab = nodes[index];
      if (!tab || !tab.id || tab.id === "scene-tabs") continue;
      if (tab.id.indexOf("scene-tab-close-") === 0 || tab.id.indexOf("scene-tab-label-") === 0) continue;
      if (tab.id.indexOf("scene-tab-") !== 0) continue;
      var label = renderedProjectionLabel(tab);
      entries.push({id: tab.id.slice("scene-tab-".length), label: label});
    }
    return entries;
  }

  function sceneCatalogDomDiffers(scenes) {
    var entries = sceneCatalogEntries();
    // A missing tab root is not a catalog change. Treating it as a difference
    // rebuilds the strip before Dash has mounted it.
    if (entries === null) return false;
    var expected = Array.isArray(scenes) ? scenes : [];
    if (entries.length !== expected.length) return true;
    for (var index = 0; index < entries.length; index += 1) {
      var scene = expected[index] || {};
      if (String(entries[index].id) !== String(scene.id || "")) return true;
      if (entries[index].label !== null && String(entries[index].label) !== String(scene.label || "")) return true;
    }
    return false;
  }

  var pendingCommitFocus = null;
  var catalogSceneIds = Object.create(null);
  function rememberCatalogSceneIds(message) {
    var next = Object.create(null);
    var scenes = message && Array.isArray(message.scenes) ? message.scenes : [];
    scenes.forEach(function (scene) {
      if (!scene || scene.id === undefined || scene.id === null || scene.id === "") return;
      next[String(scene.id)] = true;
    });
    // Closed means listed by the previous catalog and absent from this one.
    // A scene no catalog has listed yet (an upload whose frame is parked
    // before its tab exists) is not closed.
    var closed = Object.keys(catalogSceneIds).filter(function (key) { return !next[key]; });
    catalogSceneIds = next;
    return closed;
  }
  /* Scene-keyed records follow the catalog. A closed scene's parked frame,
   * its retry timer, its sequence cursor and its expected render clocks
   * are dropped, and a resync chain for it stops. Reopening the same id
   * starts from its next published frame. */
  const closedSceneEvictors = [];
  function evictClosedScenes(sceneIds) {
    (sceneIds || []).forEach(function (sceneId) {
      const key = String(sceneId);
      if (pendingFigureRetryTimers[key]) {
        clearTimeout(pendingFigureRetryTimers[key]);
        delete pendingFigureRetryTimers[key];
      }
      delete pendingFigureByScene[key];
      delete latestFigureSeqByScene[key];
      delete expectedRenderRevisionByScene[key];
      delete expectedCameraRevisionByScene[key];
      delete expectedSceneGenerationByScene[key];
      if (pendingFigurePush && String(pendingFigurePush.scene_id || "") === key) pendingFigurePush = null;
      closedSceneEvictors.forEach(function (evict) {
        try { evict(key); } catch (_) {}
      });
      if (window.__mvServerCameraByScene) delete window.__mvServerCameraByScene[key];
      if (window.__mvFittedFrames) delete window.__mvFittedFrames[key];
      const updates = window.MatterVisViewUpdates;
      if (updates && typeof updates.forget === "function") updates.forget(key);
      const cameraQueue = window.__mvCameraCommitQueue;
      if (cameraQueue && typeof cameraQueue.forget === "function") cameraQueue.forget(key);
      const owner = window.MatterVisSceneResync;
      if (owner && typeof owner.forget === "function") owner.forget(key);
    });
  }
  function applyPendingCommitFocus() {
    var pending = pendingCommitFocus;
    if (!pending || !pending.result_scene_id) return null;
    if (!catalogSceneIds[pending.result_scene_id]) return null;
    pendingCommitFocus = null;
    var nextId = pending.result_scene_id;
    if (typeof window.MatterVisSelectScene === "function") window.MatterVisSelectScene(nextId);
    if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
      window.dash_clientside.set_props("scene-tabs", {value: nextId});
    }
    if (typeof flushQueuedSceneFigure === "function") flushQueuedSceneFigure(nextId);
    window.__mvLastCommitFocus = pending;
    return nextId;
  }
  function noteCommitFocus(payload) {
    // The committing page receives this typed payload. A catalog with
    // focus:false must not move every other open page onto the result.
    // Selection waits until that catalog lists result_scene_id.
    if (!payload || typeof payload !== "object" || !payload.result_scene_id) {
      pendingCommitFocus = null;
      return null;
    }
    pendingCommitFocus = {
      operation: String(payload.operation || ""),
      source_scene_id: String(payload.source_scene_id || ""),
      result_scene_id: String(payload.result_scene_id),
      revision: payload.revision,
      generation: payload.generation,
    };
    return applyPendingCommitFocus();
  }
  window.MatterVisNoteCommitFocus = noteCommitFocus;

  function claimOwnDuplicatedScene(message) {
    // Catalog publication uses focus:false so other open pages keep their
    // tab. The page that clicked Duplicate still has to land on the new
    // scene; otherwise the copy's figure stays parked and the canvas title
    // remains the source scene.
    if (!window.__mvOwnSceneFocus) return;
    var nextId = message && message.active_id;
    if (nextId === null || nextId === undefined || nextId === "") return;
    window.__mvOwnSceneFocus = false;
    var selected = "";
    try { selected = String(currentSceneId() || ""); } catch (_) { selected = ""; }
    if (String(nextId) === selected) return;
    nextId = String(nextId);
    if (typeof window.MatterVisSelectScene === "function") window.MatterVisSelectScene(nextId);
    if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
      window.dash_clientside.set_props("scene-tabs", {value: nextId});
    }
    if (typeof flushQueuedSceneFigure === "function") {
      flushQueuedSceneFigure(nextId);
      [0, 50, 250].forEach(function (delay) {
        setTimeout(function () { flushQueuedSceneFigure(nextId); }, delay);
      });
    }
  }

  function reconcileSceneCatalog(message) {
    try {
      if (!message || typeof message !== "object" || !Array.isArray(message.scenes)) return;
      var seq = Number(message.scene_catalog_seq || 0);
      if (!Number.isFinite(seq)) seq = 0;
      var applied = window.__mvSceneCatalogApplied || {seq: -1, focus: false};
      if (seq < Number(applied.seq)) return;
      var sameSeq = seq === Number(applied.seq);
      // One catalog sequence is applied once. Repeating it because the DOM
      // parser still disagrees rebuilds the tabs, and that rebuild bumps the
      // server version and delivers the same sequence again.
      if (sameSeq && !(message.focus && !applied.focus)) return;
      rememberSceneCatalog(message);
      evictClosedScenes(rememberCatalogSceneIds(message));
      var domDiffers = sceneCatalogDomDiffers(message.scenes);
      var selected = "";
      try { selected = String(currentSceneId() || ""); } catch (_) { selected = ""; }
      var focusSwitch = !!message.focus && String(message.active_id || "") !== selected;
      window.__mvSceneCatalogApplied = {
        seq: seq,
        focus: !!message.focus || (sameSeq && !!applied.focus),
      };
      claimOwnDuplicatedScene(message);
      applyPendingCommitFocus();
      var shownId = "";
      try { shownId = String(currentSceneId() || ""); } catch (_) { shownId = ""; }
      if (!shownId && message.active_id) shownId = String(message.active_id);
      if (shownId) noteLoadedScene(shownId);
      if (!domDiffers && !focusSwitch) return;
      setDashStore("scene-event-store", {
        seq: Date.now(),
        source: "scene_catalog",
        catalog_seq: seq,
        focus: !!message.focus,
        active_id: message.active_id || null,
        version: message.version,
      });
    } catch (_) {}
  }
  window.MatterVisReconcileSceneCatalog = reconcileSceneCatalog;

  // ── Right-click menu (right_click_menu.js) ─────────────────────
  let lastHovered = null, lastClient = {x:0,y:0};
  // Keep additive/toggle picks isolated per scene.  A single browser-global
  // list leaked selections from the previous tab into the next tab because
  // the Dash store is only updated after the click callback returns.
  const persistentTargetsByScene = Object.create(null);
  const pendingSelectionKeysByScene = Object.create(null);
  const selectionGestureTsByScene = Object.create(null);
  closedSceneEvictors.push(function (key) {
    delete persistentTargetsByScene[key];
    delete pendingSelectionKeysByScene[key];
    delete selectionGestureTsByScene[key];
  });
  function selectionKey(targets) {return (targets||[]).map(t=>t.kind+":"+t.id).sort().join("\n");}
  // Target IDs are local to one target revision. A trajectory can reuse
  // atom:source:0 for a different atom in the same scene. Use the server's
  // existing ordered clocks for both incoming plots and outgoing picks.
  function selectionClock(sceneId, gd, fromPlot = false) {
    const meta = gd && gd.layout && gd.layout.meta || {};
    const render = meta.mattervis_render || {};
    if (render.scene_id && String(render.scene_id) !== String(sceneId)) return null;
    const previous = selectionGestureTsByScene[sceneSelectionKey(sceneId)];
    const number = value => value != null && value !== "" && Number.isSafeInteger(Number(value))
      ? Number(value) : undefined;
    const epoch = String(render.server_started_at || "");
    const generation = number(render.scene_generation);
    const revision = number(meta.target_revision);
    // server_started_at is a fixed-width ISO timestamp. A partial plot
    // must not discard a known gesture or revive a superseded selection.
    if (previous) {
      if (epoch < previous.epoch) return null;
      if (epoch === previous.epoch) {
        if (previous.generation != null && !(generation >= previous.generation)) return null;
        if (generation === previous.generation) {
          if (previous.revision != null && !(revision >= previous.revision)) return null;
          if (revision === previous.revision) return previous;
        }
      }
    }
    // Plotly can replace layout metadata before afterplot reconciles
    // target IDs. Never send the old selection with the new revision.
    if (previous && !fromPlot) return null;
    return {epoch, generation, revision, ts: 0};
  }
  function synchronizeSelection(targets, persist, mode) {
    const sceneId=currentSceneId(),key=sceneSelectionKey(sceneId);
    const clock=selectionClock(sceneId, graphDiv());
    if (!clock) return false;
    persistentTargetsByScene[key]=(targets||[]).slice();
    if(persist) {
      selectionAttemptToken+=1;
      clock.ts=Math.max(Date.now(), clock.ts+1);
      selectionGestureTsByScene[key]=clock;
      pendingSelectionKeysByScene[key]=selectionKey(targets);
      setDashStore("scene-selection-store",{scene_id:sceneId,targets:targets,mode:mode||"replace",
        target_revision:clock.revision,ts:clock.ts});
    }
    window.dispatchEvent(new CustomEvent("mattervis-selection",{detail:{sceneId:sceneId,targets:(targets||[]).slice()}}));
    return true;
  }
  function invalidateSemanticHover() {
    lastHovered = null;
    lastClient = {x:0, y:0};
    // Plotly can retain a recycled payload on the graph node after a full
    // frame replacement. Clear it with the browser-local cache so a later
    // contextmenu cannot revive an object from the previous scene.
    const gd = graphDiv();
    if (gd) {
      gd._hoverdata = null;
      const canvas = gd.querySelector && gd.querySelector(".mv-focus-canvas");
      if (canvas) canvas.remove();
      if (window.MatterVisScenePicking) window.MatterVisScenePicking.invalidate(gd);
    }
    const tip = document.getElementById("mv-atom-tip");
    if (tip) tip.hidden = true;
    const inspector = document.getElementById("mv-hover-inspector");
    if (inspector) inspector.remove();
    requestAnimationFrame(function(){
      const live=graphDiv();
      if(live && window.MatterVisScenePicking) window.MatterVisScenePicking.paint(live,persistentTargetsForScene(currentSceneId()),null);
    });
  }
  // Plotly's render gate calls this after a scene/tab replacement. Keeping it
  // public also lets tab intent and camera controls invalidate the hover cache
  // at their handoff boundaries without duplicating DOM cleanup.
  window.MatterVisInvalidateSemanticHover = invalidateSemanticHover;
  function sceneSelectionKey(sceneId) {
    return sceneId === null || sceneId === undefined || sceneId === "" ? "__default__" : String(sceneId);
  }
  function persistentTargetsForScene(sceneId) {
    const key = sceneSelectionKey(sceneId);
    if (!Array.isArray(persistentTargetsByScene[key])) persistentTargetsByScene[key] = [];
    return persistentTargetsByScene[key];
  }
  function prunePersistentTargets() {
    const live = Object.create(null);
    let foundTab = false;
    document.querySelectorAll("#scene-tabs [id^='scene-tab-']").forEach(function (tab) {
      const id = sceneIdFromTabNode(tab);
      if (id) { live[String(id)] = true; foundTab = true; }
    });
    // During the initial Dash paint there may be no tab nodes yet.  Do not
    // discard valid scene state in that transient gap; prune only after at
    // least one real tab is present (including after a tab is removed).
    if (!foundTab) return;
    Object.keys(persistentTargetsByScene).forEach(function (key) {
      if (key !== "__default__" && !live[key]) delete persistentTargetsByScene[key];
    });
  }
  function targetFromPoint(point) {
    if (!point || typeof point !== "object") return null;
    const payload = decodeCustomdata(point.customdata);
    if (payload) return payload;
    const trace = point.data || point.fullData || {};
    const meta = trace.meta && typeof trace.meta === "object" ? trace.meta : {};
    const role = String(meta.mv_role || meta.kind || "").toLowerCase();
    const pointNumber = Number(point.pointNumber !== undefined ? point.pointNumber : point.pointIndex);
    if (role === "geometry_entity" || role === "geometry_entity_edge") {
      const geometryId = meta.geometry_id || meta.id;
      if (!geometryId) return null;
      const subentity = faceIdAt(meta, point);
      // BFDH is rendered through the generic depth-tested geometry path, but
      // each face has its own semantic facet ID. Preserve that identity so a
      // click on a morphology face can drive facet selection/style overrides
      // instead of collapsing to the parent mesh entity.
      if (String(meta.source || "") === "bfdh_morphology" && subentity) {
        return {kind:"facet", id:String(subentity), parent_id:"morphology:bfdh-morphology", subentity_id:String(subentity)};
      }
      return {kind:"geometry", id:String(geometryId), geometry_id:String(geometryId), subentity_id:subentity, face_id:subentity};
    }
    if (role === "polyhedron" || meta.spec_id) {
      const subentity = faceIdAt(meta, point);
      const id = subentity || meta.instance_id;
      if (!id) return null;
      return Object.assign({kind:"polyhedron", id:String(id), spec_id:meta.spec_id||null, subentity_id:subentity}, (meta.instance_targets||{})[id]||{});
    }
    if (role === "facet" || role === "morphology") {
      const facetIds = Array.isArray(meta.facet_ids) ? meta.facet_ids : [];
      const ordinal = meshFaceOrdinal(point);
      const id = ordinal >= 0 && ordinal < facetIds.length && facetIds[ordinal]
        ? facetIds[ordinal] : (meta.geometry_id || "facet:bfdh-morphology");
      return {kind:"facet", id:String(id), parent_id:"morphology:bfdh-morphology"};
    }
    return null;
  }
  function clearSelectionOutline() {
    const gd = graphDiv();
    if (!gd || !Array.isArray(gd.data)) return;
    const indices = [];
    gd.data.forEach(function (trace, index) {
      const meta = trace && trace.meta || {};
      const role = String(meta.mv_role || meta.kind || "").toLowerCase();
      const name = String(trace && trace.name || "").toLowerCase();
      const x = Array.isArray(trace && trace.x) ? trace.x : [];
      if ((role === "selection" || name === "selection-outline")
          && trace.visible !== false && x.length > 0) {
        indices.push(index);
      }
    });
    if (!indices.length) return;
    if (window.Plotly && typeof window.Plotly.restyle === "function") {
      try {
        window.Plotly.restyle(gd, {visible: false}, indices);
        return;
      } catch (_) {}
    }
    indices.forEach(function (index) {
      if (gd.data[index]) gd.data[index].visible = false;
    });
  }
  function publishSemanticSelection(target, mode) {
    if (!target && mode !== "clear") return false;
    const nextMode = mode || "replace";
    const sceneId = currentSceneId();
    const gd = graphDiv();
    if (!selectionClock(sceneId, gd)) return false;
    let targets = persistentTargetsForScene(sceneId).slice();
    if (nextMode === "clear") {
      targets = [];
      clearSelectionOutline();
    } else if (nextMode === "add") {
      const exists = targets.some(function(item){return item.kind===target.kind&&item.id===target.id;});
      if (!exists) targets.push(target);
    } else if (nextMode === "toggle") {
      const found = targets.findIndex(function(item){return item.kind===target.kind&&item.id===target.id;});
      if (found >= 0) targets.splice(found, 1); else targets.push(target);
    } else targets = [].concat(target);
    if (!synchronizeSelection(targets, true, nextMode)) return false;
    if (gd && window.MatterVisScenePicking) window.MatterVisScenePicking.paint(gd, targets, lastHovered);
    return true;
  }
  window.MatterVisSemantic = {
    targetFromPoint: targetFromPoint,
    select: publishSemanticSelection,
    selected: function () {
      // The graph may still paint the previous tab during a handoff.
      return persistentTargetsForScene(currentSceneId()).slice();
    },
    sceneId: currentSceneId,
    graph: graphDiv,
  };
  // The pointer controller calls this on a double-click and ignores the
  // return value. A disorder PART is the tighter parent. No parent leaves
  // the first press selected.
  window.MatterVisDoubleClick = {
    promote: function (payload) {
      const picking = window.MatterVisScenePicking;
      const semantic = window.MatterVisSemantic;
      if (!picking || typeof picking.promotionTarget !== "function") return;
      if (!semantic || typeof semantic.select !== "function") return;
      const previous = payload && payload.previous;
      const remembered = Array.isArray(previous) && previous.length === 1 ? previous[0] : null;
      const hit = payload && payload.target;
      const source = (remembered && (remembered.kind === "atom" || remembered.kind === "bond"))
        ? remembered
        : (hit && (hit.kind === "atom" || hit.kind === "bond") ? hit : null);
      if (!source) return;
      const gd = typeof semantic.graph === "function" ? semantic.graph() : null;
      const indexed = gd && typeof picking.index === "function" ? picking.index(gd) : null;
      const parent = picking.promotionTarget(source, indexed);
      if (!parent) return;
      semantic.select(parent, "replace");
    },
  };
  function hoverIsCurrent() {
    if (!lastHovered) return false;
    const scene = currentSceneId();
    if (lastHovered.scene_id && scene && String(lastHovered.scene_id) !== String(scene)) return false;
    const gd = graphDiv();
    const generation = gd ? Number(gd.__mvGraphGeneration || 0) : 0;
    if (lastHovered.graph_generation !== undefined && Number(lastHovered.graph_generation) !== generation) return false;
    return true;
  }
  function noteHover(raw) {
    if (!raw) { lastHovered = null; return; }
    const gd = graphDiv();
    lastHovered = Object.assign({}, raw, {
      scene_id: currentSceneId() || "",
      graph_generation: gd ? Number(gd.__mvGraphGeneration || 0) : 0,
    });
  }
  function pushTarget(payload) {
    const gd=graphDiv(),meta=gd && gd.layout && gd.layout.meta || {};
    payload=Object.assign({target_revision:meta.target_revision},payload);
    if (setDashStore("rightclick-target", payload)) return;
    const input = document.getElementById("rightclick-target-fallback");
    if (input) { input.value = JSON.stringify(payload); input.dispatchEvent(new Event("input",{bubbles:true})); }
  }
  function hoverInspector(target, event) {
    let inspector = document.getElementById("mv-hover-inspector");
    if (!target) {
      if (inspector) inspector.remove();
      return;
    }
    // Atoms already have a coordinate tooltip.  Avoid painting a second
    // semantic label over it when Plotly also reports an atom hover.
    if (target.kind === "atom") {
      const tip = document.getElementById("mv-atom-tip");
      if (tip && !tip.hidden) {
        if (inspector) inspector.remove();
        return;
      }
    }
    if (!inspector) {
      inspector = document.createElement("div");
      inspector.id = "mv-hover-inspector";
      inspector.className = "mv-hover-inspector";
      inspector.setAttribute("role", "status");
      document.body.appendChild(inspector);
    }
    const label = target.label || target.fragment_label || target.spec_id ||
      target.geometry_id || target.id || "";
    inspector.textContent = String(target.kind || "target") + (label ? " · " + label : "") +
      (target.element ? " ("+target.element+")" : "") +
      (target.part ? " · part "+target.part : "") +
      (target.miller ? " · ("+target.miller.join(",")+")" : "") +
      (target.image_shift ? " · image "+target.image_shift : "");
    const x = event && event.clientX !== undefined ? event.clientX : (event && event.x) || lastClient.x;
    const y = event && event.clientY !== undefined ? event.clientY : (event && event.y) || lastClient.y;
    inspector.style.left = (Number(x) + 10) + "px";
    inspector.style.top = (Number(y) + 10) + "px";
  }
  let selectionAttemptToken=0;
  function currentSceneGeneration(){
    const gd=graphDiv();
    const render=renderMetadataFromLayout(gd && gd.layout);
    if(!render || render.scene_generation===undefined || render.scene_generation===null || render.scene_generation==="") return "";
    return String(render.scene_generation);
  }
  function selectionAttemptCurrent(token, scene, generation){
    if(token!==selectionAttemptToken) return false;
    if(String(scene||"")!==String(currentSceneId()||"")) return false;
    if(String(generation||"")!==currentSceneGeneration()) return false;
    return true;
  }
  function selectionStillCurrent(checkAttempt = true) {
    const token=selectionAttemptToken, scene=currentSceneId();
    const owner=selectionClock(scene, graphDiv());
    return function () {
      if (!owner || scene!==currentSceneId() || (checkAttempt && token!==selectionAttemptToken)) return false;
      const live=selectionClock(scene, graphDiv());
      return live && owner.epoch===live.epoch && owner.generation===live.generation && owner.revision===live.revision;
    };
  }
  window.MatterVisSelectionFence={
    current: selectionAttemptCurrent,
    sceneGeneration: currentSceneGeneration,
    bump: function(){ selectionAttemptToken+=1; return selectionAttemptToken; },
  };
  function bindRightClick() {
    const container = document.getElementById("crystal-graph");
    const inner = container && container.querySelector(".js-plotly-plot");
    if (!container || !inner || !window.MatterVisScenePicking) return;
    function paint() {
      const gd=graphDiv();
      if (!gd) return;
      clearSelectionOutline();
      window.MatterVisScenePicking.paint(gd,persistentTargetsForScene(currentSceneId()),lastHovered);
    }
    // A Dash remount may replace only the inner graph. Rebind its lifecycle
    // listener while retaining exactly one container pointer controller.
    if (!inner.__mvSemanticBound && typeof inner.on === "function") {
      inner.__mvSemanticBound=true;
      inner.on("plotly_afterplot",function(){
        window.MatterVisScenePicking.invalidate(inner);
        const meta=(inner.layout||{}).meta||{};
        const authoritative=meta.mv_selection;
        const sceneId=currentSceneId();
        const key=sceneSelectionKey(sceneId);
        const clock=selectionClock(sceneId, inner, true);
        if(inner!==graphDiv() || !clock) return;
        if(Array.isArray(authoritative)) {
          // A new source frame can clear the selection without a click.
          const previous=selectionGestureTsByScene[key];
          const changed=previous && previous!==clock;
          if(changed) {
            delete pendingSelectionKeysByScene[key];
            selectionAttemptToken+=1;
          }
          selectionGestureTsByScene[key]=clock;
          const pending=pendingSelectionKeysByScene[key];
          const authoritativeKey=selectionKey(authoritative);
          const clientKey=selectionKey(persistentTargetsForScene(sceneId));
          const frameTs=Number(meta.selection_gesture_ts);
          const clientTs=clock.ts;
          const frameKnown=Number.isFinite(frameTs) && frameTs>0;
          // A frame built before this gesture must not replace it. Matching
          // pending keys still confirm the pick. Adopting records the frame
          // clock rather than a new local timestamp.
          const stale=clientTs>0 && (!frameKnown || frameTs<clientTs) && authoritativeKey!==clientKey;
          if(!stale && (pending===undefined || pending===authoritativeKey)) {
            delete pendingSelectionKeysByScene[key];
            if(changed || authoritativeKey!==clientKey) synchronizeSelection(authoritative,false);
            if(frameKnown && frameTs>=clientTs) clock.ts=frameTs;
          }
        }
        lastHovered=null;hoverInspector(null);paint();
      });
      inner.on("plotly_relayout",function(){invalidateSemanticHover();paint();});
    }
    if (container.dataset.rcmBound === "1") return;
    container.dataset.rcmBound="1";
    let down=null,secondary=null,pendingContext=false,frame=null,lastCycle=null,cycle=0,ignoreClick=false,lastPrimary=null;
    // Pointer events keep detail at 0 (Pointer Events: detail SHOULD be 0).
    // The platform click count arrives on the mousedown that follows
    // pointerdown and precedes pointerup. When that mouse event has not
    // been dispatched yet, the same stationary window is the fallback.
    // 500 ms and 4 px are the common platform defaults and the click slop
    // already used to separate a click from a drag. #343 installs
    // MatterVisDoubleClick.promote on this gesture.
    const DOUBLE_CLICK_MS=500;
    const DOUBLE_CLICK_SLOP_PX=4;
    function ignored(e) {return e.target && e.target.closest && e.target.closest(".mv-canvas-toolbar,.modebar,.rightclick-menu,.mv-appearance");}
    function resolve(e,cycling) {
      const gd=graphDiv();
      const hits=gd ? window.MatterVisScenePicking.hits(gd,e.clientX,e.clientY) || [] : [];
      if (!lastCycle || Math.hypot(e.clientX-lastCycle.x,e.clientY-lastCycle.y)>4) cycle=0;
      else if (cycling && hits.length) cycle=(cycle+1)%hits.length;
      lastCycle={x:e.clientX,y:e.clientY};
      return hits[cycle%Math.max(1,hits.length)] || null;
    }
    container.addEventListener("pointermove",function(e){
      if(ignored(e)) return;
      lastClient={x:e.clientX,y:e.clientY};
      if(e.buttons){
        if(down && Math.hypot(e.clientX-down.x,e.clientY-down.y)>4) down.moved=true;
        if(secondary && Math.hypot(e.clientX-secondary.x,e.clientY-secondary.y)>4) secondary.moved=true;
        invalidateSemanticHover();return;
      }
      if(frame) cancelAnimationFrame(frame);
      const scene=currentSceneId(),gd=graphDiv(),generation=gd && gd.__mvGraphGeneration;
      frame=requestAnimationFrame(function(){
        frame=null;
        if(scene!==currentSceneId() || gd!==graphDiv() || generation!==gd.__mvGraphGeneration) return;
        const target=resolve(e,false);noteHover(target);
        hoverInspector(target,e);paint();
      });
    },{passive:true});
    container.addEventListener("pointerleave",function(){
      if(frame) cancelAnimationFrame(frame);frame=null;
      invalidateSemanticHover();paint();
    });
    container.addEventListener("pointerdown",function(e){
      if(ignored(e)) return;
      if(e.button===2){secondary={x:e.clientX,y:e.clientY,scene:currentSceneId(),moved:false};pendingContext=false;return;}
      secondary=null;pendingContext=false;
      if(e.button!==0) return;
      const scene=currentSceneId();
      // Pointer events do not carry the click count. A second press that is
      // still inside the fallback window must not cancel the first attempt
      // before mousedown reports the platform click count.
      const predicted=plainPrimary(e) && nearLastPrimary(e, scene);
      if(!predicted) selectionAttemptToken+=1;
      down={x:e.clientX,y:e.clientY,scene:scene,generation:currentSceneGeneration(),attempt:selectionAttemptToken,moved:false,mouseDetail:0,predicted:predicted};
    },{passive:true});
    container.addEventListener("mousedown",function(e){
      if(!down || e.button!==0) return;
      down.mouseDetail=Number(e.detail)||0;
      // Shift, Ctrl, and Alt stay on the add, toggle, and cycle paths.
      if(!plainPrimary(e)) return;
      if(down.mouseDetail>=2 && !down.predicted){
        if(selectionAttemptToken===down.attempt) selectionAttemptToken-=1;
        down.attempt=selectionAttemptToken;
        down.predicted=true;
      } else if(down.predicted && down.mouseDetail===1){
        selectionAttemptToken+=1;
        down.attempt=selectionAttemptToken;
        down.predicted=false;
      }
    },true);
    function publishWhenGutterReady(target, mode) {
      const opening = mode !== "clear" && !!target;
      const dock = window.MatterVisSelectionDock;
      const moving = !!(dock && typeof dock.willChange === "function" && dock.willChange(opening));
      // A hit paints against the viewport the pointer sampled. The open
      // transition still refits the canvas, then re-projects that same
      // selection. It does not delay the first paint, and it does not
      // hit-test again: the content box shifts under the original pixel.
      // A clear still waits for a real close so the next pick samples the
      // settled viewport. The plotly selection traces drop immediately.
      if (!target || mode === "clear") {
        clearSelectionOutline();
        const current = selectionStillCurrent();
        const finish = function () { if (current()) publishSemanticSelection(null, "clear"); };
        if (!moving || !dock || typeof dock.afterGutter !== "function") { finish(); return; }
        dock.afterGutter(false, finish);
        return;
      }
      publishSemanticSelection(target, mode);
      if (!moving || !dock || typeof dock.afterGutter !== "function") return;
      const scene = currentSceneId();
      const generation = currentSceneGeneration();
      dock.afterGutter(true, function () {
        if (String(scene || "") !== String(currentSceneId() || "")) return;
        if (String(generation || "") !== currentSceneGeneration()) return;
        const gd = graphDiv();
        if (!gd || !window.MatterVisScenePicking) return;
        window.MatterVisScenePicking.invalidate(gd);
        window.MatterVisScenePicking.paint(gd, persistentTargetsForScene(scene), null);
      });
    }
    function plainPrimary(e){
      return (e.button===0 || e.button===undefined) && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey;
    }
    function nearLastPrimary(e, scene){
      const prior=lastPrimary;
      if(!prior) return false;
      if(String(prior.scene||"")!==String(scene||"")) return false;
      if(Date.now()-prior.t>DOUBLE_CLICK_MS) return false;
      return Math.hypot(e.clientX-prior.x, e.clientY-prior.y)<=DOUBLE_CLICK_SLOP_PX;
    }
    function isDoubleClick(e, gesture){
      // mouseDetail is the mousedown click count. PointerEvent.detail is
      // not a click count and is ignored. A count of 1 is a new click even
      // inside the fallback window. A missing count uses that window.
      if(!plainPrimary(e)) return false;
      const mouseDetail=gesture && Number(gesture.mouseDetail)||0;
      if(mouseDetail>=2) return true;
      if(mouseDetail===1) return false;
      return !!(gesture && gesture.predicted);
    }
    function offerDoubleClick(e, gesture, target) {
      // The second press is the gesture, not a replace-mode miss. #343
      // installs MatterVisDoubleClick.promote and publishes a molecule or
      // disorder PART through MatterVisSemantic.select. The return value
      // is ignored: this path never clears or replaces after the hook.
      const scene = gesture && gesture.scene !== undefined && gesture.scene !== null ? gesture.scene : currentSceneId();
      const hook = window.MatterVisDoubleClick;
      if (!hook || typeof hook.promote !== "function") return;
      try {
        hook.promote({
          clientX: e.clientX,
          clientY: e.clientY,
          scene: scene,
          generation: gesture && gesture.generation,
          target: target || null,
          previous: persistentTargetsForScene(scene).slice(),
        });
      } catch (err) { /* a promotion failure must not clear the first press */ }
    }
    function select(e, gesture){
      const mode=e.ctrlKey||e.metaKey?"toggle":e.shiftKey?"add":"replace";
      // A platform double-click is one gesture. Returning here skips both
      // replace-mode publication and the in-flight-relayout resample, so a
      // miss cannot clear the first press against the shifted content box.
      if(isDoubleClick(e, gesture) && mode==="replace"){
        offerDoubleClick(e, gesture, resolve(e, false));
        return;
      }
      const started=Date.now();
      // A selection edit rebuilds the figure. While that frame is still
      // landing, the same pixel can miss and must not wipe the set. The
      // bound waits out that in-progress frame; it is not the caller's
      // settle timeout. The wait belongs to the scene and generation
      // captured with the pointer. A newer pointer, a scene change, or a
      // new scene generation cancels it. The graph generation that ticks
      // while the frame settles does not.
      const FRAME_SETTLE_MS=15000;
      if(!gesture || !gesture.attempt) selectionAttemptToken+=1;
      const token=gesture && gesture.attempt ? gesture.attempt : selectionAttemptToken;
      const scene=gesture && gesture.scene!==undefined && gesture.scene!==null ? gesture.scene : currentSceneId();
      const generation=gesture && gesture.generation!==undefined && gesture.generation!==null ? gesture.generation : currentSceneGeneration();
      function apply(target){
        publishWhenGutterReady(target, target?mode:"clear");
      }
      function rendering(){
        const busy=document.getElementById("mv-status-busy");
        if(busy && !busy.classList.contains("is-hidden")) return true;
        const node=document.getElementById("mv-render-status");
        return !!(node && !node.hidden);
      }
      function attempt(){
        if(!selectionAttemptCurrent(token, scene, generation)) return;
        const gd=graphDiv();
        const indexed=gd && window.MatterVisScenePicking && window.MatterVisScenePicking.index
          ? window.MatterVisScenePicking.index(gd) : null;
        const target=resolve(e,!!e.altKey);
        if(target){apply(target);return;}
        const unready=!indexed || !indexed.primitives || !indexed.primitives.length;
        if((unready || rendering()) && Date.now()-started<FRAME_SETTLE_MS){
          requestAnimationFrame(attempt);
          return;
        }
        if(!selectionAttemptCurrent(token, scene, generation)) return;
        // Empty space clears only a plain click. Shift/Ctrl keep the set
        // when the pointer is not on a target. An unready index does not clear.
        // A ready index during a gutter relayout is not empty space yet: the
        // content box is moving under the pixel. Sample once more after it
        // settles. A double-click never reaches this clear.
        const resizeApi=window.MatterVisPanelResize;
        if(!unready && mode==="replace" && resizeApi && typeof resizeApi.busy==="function" && resizeApi.busy() && Date.now()-started<FRAME_SETTLE_MS){
          const pending=typeof resizeApi.whenSceneSized==="function" ? resizeApi.whenSceneSized() : Promise.resolve();
          Promise.resolve(pending).then(function(){
            if(selectionAttemptCurrent(token, scene, generation)) requestAnimationFrame(attempt);
          });
          return;
        }
        if(!unready && mode==="replace") apply(null);
      }
      attempt();
    }
    container.addEventListener("pointerup",function(e){
      if(secondary){const gesture=secondary;secondary=null;if(pendingContext && !gesture.moved && gesture.scene===currentSceneId()) openContext(e);pendingContext=false;return;}
      if(!down) return;
      const gesture=down;down=null;ignoreClick=true;
      setTimeout(function(){ignoreClick=false;},0);
      if(ignored(e) || gesture.moved || Math.hypot(e.clientX-gesture.x,e.clientY-gesture.y)>DOUBLE_CLICK_SLOP_PX ||
          gesture.scene!==currentSceneId()) return;
      // The plot node can be replaced between pointerdown and pointerup.
      // The scene is unchanged, so the click still belongs to this gesture.
      if(plainPrimary(e) && !isDoubleClick(e, gesture))
        lastPrimary={x:e.clientX,y:e.clientY,t:Date.now(),scene:gesture.scene};
      select(e, gesture);
    });
    container.addEventListener("pointercancel",function(){down=null;secondary=null;pendingContext=false;invalidateSemanticHover();paint();});
    container.addEventListener("click",function(e){
      // Keyboard/assistive synthetic clicks have no pointerup. Ordinary
      // mouse clicks have already been handled by the pointer controller.
      if(!ignoreClick && e.detail===0 && !ignored(e)) select(e);
    });
    function openContext(e, allowRetry) {
      const busy=document.getElementById("mv-status-busy");
      const status=document.getElementById("mv-render-status");
      const rendering=(busy && !busy.classList.contains("is-hidden")) || (status && !status.hidden);
      const target=resolve(e,!!e.altKey);
      if(!target && rendering && allowRetry!==false){
        requestAnimationFrame(function(){ openContext(e, false); });
        return;
      }
      pushTarget({kind:target?target.kind:"_global",payload:target,scene_id:currentSceneId(),x:e.clientX,y:e.clientY,ts:Date.now()});
      if(target) publishWhenGutterReady(target,"replace");
    }
    container.addEventListener("contextmenu",function(e){
      if(ignored(e)) return;
      e.preventDefault();
      // Chromium may fire contextmenu on right-button down. Wait for release
      // so a pan cannot publish an accidental pick or open a menu mid-drag.
      if(secondary){pendingContext=true;return;}
      openContext(e);
    });
    document.addEventListener("click",function(e){
      const menu=document.getElementById("rightclick-menu");
      if(menu && !menu.classList.contains("rightclick-menu--hidden") && !menu.contains(e.target)) pushTarget({kind:"_close",ts:Date.now()});
    },true);
  }

  // ── Keyboard shortcuts (keyboard_shortcuts.js) ──────────────────
  function pushAction(action, extra) {
    if (lastHovered && !hoverIsCurrent()) lastHovered = null;
    const sceneId = currentSceneId();
    return setDashStore("rightclick-target", Object.assign(
      {kind:lastHovered?lastHovered.kind:"_global", payload:lastHovered, action:action, scene_id:sceneId, ts:Date.now()},
      extra||{}
    ));
  }
  window.MatterVisShortcuts = { pushAction: pushAction, isTypingTarget: isTypingTarget, hoverIsCurrent: hoverIsCurrent };
  function isTypingTarget(el) {
    if (!el) return false;
    const tag = (el.tagName||"").toLowerCase();
    return tag==="input"||tag==="textarea"||tag==="select"||el.isContentEditable;
  }
  function toggleHelp(force) {
    const help = document.getElementById("kbd-help");
    if (!help) return;
    if (force===true||(force===undefined&&help.classList.contains("kbd-help--hidden"))) help.classList.remove("kbd-help--hidden");
    else help.classList.add("kbd-help--hidden");
  }
  document.addEventListener("keydown", function (e) {
    if (isTypingTarget(e.target)) return;
    const key = e.key;
    if ((e.ctrlKey||e.metaKey) && !e.altKey) {
      if (key.toLowerCase()==="a") { pushAction("select_all"); e.preventDefault(); return; }
      if (key.toLowerCase()==="i") { pushAction("select_invert"); e.preventDefault(); return; }
      return;
    }
    if (e.altKey) return;
    if (key==="?"||(e.shiftKey&&key==="/")) { e.preventDefault(); toggleHelp(); return; }
    if (key==="Escape") {
      toggleHelp(false);
      // Drop the outline now. The server clear waits until the dock column
      // has been given back and that width/height relayout has settled.
      // Publishing the clear first lets the next pick sample a viewport
      // the close is about to move.
      clearSelectionOutline();
      const current = selectionStillCurrent();
      const finishClear = function () {
        if (!current() || !publishSemanticSelection(null, "clear")) return;
        if (typeof window.MatterVisInvalidateSemanticHover === "function") {
          window.MatterVisInvalidateSemanticHover();
        }
        pushAction("select_clear");
      };
      const dock = window.MatterVisSelectionDock;
      if (dock && typeof dock.afterGutter === "function") dock.afterGutter(false, finishClear);
      else finishClear();
      return;
    }
    const map = {r:"supercell_2x", R:"supercell_clear", g:"grow_bonds", G:"grow_radius", h:"hide", c:"colour_picker", p:"promote_to_group", a:"select_add", m:"select_fragment", e:"select_element", f:"selection_focus_camera"};
    const extra = {g:{hops:1}, G:{radius:4.0}};
    const action = map[key];
    if (!action) return;
    if (pushAction(action, extra[key]||{})) e.preventDefault();
  });

  // ── Box selection (box_select.js) ───────────────────────────────
  /* The document/window listeners close over the #crystal-graph wrapper.
   * A replaced wrapper disposes the previous binding before binding the
   * new one, so the detached wrapper is not kept alive by them. */
  let boxSelectBinding = null;
  function bindBoxSelect() {
    const container = document.getElementById("crystal-graph");
    if (!container || container.dataset.boxSelectBound==="1") return;
    if (boxSelectBinding) boxSelectBinding.dispose();
    container.dataset.boxSelectBound = "1";
    const owner = listenerOwner();
    boxSelectBinding = owner;
    const viewportNode = container.querySelector(".js-plotly-plot") || container;
    let start=null, overlay=null;
    function ensureOverlay() {
      if (overlay) return overlay;
      overlay = document.createElement("div");
      overlay.className = "mv-box-select";
      overlay.style.cssText = "position:fixed;border:1px solid #74808c;background:rgba(116,128,140,0.12);pointer-events:none;z-index:9999";
      document.body.appendChild(overlay);
      return overlay;
    }
    function updateOverlay(e) {
      if (!start) return;
      const el = ensureOverlay();
      el.style.left = Math.min(start.clientX,e.clientX)+"px";
      el.style.top = Math.min(start.clientY,e.clientY)+"px";
      el.style.width = Math.abs(e.clientX-start.clientX)+"px";
      el.style.height = Math.abs(e.clientY-start.clientY)+"px";
    }
    function begin(e) {
      if (start || !e.shiftKey || (e.button !== undefined && e.button !== 0)) return;
      if (e.target && e.target.closest && e.target.closest(".mv-canvas-toolbar, .modebar, .mv-appearance")) return;
      // The capture listener starts before the pointer controller stamps its attempt.
      start = {clientX:e.clientX, clientY:e.clientY, current:selectionStillCurrent(false)};
      start.additive = true;
      start.pointerId = e.pointerId;
      updateOverlay(e);
      e.preventDefault(); e.stopPropagation();
    }
    function move(e) {
      if (!start) return;
      updateOverlay(e);
      e.preventDefault();
    }
    function finish(e, cancelled) {
      if (!start) return;
      const liveViewport = container.querySelector(".js-plotly-plot") || viewportNode;
      const gr = liveViewport.getBoundingClientRect();
      const rect = [start.clientX-gr.left, start.clientY-gr.top, e.clientX-gr.left, e.clientY-gr.top];
      if (overlay) { overlay.remove(); overlay = null; }
      const additive = !!start.additive;
      cancelled = cancelled || !start.current();
      start = null;
      if (!cancelled && Math.abs(rect[2]-rect[0])>=4 && Math.abs(rect[3]-rect[1])>=4) {
        const api=window.MatterVisScenePicking,gd=graphDiv(),index=api&&gd&&api.index(gd);
        if(index) {
          const loX=Math.min(rect[0],rect[2])+gr.left,hiX=Math.max(rect[0],rect[2])+gr.left;
          const loY=Math.min(rect[1],rect[3])+gr.top,hiY=Math.max(rect[1],rect[3])+gr.top;
          const targets=additive ? persistentTargetsForScene(currentSceneId()).slice() : [];
          const ids=new Set(targets.map(t=>t.kind+":"+t.id));
          index.primitives.forEach(p=>{
            if(p.type!=="atom" || p.p[0]<loX || p.p[0]>hiX || p.p[1]<loY || p.p[1]>hiY) return;
            const key=p.target.kind+":"+p.target.id;if(!ids.has(key)){targets.push(p.target);ids.add(key);}
          });
          if(synchronizeSelection(targets,true)) api.paint(gd,targets,null);
        }
      } else if(!cancelled) {
        const gd=graphDiv(),api=window.MatterVisScenePicking;
        const targets=api&&gd&&api.hits(gd,e.clientX,e.clientY);
        if(targets&&targets[0]) publishSemanticSelection(targets[0],"add");
      }
      e.preventDefault(); e.stopPropagation();
    }
    function abandon() {
      if (!start) return;
      if (overlay) { overlay.remove(); overlay = null; }
      start = null;
    }
    owner.cleanup = abandon;
    owner.add(container, "mousedown", begin, true);
    owner.add(container, "pointerdown", begin, true);
    owner.add(document, "mousemove", move, true);
    owner.add(document, "pointermove", move, true);
    owner.add(document, "mouseup", function (e) { finish(e, false); }, true);
    owner.add(document, "pointerup", function (e) { finish(e, false); }, true);
    owner.add(document, "pointercancel", function (e) { finish(e, true); }, true);
    owner.add(window, "blur", abandon);
  }

  // ── Disorder hover (disorder_hover.js) ──────────────────────────
  let disorderHoverInstalled = false;
  function bindDisorderHover() {
    if (disorderHoverInstalled) return;
    disorderHoverInstalled = true;
    document.addEventListener("mouseover", function (event) {
      const row = event.target && event.target.closest && event.target.closest(".disorder-row");
      if (!row) return;
      setDashStore("disorder-hover-id", row.dataset.replicaId || null);
    });
    document.addEventListener("click", function (event) {
      const row = event.target && event.target.closest && event.target.closest(".disorder-row");
      if (!row) return;
      document.querySelectorAll(".disorder-row.is-selected").forEach(function (el) {
        el.classList.remove("is-selected");
        el.setAttribute("aria-pressed", "false");
      });
      row.classList.add("is-selected");
      row.setAttribute("aria-pressed", "true");
      setDashStore("disorder-selected-id", row.dataset.replicaId || null);
      setDashStore("disorder-hover-id", row.dataset.replicaId || null);
    });
  }

  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("click", function (event) {
      var button = event.target && event.target.closest && event.target.closest("#scene-new-tab-btn");
      if (!button) return;
      window.__mvOwnSceneFocus = true;
    }, true);
  }

  document.addEventListener("click", function (event) {
    const select = event.target && event.target.closest && event.target.closest(".tab-select");
    if (select) {
      let parsed = null;
      try { parsed = JSON.parse(select.id); } catch (_) { parsed = null; }
      if (parsed && parsed.scene_id && window.dash_clientside && dash_clientside.set_props) {
        // The compact chip is the visible scene selector. Establish the
        // optimistic intent before Dash paints scene-tabs.value so an
        // arriving frame is routed to the new scene instead of the old canvas.
        if (typeof window.MatterVisSelectScene === "function") {
          window.MatterVisSelectScene(parsed.scene_id);
        }
        noteLoadedScene(parsed.scene_id, select);
        dash_clientside.set_props("scene-tabs", {value: parsed.scene_id});
      }
      return;
    }
    const tool = event.target && event.target.closest && event.target.closest("#canvas-view-reset, #canvas-view-fit, #canvas-view-recommend");
    if (!tool) return;
    // Reset restores the stored scene camera; Recommend re-runs the viewpoint scorer.
    const action = tool.id === "canvas-view-fit" ? "fit" : (tool.id === "canvas-view-recommend" ? "recommend" : "reset");
    const plot = document.querySelector("#crystal-graph .js-plotly-plot");
    const canvas = plot && plot.querySelector("canvas");
    const rect = (canvas || plot) && (canvas || plot).getBoundingClientRect ? (canvas || plot).getBoundingClientRect() : null;
    const bar = document.getElementById("mv-status-bar");
    const controls = document.getElementById("canvas-view-fit");
    const limits = [rect ? rect.bottom : 0];
    if (bar && bar.getBoundingClientRect) limits.push(bar.getBoundingClientRect().top);
    if (controls && controls.getBoundingClientRect) limits.push(controls.getBoundingClientRect().top);
    const visibleHeight = rect ? Math.max(1, Math.min.apply(null, limits) - rect.top) : undefined;
    fetch("/api/v2/camera/action", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        action: action,
        scene_id: currentSceneId(),
        width: rect ? rect.width : undefined,
        height: rect ? rect.height : undefined,
        visible_height: visibleHeight,
      }),
    }).catch(function () {});
  });

  function bindSceneTabIntent() {
    const root = document.getElementById("scene-tabs");
    if (!root || root.dataset.mvSceneIntentBound === "1") return;
    root.dataset.mvSceneIntentBound = "1";
    const initialSelection = selectedSceneTabId();
    if (initialSelection) observedSceneTabId = String(initialSelection);
    const selectionObserver = new MutationObserver(function () {
      flushQueuedSceneFigure();
    });
    selectionObserver.observe(root, {
      attributes: true,
      attributeFilter: ["class", "aria-selected"],
      subtree: true,
    });
    root.__mvSceneSelectionObserver = selectionObserver;
    root.addEventListener("pointerdown", function (event) { noteSceneTabIntent(event.target); }, true);
    root.addEventListener("mousedown", function (event) { noteSceneTabIntent(event.target); }, true);
    root.addEventListener("click", function (event) {
      noteSceneTabIntent(event.target);
      const clickedNode = event.target && event.target.closest
        ? event.target.closest("[id^='scene-tab-']")
        : null;
      const clickedSceneId = sceneIdFromTabNode(clickedNode);
      if (clickedSceneId) pendingSceneTabScrollId = String(clickedSceneId);
      scheduleSceneTabScroll(clickedSceneId);
      // A figure can arrive between pointerdown and Dash applying the tab
      // value. It is then parked in ``pendingFigureByScene`` because the old
      // tab is still selected. The click is the handoff barrier for that
      // frame; replay it immediately instead of waiting for an unrelated DOM
      // child-list mutation or a later tab click.
      flushQueuedSceneFigure();
      // Dash applies the selected class/aria-selected attribute in a later
      // mutation turn. Replay after those handoff turns as well; otherwise a
      // frame parked while the old tab was still selected can remain frozen
      // until the next unrelated click.
      [0, 50, 250].forEach(function (delay) {
        setTimeout(flushQueuedSceneFigure, delay);
      });
      // Upload progress is global UI chrome. Once the user deliberately
      // changes scenes, replace it with the selected structure's label so
      // a previous "Loaded:" line does not describe the new tab.
      if (clickedSceneId) noteLoadedScene(clickedSceneId, clickedNode);
    }, true);
    // Dash changes the selected class/aria-selected attribute after the click
    // callback. Observe those changes so keyboard navigation and programmatic
    // uploads get the same scroll-into-view behavior as pointer clicks.
    if (typeof MutationObserver === "function") {
      const observer = new MutationObserver(function () {
        ensureSceneTabTooltips();
        syncSceneTabSelection(true);
      });
      observer.observe(root, {
        attributes: true,
        attributeFilter: ["aria-selected", "class"],
        subtree: true,
      });
    }
  }

  function showBuildMismatch() {
    if (document.getElementById("mv-build-mismatch")) return;
    var node = document.createElement("div");
    node.id = "mv-build-mismatch";
    node.setAttribute("role", "status");
    node.textContent = "This server is still running older code than the files on disk. Restart the server, then reload this page.";
    node.style.cssText = "position:sticky;top:0;z-index:10000;background:#7a1f1f;color:#fff;padding:10px 14px;font:14px/1.4 sans-serif";
    (document.body || document.documentElement).prepend(node);
  }
  function noteBuildIdentity(payload) {
    var build = window.MATTERVIS_BUILD || {};
    var processSha = (payload && payload.build_sha) || build.process;
    var assetSha = (payload && payload.asset_sha) || build.assets;
    if (processSha && assetSha && processSha !== assetSha) showBuildMismatch();
  }


  // ── WS figure fast lane (ws_figure.js) ──────────────────────────
  (function connectWS() {
    function socketCensus() {
      var census = window.__mvCensus = window.__mvCensus || {};
      census.socketsOpened = Number(census.socketsOpened || 0);
      census.socketsOpen = Number(census.socketsOpen || 0);
      census.compassBinds = Number(census.compassBinds || 0);
      return census;
    }
    function startHttpFallback() {
      if (window.__mattervisFigureFallbackActive || !window.fetch) return;
      window.__mattervisFigureFallbackActive = true;
      // A fetch from a stopped poll can outlive a restart. Only the newest
      // chain may schedule its next poll.
      var epoch = window.__mattervisFigureFallbackEpoch =
        Number(window.__mattervisFigureFallbackEpoch || 0) + 1;
      function parkFallbackFigure(payload) {
        if (!payload || typeof payload !== "object" || !payload.figure || !payload.scene_id) return;
        if (isPendingFigure(payload.figure) || !has3DScene(payload.figure)) return;
        /* A parked journal frame still participates in the same sequence and
         * render-revision fences as a WebSocket frame.  Without these fields
         * flushQueuedSceneFigure treats it as stale forever, and a later WS
         * snapshot can overwrite it while Dash is painting the selected tab. */
        const sceneKey = String(payload.scene_id);
        const seq = Number(payload.figure_seq || payload.seq || 0);
        const previous = pendingFigureByScene[sceneKey];
        const previousSeq = Number(previous && (previous.figure_seq || previous.seq) || 0);
        const seenSeq = Number(latestFigureSeqByScene[sceneKey] || 0);
        /* The HTTP cursor is global, but tab handoff fences are per scene.
         * A WS frame for scene A can advance the global cursor before the
         * selected scene B frame is polled; rejecting B on that cursor would
         * strand its newest frame and leave the old canvas visible forever. */
        const highWater = Math.max(seenSeq, previousSeq);
        /* Handoff replay may repeat the current high-water frame after the
         * canvas changes scenes. It must never admit an older sequence. */
        if (seq && (seq < highWater || (seq === highWater && !sceneFrameNeedsReplay(sceneKey)))) return;
        if (seq) {
          latestFigureSeqByScene[sceneKey] = Math.max(seenSeq, seq);
          window.__mattervisFigureLastSeq = Math.max(Number(window.__mattervisFigureLastSeq || 0), seq);
        }
        if (payload.state && typeof payload.state === "object") rememberExpectedRender(payload.state, true);
        if (payload.render_revision !== undefined) rememberExpectedRender(payload, true);
        payload.isCurrent = function () { return isCurrentFigurePush(payload); };
        if (!previous || !previousSeq || (seq && seq >= previousSeq)) {
          pendingFigureByScene[sceneKey] = payload;
          scheduleQueuedSceneFigureRetry(sceneKey, 0);
        }
      }
      function deliverFallbackPayload(payload) {
        if (!payload || typeof payload !== "object") return;
        /* The journal contains complete frames for every scene. During a
         * tab handoff, never submit a non-selected frame through the generic
         * view gate: it can be marked stale against the canvas scene before
         * Dash paints the selected tab. Keep the newest one parked for the
         * normal selection barrier instead. Camera/display patches continue
         * through the typed gate and are scene-scoped there. */
        if (payload.figure && payload.scene_id &&
            String(payload.scene_id) !== String(currentSceneId() || "")) {
          parkFallbackFigure(payload);
          return;
        }
        handleFigurePayload(payload);
      }
      function poll() {
        if (!window.__mattervisFigureFallbackActive) return;
        // This cursor belongs to the HTTP fallback only. It starts at zero
        // and then follows the snapshot head from the response. It does not
        // jump to the WebSocket high-water, which can belong to another scene.
        var since = Number(window.__mattervisFigureFallbackCursor || 0);
        if (!Number.isFinite(since) || since < 0) since = 0;
        window.fetch("/api/v2/view-updates?since=" + encodeURIComponent(since), {credentials:"same-origin"})
          .then(function(response){ return response.ok ? response.json() : null; })
          .then(function(body){
            if (body && body.scene_catalog) reconcileSceneCatalog(body.scene_catalog);
            (body && body.updates || []).forEach(deliverFallbackPayload);
            var cursor = Number(body && body.cursor);
            if (Number.isFinite(cursor) && cursor > since) {
              window.__mattervisFigureFallbackCursor = cursor;
            }
          })
          .catch(function(){})
          .then(function(){
            if (window.__mattervisFigureFallbackActive && window.__mattervisFigureFallbackEpoch === epoch) {
              window.__mattervisFigureFallbackTimer = setTimeout(poll, 1000);
            }
          });
      }
      poll();
    }
    function stopHttpFallback() {
      window.__mattervisFigureFallbackActive = false;
      if (window.__mattervisFigureFallbackTimer) {
        clearTimeout(window.__mattervisFigureFallbackTimer);
        window.__mattervisFigureFallbackTimer = null;
      }
    }
    function handleFigurePayload(p) {
      if (!p || typeof p !== "object") return;
      if (p.type === "scene_catalog") {
        reconcileSceneCatalog(p);
        return;
      }
      var seq = Number(p.figure_seq || p.seq || 0);
      // Figure sequence numbers are global across scenes, while delivery
      // fences are scene-scoped. A frame for scene B can legitimately have a
      // lower sequence than the last frame received for scene A; comparing
      // against only the global cursor drops B's first paint during a tab
      // handoff. Keep the global value for the HTTP journal cursor, but use a
      // per-scene cursor to decide whether this payload is a duplicate.
      const payloadScene = p.scene_id ? String(p.scene_id) : "";
      const sceneSeq = Number(payloadScene && latestFigureSeqByScene[payloadScene] || 0);
      const carriesFigure = !!(p.figure && p.figure.data);
      /* A camera envelope shares the journal counter but it is not a frame.
       * Letting it advance the per-scene cursor hides the earlier geometry
       * figure when the user returns to that tab. Camera staleness is
       * decided by the view submitter. */
      if (carriesFigure && seq && (seq < sceneSeq || (seq === sceneSeq && !sceneFrameNeedsReplay(payloadScene)))) return;
      if (carriesFigure && seq) {
        if (payloadScene) latestFigureSeqByScene[payloadScene] = Math.max(sceneSeq, seq);
        window.__mattervisFigureLastSeq = Math.max(Number(window.__mattervisFigureLastSeq || 0), seq);
      }
      if (p.state&&typeof p.state==="object") rememberExpectedRender(p.state, true);
      if (p.scene_id&&p.render_revision!==undefined) rememberExpectedRender(p, true);
      if (p.type === "view_update" || p.type === "render_error") {
        if (window.MatterVisViewUpdates && typeof window.MatterVisViewUpdates.submit === "function") {
          window.MatterVisViewUpdates.submit(p);
        } else {
          (window.__mv_pending_view_updates = window.__mv_pending_view_updates || []).push(p);
        }
        return;
      }
      if (!p.figure||isPendingFigure(p.figure)||!has3DScene(p.figure)) return;
      // Optimistic tab intent can name the new scene before its sidebar
      // stamp arrives. Painting then lets a click commit the previous
      // scene's widgets. Park the frame until the stamp agrees; a missing
      // stamp is still the first paint.
      var stampAgrees = !p.scene_id || sidebarHasScene(p.scene_id);
      if (!isCurrentFigurePush(p) || !stampAgrees) {
        // A frame can fail the fence even when its scene already matches the
        // optimistic tab intent (for example, the expected revision arrives
        // one turn before the figure). Keep the newest frame by scene for
        // every failed fence, then replay it through the same bounded handoff
        // path. Restricting this to scene-id mismatches silently dropped the
        // duplicate scene's first frame after an upload.
        if (p.scene_id) {
          const sceneKey = String(p.scene_id);
          const previous = pendingFigureByScene[sceneKey];
          const seqValue = Number(p.figure_seq || p.seq || 0);
          const previousSeq = Number(previous && (previous.figure_seq || previous.seq) || 0);
          if (!previous || !previousSeq || (seqValue && seqValue >= previousSeq)) {
            p.isCurrent=function(){return isCurrentFigurePush(p);};
            pendingFigureByScene[String(p.scene_id)] = p;
            scheduleQueuedSceneFigureRetry(sceneKey, 0);
          }
        }
        return;
      }
      clearQueuedSceneFigure(p.scene_id, seq);
      if (interactionActive) { p.isCurrent=function(){return isCurrentFigurePush(p);}; pendingFigurePush=p; return; }
      if (sceneTabIntentId && p.scene_id && String(p.scene_id) === sceneTabIntentId) sceneTabIntentAt = 0;
      // Keep a short settle guard even after a successful typed submit. Dash
      // can repaint its stale figure prop immediately after Plotly.react
      // resolves; retaining this frame lets the settle observer replay it
      // through the same ordering fence instead of losing the canvas handoff.
      if (p.scene_id) {
        const sceneKey = String(p.scene_id);
        p.isCurrent=function(){return isCurrentFigurePush(p);};
        pendingFigureByScene[sceneKey] = p;
        replayQueuedSceneFigure(sceneKey, p);
      } else if (window.MatterVisViewUpdates && typeof window.MatterVisViewUpdates.submit === "function") {
        window.MatterVisViewUpdates.submit(p);
      } else {
        applyFigurePush(p.figure.data||[], p.figure.layout||{});
      }
    }
    // Scene-tab resync lives in the outer module scope; expose the same
    // transport fence so a fetch result cannot bypass per-scene sequencing.
    window.__mvHandleFigurePayload = handleFigurePayload;
    function canUseWebSocket() {
      return window.MATTERVIS_WS_FIGURE !== false && !!window.WebSocket &&
        !window.__mattervisFigureWsDisabled;
    }
    if (!canUseWebSocket()) { startHttpFallback(); return; }
    if (window.__mattervisFigureSocket &&
        (window.__mattervisFigureSocket.readyState === 0 ||
         window.__mattervisFigureSocket.readyState === 1)) return;
    // Dash loads Plotly lazily. Missing it on the asset's first execution
    // must not permanently disable completed-frame delivery.
    if (!window.Plotly) { requestAnimationFrame(connectWS); return; }
    /* Keep the journal poll alive while the WebSocket upgrade is in flight.
     * Werkzeug and a few reverse proxies answer the upgrade URL with a plain
     * HTTP 200; Chromium can leave that socket pending long enough to hide a
     * camera update. A successful open stops the poll before subscribing, so
     * there is still one active delivery path after the handshake. */
    startHttpFallback();
    noteBuildIdentity(null);
    function isCurrentFigurePush(p) {
      if (!p || !p.figure) return false;
      var cur=currentSceneId();
      if (cur&&p.scene_id&&String(p.scene_id)!==cur) return false;
      var currentRevision=currentRenderRevision();
      var pushedRevision=Number(p.render_revision);
      return currentRevision===null || (Number.isFinite(pushedRevision)&&pushedRevision>=currentRevision);
    }
    function has3DScene(fig) {
      const lay = fig && fig.layout;
      const data = (fig && Array.isArray(fig.data)) ? fig.data : [];
      if (!lay || typeof lay!=="object"||!lay.scene||typeof lay.scene!=="object") return false;
      return data.some(function(t){var ty=String((t&&t.type)||"").toLowerCase();return ty==="mesh3d"||ty==="scatter3d"||ty==="cone"||!!(t&&t.z);});
    }
    function isPendingFigure(fig) {
      if (!fig) return false;
      if (fig._mattervis_pending) return true;
      const meta = fig.layout && fig.layout.meta;
      return !!(meta && typeof meta==="object" && meta.mattervis_pending);
    }
    var proto = window.location.protocol==="https:"?"wss:":"ws:";
    var opened = false;
    var ws;
    try {
      ws = new WebSocket(proto+"//"+window.location.host+"/api/v2/ws");
    } catch (_) {
      window.__mattervisFigureWsDisabled = true;
      startHttpFallback();
      return;
    }
    var census = socketCensus();
    census.socketsOpened += 1;
    ws.__mvCensusCountedOpen = false;
    window.__mattervisFigureSocket = ws;
    ws.addEventListener("open",function(){
      opened = true;
      if (!ws.__mvCensusCountedOpen) {
        ws.__mvCensusCountedOpen = true;
        census.socketsOpen += 1;
      }
      // Name this page's scene and client so the snapshot is that scene's.
      var watched = window.__mvSelectedSceneId || null;
      try { if (typeof currentSceneId === "function") watched = currentSceneId() || watched; } catch (_) {}
      try { ws.send(JSON.stringify({type:"subscribe_figure",enabled:true,
        scene_id:watched||undefined,client_id:window.__mvClientId||undefined})); }
      catch (_) { window.__mattervisFigureWsDisabled = true; startHttpFallback(); }
    });
    ws.addEventListener("message",function(e){
      var p; try { p=JSON.parse(e.data||"{}"); } catch(_){return;}
      /* A Werkzeug/proxy HTTP-200 upgrade can report ``open`` and emit a
       * plain snapshot without ever becoming a figure transport. Keep the
       * journal poll alive until a real view envelope arrives; camera and
       * display updates must not wait for the socket's eventual close. */
      if (!p || typeof p !== "object") return;
      // A new server version wakes the state-sync probe (state_sync.js).
      if (window.MatterVisStateSync) window.MatterVisStateSync.noteServerVersion(p.version);
      if (p.type === "scene_catalog") {
        reconcileSceneCatalog(p);
        return;
      }
      if (p.scene_catalog) reconcileSceneCatalog(p.scene_catalog);
      if (!p.type && !p.figure && p.figure_seq === undefined && p.seq === undefined) return;
      window.__mattervisFigureWsProven = true;
      stopHttpFallback();
      handleFigurePayload(p);
    });
    ws.addEventListener("error",function(){
      if (!opened && !window.__mattervisFigureWsProven) {
        // A failed upgrade is commonly surfaced as "Invalid frame header".
        // Stop reconnecting that broken endpoint and keep the HTTP journal
        // delivering frames instead of flooding the browser console.
        window.__mattervisFigureWsDisabled = true;
        startHttpFallback();
      }
    });
    ws.addEventListener("close",function(){
      if (ws.__mvCensusCountedOpen) {
        ws.__mvCensusCountedOpen = false;
        census.socketsOpen = Math.max(0, Number(census.socketsOpen || 0) - 1);
      }
      if (window.__mattervisFigureSocket === ws) window.__mattervisFigureSocket = null;
      if (!opened && !window.__mattervisFigureWsProven) {
        window.__mattervisFigureWsDisabled = true;
        startHttpFallback();
        return;
      }
      startHttpFallback();
      // A cleanly established socket may be retried once the endpoint has
      // recovered.  The fallback remains active until the new handshake is
      // confirmed, so no frame is lost during the transition.  An endpoint
      // that has delivered frames stays retryable after a failed retry: the
      // server may still be restarting.
      setTimeout(connectWS,5000);
    });
  })();

  function ensureSceneTabTooltips() {
    document.querySelectorAll("#scene-tabs [id^='scene-tab-']").forEach(function (tab) {
      if (!tab || tab.id.indexOf("scene-tab-close-") === 0 || tab.id === "scene-tabs") return;
      const sceneId = sceneIdFromTabNode(tab);
      const fromCatalog = sceneLabelFor(sceneId, tab);
      const text = typeof tab.querySelector === "function" ? tab.querySelector(".scene-tab-text") : null;
      const fullName = fromCatalog || (
        text ? String(text.getAttribute("title") || "").trim() : ""
      );
      if (!fullName) return;
      // Dash may render dcc.Tab's React label inside a wrapper that does not
      // inherit the label's title. Put the native tooltip on the actual tab
      // node as well, which remains visible when labels are ellipsized.
      tab.setAttribute("title", fullName);
      tab.setAttribute("aria-label", fullName);
      if (text) text.setAttribute("title", fullName);
    });
  }

  // ── Single MutationObserver for all re-bind needs ───────────────
  window.MatterVisSelectedScene = currentSceneId;
  const trackedGL = [];
  function installWebGLLedger() {
    const proto = window.HTMLCanvasElement && HTMLCanvasElement.prototype;
    if (!proto || !proto.getContext || proto.getContext.__mvLedger) return;
    const original = proto.getContext;
    function wrapped(type) {
      const gl = original.apply(this, arguments);
      const kind = String(type || "").toLowerCase();
      if (gl && kind.indexOf("webgl") === 0) {
        this.__mvGL = gl;
        const root = document.getElementById("crystal-graph");
        if (root && root.contains(this)) this.__mvCrystalCanvas = true;
        if (this.__mvCrystalCanvas && trackedGL.indexOf(this) < 0) trackedGL.push(this);
      }
      return gl;
    }
    wrapped.__mvLedger = true;
    proto.getContext = wrapped;
  }
  installWebGLLedger();
  function liveGLCanvas(gd) {
    const scene = gd && gd._fullLayout && gd._fullLayout.scene && gd._fullLayout.scene._scene;
    const plot = scene && scene.glplot;
    if (plot && plot.canvas) return plot.canvas;
    const gl = plot && plot.regl && plot.regl._gl;
    if (gl && gl.canvas) return gl.canvas;
    return null;
  }
  function loseWebGL(canvas) {
    if (!canvas || canvas.__mvContextReleased) return;
    const gl = canvas.__mvGL;
    if (!gl) return;
    canvas.__mvContextReleased = true;
    try {
      if (typeof gl.isContextLost === "function" && gl.isContextLost()) return;
      const lose = gl.getExtension("WEBGL_lose_context");
      if (lose) lose.loseContext();
    } catch (_) {}
  }
  function releaseStaleWebGL(gd) {
    const root = document.getElementById("crystal-graph");
    const live = liveGLCanvas(gd);
    if (root) {
      root.querySelectorAll("canvas").forEach(function (canvas) {
        if (canvas.__mvGL) canvas.__mvCrystalCanvas = true;
        if (canvas.__mvCrystalCanvas && trackedGL.indexOf(canvas) < 0) trackedGL.push(canvas);
      });
    }
    for (let i = trackedGL.length - 1; i >= 0; i -= 1) {
      const canvas = trackedGL[i];
      if (live && canvas === live && canvas.isConnected) continue;
      const detached = !canvas.isConnected;
      const retiredInGraph = !!(live && root && root.contains(canvas) && canvas !== live);
      if (!detached && !retiredInGraph) continue;
      /* view_camera.js listens for genuine losses on the live canvas. Mark
       * this one before deliberately releasing a retired Plotly canvas so
       * that cleanup cannot surface a spurious recovery error. */
      canvas.__mvContextRetired = true;
      loseWebGL(canvas);
      if (retiredInGraph && canvas.parentNode && typeof canvas.parentNode.removeChild === "function") {
        /* Plotly leaves replaced gl3d canvases in the graph wrapper while
         * their contexts are retired. Remove only canvases we proved are no
         * longer the live scene so rapid tab switches cannot grow the DOM. */
        try { canvas.parentNode.removeChild(canvas); } catch (_) {}
      }
      trackedGL.splice(i, 1);
    }
    if (window.__mvCensus) window.__mvCensus.webglContexts = trackedGL.length;
  }
  /* The boundary checkbox can flip before the figure that was built for
   * the previous option is replaced. Restyle the cell traces that are
   * already on the canvas so a fitted camera is not painted around a
   * hidden box. A figure that has no cell trace yet is left alone; the
   * next complete frame carries the box. */
  function syncCellBoundaryVisibility(gd) {
    const box = document.querySelector("#display-options input[value='unit_cell_box']");
    if (!box || !gd || !gd.data || !window.Plotly || typeof window.Plotly.restyle !== "function") return;
    if (gd.__mvCellBoundarySync) return;
    const want = !!box.checked;
    const indices = [];
    const values = [];
    for (let index = 0; index < gd.data.length; index += 1) {
      const trace = gd.data[index];
      const meta = trace && trace.meta;
      const role = meta && (meta.mv_role || meta.role);
      if (role !== "unit_cell") continue;
      const shown = !trace || trace.visible !== false;
      if (shown === want) continue;
      indices.push(index);
      values.push(want);
    }
    if (!indices.length) return;
    gd.__mvCellBoundarySync = true;
    let pending = null;
    try {
      pending = window.Plotly.restyle(gd, {visible: values}, indices);
    } catch (_) {
      gd.__mvCellBoundarySync = false;
      return;
    }
    const clear = function () { gd.__mvCellBoundarySync = false; };
    if (pending && typeof pending.then === "function") pending.then(clear, clear);
    else clear();
  }
  function bindCellBoundarySync() {
    const box = document.querySelector("#display-options input[value='unit_cell_box']");
    if (!box || box.__mvCellBoundaryBound) return;
    box.__mvCellBoundaryBound = true;
    box.addEventListener("change", function () {
      syncCellBoundaryVisibility(graphDiv());
    });
  }
  function rebindAll() {
    prunePersistentTargets();
    bindRightClick();
    bindCellBoundarySync();
    bindBoxSelect();
    bindDisorderHover();
    bindSceneTabIntent();
    ensureSceneTabTooltips();
    syncSceneTabSelection(true);
    flushQueuedSceneFigure();
    const gd = graphDiv();
    syncCellBoundaryVisibility(gd);
    releaseStaleWebGL(gd);
    // The compass binding follows a replaced or unmounted graph div.
    if (window.MatterVisCompass && typeof window.MatterVisCompass.sync === "function") {
      window.MatterVisCompass.sync();
    }
    if (gd && window.MatterVisViewCamera && typeof window.MatterVisViewCamera.installWheelZoom === "function") {
      window.MatterVisViewCamera.installWheelZoom(gd);
    }
    if (gd && typeof gd.on === "function" && !gd.__mvForeignCameraBound) {
      gd.__mvForeignCameraBound = true;
      gd.on("plotly_relayout", function () {
        if (window.__mvAllowCameraRelayout || window.__mvRestoreOwnedCamera || gd.__mvRestoringDrag || gd.__mvOwnedRelayoutDepth) return;
        restoreOwnedCamera(gestureGeneration, foreignGuardScene());
      });
      gd.on("plotly_afterplot", function () {
        if (typeof syncCellBoundaryVisibility === "function") syncCellBoundaryVisibility(gd);
        if (window.__mvRestoreInProgressDrag) window.__mvRestoreInProgressDrag(gd);
      });
    }
  }
  let rebindScheduled = false;
  let rebindObserver = null;
  function scheduleRebind() {
    if (rebindScheduled) return;
    rebindScheduled = true;
    const schedule = window.requestAnimationFrame || function (fn) { return setTimeout(fn, 16); };
    schedule(function () {
      rebindScheduled = false;
      attachRebindObserver();
      rebindAll();
    });
  }
  function attachRebindObserver() {
    const preferred = document.getElementById("viewer-root");
    const root = preferred || document.body || document.documentElement;
    if (!root || (rebindObserver && rebindObserver.__root === root)) return;
    if (rebindObserver) rebindObserver.disconnect();
    rebindObserver = new MutationObserver(scheduleRebind);
    rebindObserver.__root = root;
    rebindObserver.observe(root, { childList: true, subtree: true });
  }
  attachRebindObserver();

  // ── Pointer/wheel interaction tracking ──────────────────────────
  /* A pointer-up relayout must keep the revision from gesture start so
   * Reset can still win. A later camera relayout is not that drag: read
   * the live canvas clock or the server rejects it and the offscreen
   * view sticks. That clock is only the revision stored for this
   * scene:generation and server session. */
  function refreshSettledGestureStamp(gd, layout) {
    if (!layout || !gd) return;
    const touches = layout["scene.camera"] || (layout.scene && layout.scene.camera) ||
      Object.keys(layout).some(function (key) { return key.indexOf("scene.camera.") === 0; });
    if (!touches) return;
    const kind = window.__mvGestureKind ? String(window.__mvGestureKind) : "";
    if (kind === "wheel") return;
    const ended = Number(window.__mvGestureEndedAt || 0);
    // An in-progress drag keeps the revision from pointerdown. Reset can
    // still win that commit. The pointer-up relayout is the one camera
    // event that belongs to the gesture: it keeps the same revision.
    // Any later relayout, even inside the settle window, is a new command
    // and must read the live clock. Leaving it on the gesture revision
    // makes the server reject a same-scene refit, and the offscreen view
    // stays where the drag put it.
    if (!ended && window.__mvGestureSceneId) return;
    const age = ended ? (Date.now() - ended) : 0;
    if (window.__mvGestureSceneId && age < 450 && !window.__mvGesturePointerRelayoutSeen) {
      window.__mvGesturePointerRelayoutSeen = true;
      return;
    }
    const render = renderMetadataFromLayout(gd.layout);
    if (!render) return;
    const gestureId = window.__mvGestureSceneId ? String(window.__mvGestureSceneId) : "";
    const canvasId = render.scene_id ? String(render.scene_id) : "";
    // A gesture that still names another scene must not inherit this
    // canvas's generation. That copy lets a late relayout pass the server
    // fence as if the drag had started on the newly mounted scene.
    if (gestureId && canvasId && gestureId !== canvasId) return;
    if (render.scene_generation !== undefined && render.scene_generation !== null) {
      window.__mvGestureSceneGeneration = render.scene_generation;
    }
    const live = scopedLiveRevision(gd, render.scene_id, render.scene_generation, render.server_started_at);
    const metaRev = Number(render.camera_revision);
    let revision = null;
    if (Number.isFinite(live) && Number.isFinite(metaRev)) revision = Math.max(live, metaRev);
    else if (Number.isFinite(live)) revision = live;
    else if (Number.isFinite(metaRev)) revision = metaRev;
    if (revision !== null) window.__mvGestureCameraRevision = revision;
  }
  function canvasRevisionScope(sceneId, generation) {
    const id = sceneId ? String(sceneId) : "";
    const value = generation === undefined || generation === null ? "" : String(generation);
    return id + ":" + value;
  }
  /* The transient revision belongs to one scene generation and one server
   * session. A later relayout may read it only when both match the mounted
   * figure. Another scene, or a restarted session that reused the generation
   * number, keeps the figure's own revision. */
  function scopedLiveRevision(gd, sceneId, generation, serverStartedAt) {
    if (!gd) return NaN;
    const scope = canvasRevisionScope(sceneId, generation);
    const liveScope = gd.__mvCameraRevisionScope != null ? String(gd.__mvCameraRevisionScope) : "";
    if (liveScope !== scope) return NaN;
    const liveEpoch = gd.__mvCameraRevisionEpoch != null ? String(gd.__mvCameraRevisionEpoch) : "";
    const renderEpoch = serverStartedAt != null ? String(serverStartedAt) : "";
    if (liveEpoch && renderEpoch && liveEpoch !== renderEpoch) return NaN;
    const live = Number(gd.__mvCameraRevision);
    return Number.isFinite(live) ? live : NaN;
  }
  const FOREIGN_CAMERA_CENTER_TOLERANCE = 0.2;
  function armForeignCameraGuard(generation, sceneId) {
    window.__mvForeignGuard = sceneId ? {generation: generation, sceneId: String(sceneId)} : null;
  }
  function foreignGuardScene() {
    const guard = window.__mvForeignGuard;
    if (guard && guard.generation === gestureGeneration && guard.sceneId) return String(guard.sceneId);
    return window.__mvGestureSceneId ? String(window.__mvGestureSceneId) : "";
  }
  function cameraCenterOffset(live, want) {
    if (!live || !want) return Infinity;
    const component = function (value, index, key) {
      const raw = value[index] !== undefined && value[index] !== null ? value[index] : value[key];
      return Number(raw);
    };
    const axes = ["x", "y", "z"];
    const delta = axes.map(function (key, index) {
      return component(live, index, key) - component(want, index, key);
    });
    if (!delta.every(Number.isFinite)) return Infinity;
    return Math.hypot(delta[0], delta[1], delta[2]);
  }
  function ownedCanvasCamera(gd, canvasId) {
    if (gd && gd.__mvSceneCamera && gd.__mvSceneCameraOwner === canvasId) return gd.__mvSceneCamera;
    return (gd && gd.layout && gd.layout.scene && gd.layout.scene.camera) || null;
  }
  function releaseGestureScene(generation, stamped) {
    if (generation !== gestureGeneration) return;
    if ((window.__mvGestureSceneId || "") === (stamped || "")) window.__mvGestureSceneId = "";
  }
  function watchGestureCameraCommit() {
    const gd = graphDiv();
    if (!gd || gd.__mvGestureCommitWatch || typeof gd.on !== "function") return;
    gd.__mvGestureCommitWatch = true;
    gd.on("plotly_relayout", function (data) {
      if (!data || typeof data !== "object") return;
      const keys = Object.keys(data);
      let touches = false;
      for (let index = 0; index < keys.length; index += 1) {
        const key = keys[index];
        if (key === "scene.camera" || key.indexOf("scene.camera.") === 0) touches = true;
        if (key === "scene" && data.scene && data.scene.camera) touches = true;
      }
      if (!touches) return;
      // Server applies stamp a uirevision suffix. Plotly's own drag commit
      // is the camera alone. Counting the suffix as a commit would skip
      // the repair for a pan that never emitted one.
      if (Object.prototype.hasOwnProperty.call(data, "scene.uirevision")) return;
      if (Number(window.__mvProgrammaticCameraDepth || 0) > 0) return;
      if (gd.__mvApplyingServerCamera || gd.__mvRestoringDrag ||
          Number(gd.__mvInsideFrameReact || 0) > 0 ||
          Number(gd.__mvOwnedRelayoutDepth || 0) > 0) return;
      window.__mvGestureUserRelayoutAt = Date.now();
    });
  }
  function paintUncommittedCamera(generation, stamped, startPose) {
    /* Plotly commits a drag on mouseup, after pointerup. A pan that ends
     * outside the plot never emits that relayout. A refit that arrived
     * while the button was down was put back to the sampled eye. Once
     * this event turn finishes, paint the camera the server already
     * accepted. A relayout Plotly did emit stays with the server. When
     * camera-state-store holds no camera for the figure on screen, the
     * pose from this gesture's pointer-down is that camera: the drag
     * never reached the server. */
    setTimeout(function () {
      if (generation !== gestureGeneration) return;
      watchGestureCameraCommit();
      const gd = graphDiv();
      if (!gd || typeof window.__mvApplyServerCamera !== "function") return;
      const ended = Number(window.__mvGestureEndedAt || 0);
      const committed = Number(window.__mvGestureUserRelayoutAt || 0);
      if (committed && ended && committed + 50 >= ended) return;
      const render = renderMetadataFromLayout(gd.layout);
      const mounted = render && render.scene_id ? String(render.scene_id) : "";
      if (!mounted) return;
      if (stamped && mounted && stamped !== mounted) return;
      /* The wrapper does not count a relayout while a frame react is
       * open. This paint is still a camera write after pointer-up, and
       * the overlapping frame must not put the sampled eye back. */
      gd.__mvExternalRelayouts = Number(gd.__mvExternalRelayouts || 0) + 1;
      window.__mvUncommittedPaintCount = Number(window.__mvUncommittedPaintCount || 0) + 1;
      window.__mvApplyServerCamera(mounted, startPose || null);
    }, 0);
  }
  /* The pose the canvas showed when a press on the plot started, with
   * the clocks of the figure it was shown on. */
  function noteGestureStartPose() {
    window.__mvGestureStartPose = null;
    const gd = graphDiv();
    const render = renderMetadataFromLayout(gd && gd.layout);
    if (!render || !render.scene_id || typeof window.mattervisCurrentCamera !== "function") return;
    let camera = null;
    try { camera = JSON.parse(JSON.stringify(window.mattervisCurrentCamera(gd))); } catch (_) { camera = null; }
    if (!camera || !camera.eye || !camera.center || !camera.up) return;
    window.__mvGestureStartPose = {
      scene_id: String(render.scene_id),
      camera: camera,
      camera_revision: Number(render.camera_revision || 0),
      scene_generation: render.scene_generation,
      server_started_at: render.server_started_at,
    };
  }
  /* A release uses the pose once. A later press or click elsewhere has
   * no pose from this gesture. */
  function takeGestureStartPose() {
    const pose = window.__mvGestureStartPose || null;
    window.__mvGestureStartPose = null;
    return pose;
  }
  window.__mvPaintUncommittedCamera = paintUncommittedCamera;
  window.__mvGestureGeneration = function () { return gestureGeneration; };
  function restoreOwnedCamera(generation, gestureId) {
    const foreign = gestureId ? String(gestureId) : "";
    if (!foreign || generation !== gestureGeneration) return;
    const gd = graphDiv();
    if (!gd || gd.__mvForeignRestore || !window.Plotly || typeof window.Plotly.relayout !== "function") return;
    const render = renderMetadataFromLayout(gd.layout);
    const canvasId = render && render.scene_id ? String(render.scene_id) : "";
    if (!canvasId || foreign === canvasId) return;
    const camera = ownedCanvasCamera(gd, canvasId);
    if (!camera) return;
    const scene = gd._fullLayout && gd._fullLayout.scene && gd._fullLayout.scene._scene;
    const live = scene && scene.camera && scene.camera.center;
    if (cameraCenterOffset(live, camera.center) <= FOREIGN_CAMERA_CENTER_TOLERANCE) return;
    const patch = dottedCameraUpdate(JSON.parse(JSON.stringify(camera)));
    if (!patch) return;
    const owned = {
      generation: generation,
      gestureId: foreign,
      canvasId: canvasId,
      graphGeneration: Number(gd.__mvGraphGeneration || 0),
      cameraRevision: Number(gd.__mvCameraRevision),
      sceneGeneration: render.scene_generation,
    };
    gd.__mvForeignRestore = true;
    const task = function () {
      const now = renderMetadataFromLayout(gd.layout);
      const nowId = now && now.scene_id ? String(now.scene_id) : "";
      const generationMoved = owned.sceneGeneration !== undefined && owned.sceneGeneration !== null &&
        String((now && now.scene_generation) || "") !== String(owned.sceneGeneration);
      const revisionMoved = Number.isFinite(owned.cameraRevision) && Number(gd.__mvCameraRevision) !== owned.cameraRevision;
      const stale = owned.generation !== gestureGeneration || nowId !== owned.canvasId ||
        Number(gd.__mvGraphGeneration || 0) !== owned.graphGeneration || generationMoved || revisionMoved;
      if (stale) {
        window.__mvRestoreOwnedCamera = false;
        gd.__mvForeignRestore = false;
        return gd;
      }
      window.__mvRestoreOwnedCamera = true;
      let pending = null;
      try {
        pending = window.Plotly.relayout(gd, patch);
      } catch (_error) {
        window.__mvRestoreOwnedCamera = false;
        gd.__mvForeignRestore = false;
        return gd;
      }
      const clear = function () {
        window.__mvRestoreOwnedCamera = false;
        gd.__mvForeignRestore = false;
        if (window.MatterVisViewCamera && typeof window.MatterVisViewCamera.installContextLoss === "function") {
          window.MatterVisViewCamera.installContextLoss(gd);
        }
      };
      if (pending && typeof pending.then === "function") return pending.then(function (value) { clear(); return value; }, function () { clear(); return gd; });
      clear();
      return pending;
    };
    enqueueRender(gd, task);
  }
  window.__mvTestRestoreOwnedCamera = restoreOwnedCamera;
  function scheduleOwnedCameraRestore(generation, gestureId) {
    if (!gestureId) return;
    const step = function () {
      if (generation !== gestureGeneration) return;
      if ((window.__mvGestureSceneId || "") !== gestureId) return;
      restoreOwnedCamera(generation, gestureId);
      if (generation !== gestureGeneration) return;
      if ((window.__mvGestureSceneId || "") !== gestureId) return;
      // Plotly can commit the foreign drag after the replacement figure
      // has already painted. Keep the mounted camera in place until this
      // gesture's own clear timer runs.
      if (typeof window.requestAnimationFrame === "function") window.requestAnimationFrame(step);
      else setTimeout(step, 16);
    };
    if (typeof window.requestAnimationFrame === "function") window.requestAnimationFrame(step);
    else setTimeout(step, 0);
  }
  function stampGestureScene(sceneId, kind) {
    const id = sceneId ? String(sceneId) : "";
    if (!id) return;
    if (window.__mvRetireDragSample) window.__mvRetireDragSample();
    const gd = graphDiv();
    const render = renderMetadataFromLayout(gd && gd.layout);
    const generation = render && render.scene_generation !== undefined
      ? render.scene_generation : null;
    // view_camera.js scopes the transient revision to scene:generation and
    // the server session. A full-scene Plotly.react reuses the graph div and
    // does not clear it, so a revision left by scene A, or by the previous
    // server session, must not be stamped onto the mounted figure.
    const liveRevision = gd
      ? scopedLiveRevision(gd, id, generation, render && render.server_started_at)
      : NaN;
    const metadataRevision = render && render.camera_revision !== undefined
      ? Number(render.camera_revision || 0) : null;
    // A typed camera command advances the transient revision without rewriting
    // figure metadata. A later full frame can carry a still newer revision in
    // metadata while the transient number stays behind. Use the newer of the
    // two when they name the same scene generation and session.
    let revision = null;
    if (Number.isFinite(liveRevision)) {
      revision = Number.isFinite(metadataRevision)
        ? Math.max(liveRevision, metadataRevision)
        : liveRevision;
      if (gd && revision !== liveRevision) gd.__mvCameraRevision = revision;
    } else if (Number.isFinite(metadataRevision)) {
      revision = metadataRevision;
    }
    window.__mvGestureSceneId = id;
    window.__mvLastGestureSceneId = sceneId;
    window.__mvGestureKind = kind || "pointer";
    window.__mvGestureSceneGeneration = generation;
    window.__mvGestureServerEpoch = render && render.server_started_at != null
      ? render.server_started_at : null;
    window.__mvGestureCameraRevision = revision;
    if (kind === "wheel") {
      const stamp = id + ":" + String(Date.now());
      window.__mvWheelGestureStamp = stamp;
      setTimeout(function () {
        if (window.__mvWheelGestureStamp !== stamp || window.__mvGestureKind !== "wheel") return;
        // The active wheel is over, but Dash may still be holding its
        // relayout. Keep the scene, generation, and revision so that late
        // payload cannot be retargeted at the next canvas with a null fence.
        window.__mvGestureSceneId = "";
        window.__mvGestureKind = "";
      }, 500);
    }
  }
  let gesturePointer = null;
  /* A press on the plot whose release never reached this document (the
   * button went up over a frame or outside the window and the browser
   * did not send pointerup) leaves the gesture open: no paint runs and
   * the drag sample keeps the offscreen eye. The next move of that
   * pointer with no button held is the release. */
  function pointerReleaseWasMissed(event) {
    if (!event || event.buttons !== 0 || !gesturePointer) return false;
    if (window.__mvGestureEndedAt || window.__mvGestureKind !== "pointer" || !window.__mvGestureSceneId) return false;
    if (event.pointerId !== undefined && gesturePointer.id !== undefined && event.pointerId !== gesturePointer.id) return false;
    if (event.pointerId === undefined && gesturePointer.type && gesturePointer.type !== "mouse") return false;
    return true;
  }
  function sampleDragFromPointer(event) {
    if (pointerReleaseWasMissed(event)) {
      window.__mvGesturePointerRelayoutSeen = false;
      finishPointerGesture();
      return;
    }
    const gd = graphDiv();
    if (gd && window.__mvNoteInProgressDrag) window.__mvNoteInProgressDrag(gd);
  }
  document.addEventListener("pointermove", sampleDragFromPointer, true);
  /* Plotly's orbit listens for mouse events. A move that updates the gl
   * eye without a pointermove must still store that eye before a later
   * relayout copies the pre-orbit pose back. */
  document.addEventListener("mousemove", sampleDragFromPointer, true);
  document.addEventListener("pointerdown", function(e) {
    if (!inGraph(e.target)) return;
    window.__mvUnadoptedWheel = null;
    if (window.__mvRetireDragSample) window.__mvRetireDragSample();
    window.__mvGestureEndedAt = 0;
    window.__mvGestureUserRelayoutAt = 0;
    window.__mvGesturePointerRelayoutSeen = false;
    window.__mvDragRestoreEye = null;
    watchGestureCameraCommit();
    window.__mvCaptureCommitSeen = false;
    window.__mvProgrammaticCameraStamp = null;
    const sceneId = canvasSceneId() || window.__mvGestureSceneId || "";
    stampGestureScene(sceneId, "pointer");
    gesturePointer = {id: e.pointerId, type: e.pointerType ? String(e.pointerType) : ""};
    noteGestureStartPose();
    markActive();
  }, true);
  document.addEventListener("pointerup", function() {
    // Capture runs before Plotly's pointerup relayout. The ended clock has
    // to be set first so that relayout is the gesture's own commit, and a
    // command that follows it can read the live revision. The sampled orbit
    // stays until the next pointerdown: a figure react that already started
    // still has the pre-drag camera and finishes after this event.
    window.__mvGestureEndedAt = Date.now();
    window.__mvGesturePointerRelayoutSeen = false;
  }, true);
  function finishPointerGesture() {
    window.__mvGestureEndedAt = Date.now();
    gesturePointer = null;
    const gd = graphDiv();
    if (gd) gd.__mvGestureExternalRelayouts = Number(gd.__mvExternalRelayouts || 0);
    if (interactionActive) markInactiveSoon();
    const generation = gestureGeneration;
    const stamped = window.__mvGestureSceneId || "";
    armForeignCameraGuard(generation, stamped);
    scheduleOwnedCameraRestore(generation, stamped);
    paintUncommittedCamera(generation, stamped, takeGestureStartPose());
    setTimeout(function() {
      // A later pointerdown on the same scene reuses this id. Clearing by
      // id alone drops that newer drag, and its relayout then lands on
      // whichever scene is mounted when it commits.
      releaseGestureScene(generation, stamped);
    }, 1000);
  }
  document.addEventListener("pointerup", finishPointerGesture);
  document.addEventListener("pointercancel", function() {
    window.__mvGestureEndedAt = Date.now();
    gesturePointer = null;
    if (interactionActive) markInactiveSoon();
    const generation = gestureGeneration;
    const stamped = window.__mvGestureSceneId || "";
    paintUncommittedCamera(generation, stamped, takeGestureStartPose());
    setTimeout(function() {
      // pointerup releases the name after 1000ms. Cancel has to do the
      // same, or the name stays and a later projection relayout is stored
      // as that gesture.
      releaseGestureScene(generation, stamped);
    }, 1000);
  });
  document.addEventListener("wheel", function(e) {
    if (!inGraph(e.target)) return;
    // Wheel zoom does not necessarily emit a pointerdown after a scene-tab
    // switch. Refresh both gesture fences from the live canvas so a zoom on
    // the newly selected scene is persisted instead of being mistaken for a
    // delayed relayout from the previous scene.
    const sceneId = canvasSceneId() || window.__mvGestureSceneId || "";
    stampGestureScene(sceneId, "wheel");
    markActive();
    markInactiveSoon();
  }, {passive:true, capture:true});
  window.addEventListener("blur", function() { if (interactionActive) { interactionActive = false; setInteraction(false); flushPendingFigurePush(); } });

  // ── Init ────────────────────────────────────────────────────────
  function init() { rebindAll(); }
  if (document.readyState==="loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
/* Live compass overlay rendered in a *separate* SVG layered over the
 * graph div. Avoids ALL Plotly.relayout calls for compass updates,
 * which is what was previously freezing the gl3d render mid-drag.
 *
 * Why a separate SVG, not Plotly annotations:
 *
 *   The previous version updated compass arrows by calling
 *   ``Plotly.relayout(gd, { annotations, shapes })`` on every drag
 *   frame. Plotly's relayout machinery, on a 3D scene, ends up calling
 *   ``scene.draw()`` -> ``setCameraPosition(layout.scene.camera)``
 *   *during* the user's rotation drag. That overwrites the live
 *   gl-plot-3d ``view._matrix`` accumulated by the orbit controller
 *   with the LAST COMMITTED camera (the default eye, since Plotly
 *   does not commit to ``layout.scene.camera`` until mouseup -- see
 *   plotly/plotly.js#6359). The visible symptom was "the molecule
 *   doesn't rotate during drag, only snaps after release"; verified
 *   by Playwright (8 mid-drag screenshots all byte-identical).
 *
 *   Doing the compass in a sibling SVG means we never call Plotly
 *   while the user is dragging. The GL canvas is free to render every
 *   frame; we just paint our arrows on top in a layer Plotly never
 *   touches.
 *
 * The Python ``axis_key_overlay`` still bakes a Plotly-annotation
 * compass into the figure layout for *static* export (kaleido /
 * orbital panels / scripts/). On the live page we strip those
 * Plotly compass entries ONCE at attach time so they don't visually
 * collide with the SVG overlay; subsequent updates touch only the
 * SVG.
 */
(function () {
  // Sentinel value the Python ``axis_key_overlay`` writes into
  // ``annotation.name`` / ``shape.name``. Used both to strip the
  // Plotly-side compass once at attach and to identify our own SVG
  // child nodes for replacement.
  const COMPASS_ITEM_NAME = "mv_compass";
  const SVG_LAYER_ID = "mv-compass-svg";

  // Diagnostic touchpoint. Read in DevTools as ``window.__mv_compass_diag``.
  if (!window.__mv_compass_diag) {
    window.__mv_compass_diag = {
      iife_loaded: 0,
      maybe_attach_called: 0,
      maybe_attach_attached: 0,
      drag_poll_starts: 0,
      drag_poll_ticks: 0,
      drag_poll_redraws: 0,
      svg_redraws: 0,
      svg_redraws_with_camera: 0,
      svg_redraws_while_drag: 0,
      svg_redraws_with_event_camera: 0,
      svg_redraws_with_layout_camera: 0,
      svg_redraws_with_live_camera: 0,
      strip_attempts: 0,
      strip_completed: 0,
      last_attach_skip_reason: null,
    };
  }
  window.__mv_compass_diag.svg_redraws_while_drag = window.__mv_compass_diag.svg_redraws_while_drag || 0;
  window.__mv_compass_diag.svg_redraws_with_event_camera = window.__mv_compass_diag.svg_redraws_with_event_camera || 0;
  window.__mv_compass_diag.iife_loaded += 1;

  function graphRoot() { return document.getElementById("crystal-graph"); }
  function graphDiv() {
    const root = graphRoot();
    return root ? root.querySelector(".js-plotly-plot") : null;
  }

  function cross(a, b) {
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  }
  function dot(a, b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
  function sub(a, b) { return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]; }
  function scale(a, s) { return [a[0] * s, a[1] * s, a[2] * s]; }
  function norm3(v) { return Math.hypot(v[0], v[1], v[2]); }

  function xyzFrom(obj, fallback) {
    if (!obj) return fallback.slice();
    if (Array.isArray(obj)) return [Number(obj[0]) || 0, Number(obj[1]) || 0, Number(obj[2]) || 0];
    function coord(value, fallbackValue) {
      if (value === undefined || value === null) return fallbackValue;
      const parsed = Number(value);
      return Number.isFinite(parsed) ? parsed : fallbackValue;
    }
    return [
      coord(obj.x, fallback ? fallback[0] : 0),
      coord(obj.y, fallback ? fallback[1] : 0),
      coord(obj.z, fallback ? fallback[2] : 0),
    ];
  }

  function cameraScreenBasis(camera) {
    if (!camera || !camera.eye || !camera.up) return null;
    const eye = xyzFrom(camera.eye, [0, 0, 1]);
    const center = xyzFrom(camera.center, [0, 0, 0]);
    const up = xyzFrom(camera.up, [0, 1, 0]);
    let view = sub(center, eye);
    let n = norm3(view);
    if (n < 1e-12) return null;
    view = scale(view, 1 / n);
    let right = cross(view, up);
    let rn = norm3(right);
    if (rn < 1e-12) return null;
    right = scale(right, 1 / rn);
    let screenUp = cross(right, view);
    const sn = norm3(screenUp);
    if (sn < 1e-12) return null;
    screenUp = scale(screenUp, 1 / sn);
    return { right: right, screenUp: screenUp };
  }

  function projectLattice(M, basis, cubeScale) {
    if (!M || !basis) return null;
    const out = [];
    for (let i = 0; i < 3; i++) {
      const row = M[i];
      if (!row || row.length < 3) return null;
      let v;
      if (cubeScale && cubeScale.length === 3) {
        const sx = cubeScale[0] || 1;
        const sy = cubeScale[1] || 1;
        const sz = cubeScale[2] || 1;
        v = [row[0] / sx, row[1] / sy, row[2] / sz];
      } else {
        v = row;
      }
      const n = Math.hypot(v[0], v[1], v[2]);
      if (!isFinite(n) || n < 1e-12) return null;
      v = [v[0] / n, v[1] / n, v[2] / n];
      out.push([dot(v, basis.right), dot(v, basis.screenUp)]);
    }
    return out;
  }

  function compassFromMeta(layout) {
    if (!layout || !layout.meta) return null;
    let meta = layout.meta;
    if (typeof meta === "string") {
      try { meta = JSON.parse(meta); } catch (err) { return null; }
    }
    return (meta && (meta.compass || meta.compass_context))
      ? (meta.compass || meta.compass_context)
      : null;
  }

  function hasCompleteCamera(camera) {
    return !!(camera && camera.eye && camera.center && camera.up);
  }

  function layoutSceneCamera(gd) {
    if (!gd) return null;
    const layoutScene = gd.layout && gd.layout.scene ? gd.layout.scene : null;
    if (layoutScene && hasCompleteCamera(layoutScene.camera)) return layoutScene.camera;
    const fullScene = gd._fullLayout && gd._fullLayout.scene ? gd._fullLayout.scene : null;
    if (fullScene && hasCompleteCamera(fullScene.camera)) return fullScene.camera;
    return null;
  }

  /* SVG layer management.
   *
   * The layer is parented to ``#crystal-graph`` (the wrapper div),
   * positioned absolute so it stretches over the Plotly graph div,
   * and ``pointer-events: none`` so mousedown/wheel still reach the
   * gl3d controller underneath. Z-index is high enough to sit above
   * Plotly's modebar but below the dash floating tooltips.
   */
  function ensureSvgLayer() {
    const root = graphRoot();
    if (!root) return null;
    let svg = root.querySelector("#" + SVG_LAYER_ID);
    if (svg) return svg;
    /* The wrapper must be position:relative so our absolute SVG
       inherits its frame. Plotly leaves ``#crystal-graph`` untyped,
       so set it once. Repeating the assignment is harmless and idempotent. */
    if (!root.style.position || root.style.position === "static") {
      root.style.position = "relative";
    }
    svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("id", SVG_LAYER_ID);
    svg.style.position = "absolute";
    svg.style.left = "0";
    svg.style.top = "0";
    svg.style.width = "100%";
    svg.style.height = "100%";
    svg.style.pointerEvents = "none";
    svg.style.zIndex = "5";
    /* SVG coordinate system stays in pixel space matching the graph
       div's bounding box (set viewBox on resize). Children use plain
       pixel coords. */
    root.appendChild(svg);
    return svg;
  }

  function clearSvg(svg) {
    while (svg.firstChild) svg.removeChild(svg.firstChild);
  }

  function svgEl(name, attrs) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", name);
    if (attrs) {
      for (const k in attrs) {
        if (Object.prototype.hasOwnProperty.call(attrs, k)) el.setAttribute(k, attrs[k]);
      }
    }
    return el;
  }

  /* The WebGL canvas is inset inside the graph div (title margin, scene
   * domain). Paper fractions of the whole graph therefore sit in the
   * margin and the triad looks detached from the 3D view. Anchor to the
   * canvas rectangle when Plotly has created it. */
  function sceneCanvasRect(gd) {
    const scene = gd && gd._fullLayout && gd._fullLayout.scene && gd._fullLayout.scene._scene;
    const canvas = scene && scene.glplot && scene.glplot.canvas;
    if (!canvas || typeof canvas.getBoundingClientRect !== "function") return null;
    const rect = canvas.getBoundingClientRect();
    if (!rect || !(rect.width > 2) || !(rect.height > 2)) return null;
    return rect;
  }

  /* a/b/c labels sit on the projected tips. Similar projections (a nearly
   * on top of b) used to overlap the glyphs. Push pairs apart in pixel
   * space without moving the arrow shafts. */
  function separateLabelPoints(points, minDist) {
    const min = Math.max(12, Number(minDist) || 0);
    for (let pass = 0; pass < 8; pass++) {
      let moved = false;
      for (let i = 0; i < points.length; i++) {
        for (let j = i + 1; j < points.length; j++) {
          let dx = points[j].x - points[i].x;
          let dy = points[j].y - points[i].y;
          let dist = Math.hypot(dx, dy);
          if (dist >= min) continue;
          if (dist < 1e-4) {
            const angle = (j + 1) * (Math.PI / 3);
            dx = Math.cos(angle);
            dy = Math.sin(angle);
            dist = 1;
          }
          const push = (min - dist) / 2 + 0.25;
          const ux = dx / dist;
          const uy = dy / dist;
          points[i].x -= ux * push;
          points[i].y -= uy * push;
          points[j].x += ux * push;
          points[j].y += uy * push;
          moved = true;
        }
      }
      if (!moved) break;
    }
  }

  /* Render compass into the SVG layer.
   *
   * Coordinate convention: SVG coordinates here are pixel coords relative
   * to the wrapper. The paper anchor is mapped onto the WebGL canvas, not
   * the outer graph div. Y increases downward in pixel space, so the
   * screen-up vector contributes a negative dy.
   */
  function drawCompassSvg(svg, ctx, projections) {
    const root = graphRoot();
    const gd = graphDiv();
    if (!root || !gd) return;
    const rRect = root.getBoundingClientRect();
    const gRect = gd.getBoundingClientRect();
    const canvasRect = sceneCanvasRect(gd);
    const space = canvasRect || gRect;
    const offsetX = space.left - rRect.left;
    const offsetY = space.top - rRect.top;
    const figW = space.width || gRect.width || 1024;
    const figH = space.height || gRect.height || 720;

    /* Set viewBox to wrapper pixel space so our pixel coords map 1:1. */
    svg.setAttribute("viewBox", "0 0 " + Math.max(1, rRect.width) + " " + Math.max(1, rRect.height));
    svg.setAttribute("width", String(rRect.width));
    svg.setAttribute("height", String(rRect.height));

    const labels = ctx.labels || ["a", "b", "c"];
    const colors = ctx.colors || ["#2F2F2F", "#2F2F2F", "#2F2F2F"];
    const anchor = ctx.anchor || [0.08, 0.12];
    const anchorX = Number(anchor[0]);
    const anchorY = Number(anchor[1]);
    const pixelLength = Number(ctx.pixel_length || 50);
    const lineWidth = Number(ctx.line_width || 2);
    const labelOffset = Number(ctx.label_pixel_offset || 10);
    const fontSize = Number(ctx.font_size || 14);
    const italic = !!ctx.italic;
    const dotThreshold = Number(ctx.dot_threshold || 0.05);
    const dotRadius = Number(ctx.dot_radius_px || 4);
    const arrowhead = Math.max(2, Number(ctx.arrowhead || 3));

    const norms = projections.map((p) => Math.hypot(p[0], p[1]));
    const maxNorm = Math.max.apply(null, norms);
    if (!isFinite(maxNorm) || maxNorm < 1e-8) {
      clearSvg(svg);
      return;
    }

    /* Anchor pixel coords inside the graph div, then translated into
       wrapper pixel coords by adding offsetX/offsetY. Y is in
       SVG-pixel-down convention; Python compass uses paper coords with
       y going up, so we flip when applying the screen-up basis. */
    const anchorPx = offsetX + anchorX * figW;
    const anchorPy = offsetY + (1 - anchorY) * figH;

    /* Same anchor-aware arrow-length cap as the Python overlay so the
       longest arrow + label stay inside the figure. */
    const edgeMarginPx = 8.0;
    const availLeft = Math.max(anchorX * figW - edgeMarginPx, 1.0);
    const availRight = Math.max((1 - anchorX) * figW - edgeMarginPx, 1.0);
    const availDown = Math.max(anchorY * figH - edgeMarginPx, 1.0);
    const availUp = Math.max((1 - anchorY) * figH - edgeMarginPx, 1.0);
    let cap = pixelLength;
    for (let i = 0; i < projections.length; i++) {
      const n = norms[i];
      if (n < 1e-12) continue;
      const ux = projections[i][0] / n;
      const uy = projections[i][1] / n;
      const rel = n / maxNorm;
      const wanted = (pixelLength + labelOffset) * rel;
      if (wanted <= 0) continue;
      let allowed = Infinity;
      if (ux > 0) allowed = Math.min(allowed, availRight / ux);
      else if (ux < 0) allowed = Math.min(allowed, availLeft / -ux);
      if (uy > 0) allowed = Math.min(allowed, availUp / uy);
      else if (uy < 0) allowed = Math.min(allowed, availDown / -uy);
      if (allowed < wanted) cap = Math.min(cap, pixelLength * (allowed / wanted));
    }
    const effectivePixelLength = Math.max(cap, 12.0);
    const scalePx = effectivePixelLength / maxNorm;

    clearSvg(svg);

    const labelPoints = [];
    for (let i = 0; i < labels.length && i < 3; i++) {
      const label = labels[i];
      const color = colors[i] || colors[0] || "#2F2F2F";
      const dxWorld = projections[i][0];
      const dyWorld = projections[i][1];
      const norm = norms[i];
      const rel = maxNorm > 0 ? norm / maxNorm : 0;

      if (rel < dotThreshold) {
        svg.appendChild(svgEl("circle", {
          cx: String(anchorPx),
          cy: String(anchorPy),
          r: String(dotRadius),
          fill: color,
        }));
        labelPoints.push({
          x: anchorPx + (dotRadius + labelOffset),
          y: anchorPy - (dotRadius + labelOffset),
          label: label,
          color: color,
        });
        continue;
      }

      /* dyWorld is in screen-up basis (positive = up). SVG y points
         down. Flip sign when laying out arrow tip in pixel space. */
      const dxPx = dxWorld * scalePx;
      const dyPx = dyWorld * scalePx;
      const tipX = anchorPx + dxPx;
      const tipY = anchorPy - dyPx;

      svg.appendChild(svgEl("line", {
        x1: String(anchorPx),
        y1: String(anchorPy),
        x2: String(tipX),
        y2: String(tipY),
        stroke: color,
        "stroke-width": String(lineWidth),
        "stroke-linecap": "round",
      }));

      /* Arrowhead as a small triangle aligned with the line direction.
         Plotly's ``arrowhead=3`` is roughly an open chevron at ~12px;
         we approximate with a filled triangle of the same scale so it
         still reads as a 3D triad's tip. */
      const lenPx = Math.hypot(dxPx, dyPx) || 1;
      const ux = dxPx / lenPx;
      const uy = -dyPx / lenPx; // SVG-down adjusted
      const arrowLen = 5 + arrowhead;
      const arrowWidth = 3 + arrowhead * 0.5;
      /* A head longer than the shaft grows backwards through the anchor
         and reads as a stray tick, especially on a short projected axis. */
      if (lenPx > arrowLen + 1) {
        const baseX = tipX - ux * arrowLen;
        const baseY = tipY - uy * arrowLen;
        const perpX = -uy;
        const perpY = ux;
        const ax1 = baseX + perpX * arrowWidth;
        const ay1 = baseY + perpY * arrowWidth;
        const ax2 = baseX - perpX * arrowWidth;
        const ay2 = baseY - perpY * arrowWidth;
        svg.appendChild(svgEl("polygon", {
          points: tipX + "," + tipY + " " + ax1 + "," + ay1 + " " + ax2 + "," + ay2,
          fill: color,
        }));
      }

      /* Label sits past the tip along the projection direction. */
      labelPoints.push({
        x: tipX + ux * labelOffset,
        y: tipY + uy * labelOffset,
        label: label,
        color: color,
      });
    }
    separateLabelPoints(labelPoints, fontSize * 1.25);
    for (let i = 0; i < labelPoints.length; i++) {
      const point = labelPoints[i];
      const text = svgEl("text", {
        x: String(point.x),
        y: String(point.y),
        fill: point.color,
        "font-size": String(fontSize),
        "font-family": "sans-serif",
        "font-style": italic ? "italic" : "normal",
        "text-anchor": "middle",
        "dominant-baseline": "central",
      });
      text.textContent = point.label;
      svg.appendChild(text);
    }
  }

  /* Camera-acquisition helpers ported from the previous version.
   * Documentation of WHY ``intScene.getCamera()`` is the live source
   * of truth lives below the function for searchability.
   *
   * ``displayedSceneCamera`` returns only the camera the WebGL scene is
   * actually showing. ``layout.scene.camera`` and a ``plotly_relayout``
   * payload can be the previous frame (plotly/plotly.js#6359) or the
   * server eye from before a drag, while ``uirevision`` keeps the GL
   * camera. The compass must follow the displayed camera or a Display
   * click / short drag snaps it backwards. */
  function displayedSceneCamera(gd) {
    if (!gd) return null;
    const full = gd._fullLayout || null;
    const sceneFull = full ? full.scene : null;
    const intScene = sceneFull ? sceneFull._scene : null;
    if (intScene && typeof intScene.getCamera === "function") {
      try {
        const c = intScene.getCamera();
        if (c && c.eye && c.center && c.up) return c;
      } catch (err) { /* fall through */ }
    }
    /* Manual recalcMatrix fallback for hypothetical Plotly versions
       that drop ``getCamera`` from the proto. */
    const ctrl = intScene ? (intScene.camera || (intScene.glplot && intScene.glplot.camera) || null) : null;
    if (ctrl && ctrl.view && typeof ctrl.view.recalcMatrix === "function" && typeof ctrl.view.lastT === "function") {
      try {
        ctrl.view.recalcMatrix(ctrl.view.lastT());
        const e = ctrl.eye, c = ctrl.center, u = ctrl.up;
        if (e && c && u) {
          return {
            eye:    { x: e[0], y: e[1], z: e[2] },
            center: { x: c[0], y: c[1], z: c[2] },
            up:     { x: u[0], y: u[1], z: u[2] },
            projection: { type: ctrl._ortho ? "orthographic" : "perspective" },
          };
        }
      } catch (err) { /* fall through */ }
    }
    return null;
  }

  function liveSceneCamera(gd) {
    /* Plotly v3 source (src/plots/gl3d/scene.js):
     *   proto.getCamera = function() {
     *     scene.camera.view.recalcMatrix(scene.camera.view.lastT());
     *     return getLayoutCamera(scene.camera);
     *   };
     * Reading this is the only way to get the matrix-after-recalc
     * camera during a rotation drag; ``layout.scene.camera`` only
     * commits on mouseup.
     */
    const displayed = displayedSceneCamera(gd);
    if (displayed) return displayed;
    if (!gd) return null;
    const sceneFull = gd._fullLayout && gd._fullLayout.scene ? gd._fullLayout.scene : null;
    if (sceneFull && sceneFull.camera && sceneFull.camera.eye) return sceneFull.camera;
    if (gd.layout && gd.layout.scene && gd.layout.scene.camera) return gd.layout.scene.camera;
    return null;
  }

  // Share the existing live camera reader with the frame gate; no second
  // camera snapshot or stale _fullLayout-only acquisition path.
  window.mattervisCurrentCamera = liveSceneCamera;

  function redrawCompass(gd, eventCamera, preferLiveCamera) {
    if (window.__mv_compass_diag) window.__mv_compass_diag.svg_redraws += 1;
    if (!gd || !gd.layout) return;
    /* The Axes checkbox flips before the display update sets
       __mv_axes_enabled. A Fit relayout in that gap used to redraw the
       triad from stale metadata. The painted margin counts those pixels,
       so an unchecked box clears the overlay even when the flag is still on. */
    let axesBox = null;
    if (typeof document !== "undefined" && document.querySelector) {
      axesBox = document.querySelector("#display-options input[value='axes']");
    }
    if (window.__mv_axes_enabled === false || (axesBox && !axesBox.checked)) {
      const root = graphRoot();
      const svg = root ? root.querySelector("#" + SVG_LAYER_ID) : null;
      if (svg) clearSvg(svg);
      return;
    }
    const ctx = compassFromMeta(gd.layout);
    if (window.__mv_axes_enabled !== true && ctx && ctx.enabled === false) {
      const root = graphRoot();
      const svg = root ? root.querySelector("#" + SVG_LAYER_ID) : null;
      if (svg) clearSvg(svg);
      return;
    }
    if (!ctx || !ctx.M) {
      // Axes off (or a scene without a lattice) must also remove the previous
      // SVG overlay; an early return otherwise leaves stale arrows on screen.
      const root = graphRoot();
      const svg = root ? root.querySelector("#" + SVG_LAYER_ID) : null;
      if (svg) clearSvg(svg);
      return;
    }
    /* The displayed GL camera wins whenever getCamera() can answer.
       ``preferLiveCamera`` is retained for drag/wheel callers. A false
       flag used to prefer ``layout.scene.camera``, which is what made
       the triad jump back to the previous orientation after a Display
       control or a drag that had not yet committed. Layout and the
       relayout payload are fallbacks only while the GL scene is absent. */
    void preferLiveCamera;
    const dragActive = dragPollActive || !!dragArm;
    const displayed = displayedSceneCamera(gd);
    let camera = null;
    let cameraSource = null;
    if (hasCompleteCamera(displayed)) {
      camera = displayed;
      cameraSource = "live";
    } else if (hasCompleteCamera(eventCamera)) {
      camera = eventCamera;
      cameraSource = "event";
    } else {
      camera = layoutSceneCamera(gd);
      cameraSource = camera ? "layout" : null;
    }
    if (!camera) return;
    if (window.__mv_compass_diag) window.__mv_compass_diag.svg_redraws_with_camera += 1;
    if (window.__mv_compass_diag && dragActive) window.__mv_compass_diag.svg_redraws_while_drag += 1;
    if (window.__mv_compass_diag && cameraSource === "event") window.__mv_compass_diag.svg_redraws_with_event_camera += 1;
    if (window.__mv_compass_diag && cameraSource === "layout") window.__mv_compass_diag.svg_redraws_with_layout_camera += 1;
    if (window.__mv_compass_diag && cameraSource === "live") window.__mv_compass_diag.svg_redraws_with_live_camera += 1;
    const basis = cameraScreenBasis(camera);
    if (!basis) return;
    const projections = projectLattice(ctx.M, basis, ctx.cube_scale);
    if (!projections) return;
    const svg = ensureSvgLayer();
    if (!svg) return;
    drawCompassSvg(svg, ctx, projections);
  }

  /* rAF coalesce: a high-frequency event burst still does at most
     one redraw per frame. */
  let scheduled = null;
  let scheduledGd = null;
  let scheduledCamera = null;
  function scheduleRedraw(gd, camera) {
    scheduledGd = gd;
    /* A mutation observer redraw passes a null camera. Do not let that
       clobber a relayout payload that is already waiting for this frame
       when the GL scene cannot yet report a displayed camera. */
    if (hasCompleteCamera(camera) || !hasCompleteCamera(scheduledCamera)) {
      scheduledCamera = camera || null;
    }
    if (scheduled !== null) return;
    scheduled = (window.requestAnimationFrame || window.setTimeout)(function () {
      const g = scheduledGd;
      const c = scheduledCamera;
      scheduled = null;
      scheduledGd = null;
      scheduledCamera = null;
      redrawCompass(g, c, dragPollActive || !!dragArm);
    });
  }

  /* During-drag camera poll: Plotly does not commit camera to layout
     until mouseup, so we read from gl-plot-3d every frame. */
  let dragPollActive = false;
  let dragPollRaf = null;
  let dragPollLastKey = null;
  let dragArm = null;
  const DRAG_POLL_THRESHOLD_PX = 3;
  function dragCameraKey(camera) {
    if (!camera) return null;
    function v(obj) {
      if (!obj) return ["?", "?", "?"];
      if (Array.isArray(obj)) return [obj[0], obj[1], obj[2]];
      return [obj.x, obj.y, obj.z];
    }
    return v(camera.eye).concat(v(camera.up), v(camera.center)).join(",");
  }

  function cameraFromRelayout(eventData) {
    if (!eventData || typeof eventData !== "object") return null;
    if (hasCompleteCamera(eventData["scene.camera"])) return eventData["scene.camera"];
    if (eventData.scene && hasCompleteCamera(eventData.scene.camera)) return eventData.scene.camera;
    const base = {};
    let changed = false;
    const groups = ["eye", "center", "up"];
    const axes = ["x", "y", "z"];
    for (let gi = 0; gi < groups.length; gi++) {
      const group = groups[gi];
      for (let ai = 0; ai < axes.length; ai++) {
        const axis = axes[ai];
        const key = "scene.camera." + group + "." + axis;
        if (Object.prototype.hasOwnProperty.call(eventData, key)) {
          if (!base[group]) base[group] = {};
          base[group][axis] = Number(eventData[key]);
          changed = true;
        }
      }
    }
    return changed && hasCompleteCamera(base) ? base : null;
  }

  function dragPollTick(gd) {
    if (!dragPollActive) return;
    if (window.__mv_compass_diag) window.__mv_compass_diag.drag_poll_ticks += 1;
    const camera = liveSceneCamera(gd);
    if (typeof window.__mvNoteInProgressDrag === "function") window.__mvNoteInProgressDrag(gd);
    const key = dragCameraKey(camera);
    if (key && key !== dragPollLastKey) {
      dragPollLastKey = key;
      if (window.MatterVisOrtepOrbit) window.MatterVisOrtepOrbit.paint(gd, camera);
      if (window.__mv_compass_diag) window.__mv_compass_diag.drag_poll_redraws += 1;
      redrawCompass(gd, camera, true);
    }
    dragPollRaf = window.requestAnimationFrame
      ? window.requestAnimationFrame(function () { dragPollTick(gd); })
      : window.setTimeout(function () { dragPollTick(gd); }, 16);
  }
  function startDragPoll(gd, wheel) {
    if (dragPollActive) return;
    dragPollActive = true;
    if (window.MatterVisOrtepOrbit) window.MatterVisOrtepOrbit.begin(gd, liveSceneCamera(gd), wheel);
    dragPollLastKey = null;
    if (window.__mv_compass_diag) window.__mv_compass_diag.drag_poll_starts += 1;
    dragPollTick(gd);
  }
  function pointerXY(event) {
    if (!event) return null;
    const x = Number(event.clientX);
    const y = Number(event.clientY);
    return Number.isFinite(x) && Number.isFinite(y) ? [x, y] : null;
  }
  function armDragPoll(event) {
    if (event && event.button !== undefined && event.button !== 0) return;
    const xy = pointerXY(event);
    if (!xy) return;
    dragArm = { x: xy[0], y: xy[1] };
  }
  function maybeStartDragPollFromMove(gd, event) {
    if (!dragArm || dragPollActive) return;
    const xy = pointerXY(event);
    if (!xy) return;
    const dx = xy[0] - dragArm.x;
    const dy = xy[1] - dragArm.y;
    if (Math.hypot(dx, dy) < DRAG_POLL_THRESHOLD_PX) return;
    startDragPoll(gd);
  }
  function clearDragArm() {
    dragArm = null;
  }
  function cancelDragPoll() {
    dragPollActive = false;
    if (dragPollRaf !== null) {
      if (window.cancelAnimationFrame) window.cancelAnimationFrame(dragPollRaf);
      else window.clearTimeout(dragPollRaf);
      dragPollRaf = null;
    }
  }
  function stopDragPoll(gd) {
    const wasPolling = dragPollActive;
    const armed = !!dragArm;
    cancelDragPoll();
    /* A pointer-down that never crossed the poll threshold still rotates
       the GL camera. Wheel zoom also commits layout.scene.camera late.
       Finish from the displayed camera so the compass does not stay on
       the pre-gesture orientation. */
    if (!wasPolling && !armed) return;
    const finalCamera = displayedSceneCamera(gd) || liveSceneCamera(gd);
    if (wasPolling && window.MatterVisOrtepOrbit) window.MatterVisOrtepOrbit.finish(gd, finalCamera);
    redrawCompass(gd, finalCamera, true);
  }
  let wheelStopTimer = null;
  function pulseDragPollOnWheel(gd) {
    startDragPoll(gd, true);
    if (wheelStopTimer !== null) clearTimeout(wheelStopTimer);
    wheelStopTimer = setTimeout(function () {
      wheelStopTimer = null;
      stopDragPoll(gd);
    }, 250);
  }

  /* Strip Python compass decorations whenever a layout generation puts
     them back. Identity of the graph div is not enough: Plotly.react
     reuses the same div and can restore annotations. */
  function layoutHasCompass(gd) {
    if (!gd || !gd.layout) return false;
    const annotations = Array.isArray(gd.layout.annotations) ? gd.layout.annotations : [];
    const shapes = Array.isArray(gd.layout.shapes) ? gd.layout.shapes : [];
    return annotations.some(function (a) { return a && a.name === COMPASS_ITEM_NAME; })
      || shapes.some(function (s) { return s && s.name === COMPASS_ITEM_NAME; });
  }
  function stripPlotlyCompassOnce(gd) {
    if (!gd || gd.__mvCompassStripping || !layoutHasCompass(gd)) return;
    if (!window.Plotly || typeof window.Plotly.relayout !== "function") return;
    if (window.__mv_compass_diag) window.__mv_compass_diag.strip_attempts += 1;
    const annotations = Array.isArray(gd.layout.annotations) ? gd.layout.annotations : [];
    const shapes = Array.isArray(gd.layout.shapes) ? gd.layout.shapes : [];
    const filteredAnn = annotations.filter(function (a) { return !(a && a.name === COMPASS_ITEM_NAME); });
    const filteredShapes = shapes.filter(function (s) { return !(s && s.name === COMPASS_ITEM_NAME); });
    gd.__mvCompassStripping = true;
    try {
      const result = window.Plotly.relayout(gd, { annotations: filteredAnn, shapes: filteredShapes });
      if (result && typeof result.finally === "function") {
        result.finally(function () { gd.__mvCompassStripping = false; });
      } else {
        gd.__mvCompassStripping = false;
      }
      if (window.__mv_compass_diag) window.__mv_compass_diag.strip_completed += 1;
    } catch (err) {
      gd.__mvCompassStripping = false;
    }
  }

  /* One binding owns the compass listeners of the mounted graph div.
   *
   * The window-level move/up/blur/resize handlers close over that graph.
   * When Dash replaces or unmounts the `.js-plotly-plot` div, the binding
   * is disposed: every DOM listener it added is removed, its Plotly event
   * handlers are removed, its first-paint timer is cleared, and a drag
   * poll, wheel pulse or coalesced redraw still holding the old graph is
   * cancelled. Each handler also checks the binding is live, so an old
   * graph's handler does nothing even where removal is unavailable.
   * Plotly.react reuses the same div across scene switches, so a switch
   * keeps one binding. WebGL contexts stay with Plotly's own lifecycle
   * (dcc.Graph purges its plot on unmount). */
  let compassBinding = null;
  function compassCensus() {
    const census = window.__mvCensus = window.__mvCensus || {socketsOpened: 0, socketsOpen: 0, compassBinds: 0};
    census.compassBinds = Number(census.compassBinds || 0);
    census.compassBindingsLive = Number(census.compassBindingsLive || 0);
    census.compassDisposals = Number(census.compassDisposals || 0);
    census.compassListeners = Number(census.compassListeners || 0);
    return census;
  }
  function cancelScheduledRedraw(gd) {
    if (scheduled === null || (gd && scheduledGd !== gd)) return;
    if (window.requestAnimationFrame) {
      if (window.cancelAnimationFrame) window.cancelAnimationFrame(scheduled);
    } else {
      window.clearTimeout(scheduled);
    }
    scheduled = null;
    scheduledGd = null;
    scheduledCamera = null;
  }
  function disposeCompassBinding(reason) {
    const binding = compassBinding;
    if (!binding) return false;
    compassBinding = null;
    binding.live = false;
    const gd = binding.gd;
    const census = compassCensus();
    binding.listeners.forEach(function (entry) {
      try { entry.target.removeEventListener(entry.type, entry.handler, entry.options); } catch (_) {}
    });
    census.compassListeners = Math.max(0, census.compassListeners - binding.listeners.length);
    binding.listeners.length = 0;
    if (gd && typeof gd.removeListener === "function") {
      binding.plotly.forEach(function (entry) {
        try { gd.removeListener(entry.name, entry.handler); } catch (_) {}
      });
    }
    binding.plotly.length = 0;
    if (binding.firstPaintTimer !== null) {
      clearTimeout(binding.firstPaintTimer);
      binding.firstPaintTimer = null;
    }
    if (wheelStopTimer !== null) {
      clearTimeout(wheelStopTimer);
      wheelStopTimer = null;
    }
    cancelDragPoll();
    clearDragArm();
    cancelScheduledRedraw(gd);
    binding.gd = null;
    census.compassBindingsLive = Math.max(0, census.compassBindingsLive - 1);
    census.compassDisposals += 1;
    if (window.__mv_compass_diag) window.__mv_compass_diag.last_dispose_reason = reason || null;
    return true;
  }

  function maybeAttach(gd) {
    if (window.__mv_compass_diag) window.__mv_compass_diag.maybe_attach_called += 1;
    if (!gd) {
      if (window.__mv_compass_diag) window.__mv_compass_diag.last_attach_skip_reason = "no_gd";
      return;
    }
    if (compassBinding && compassBinding.gd === gd) {
      if (window.__mv_compass_diag) window.__mv_compass_diag.last_attach_skip_reason = "already_attached";
      return;
    }
    if (typeof gd.on !== "function") {
      if (window.__mv_compass_diag) window.__mv_compass_diag.last_attach_skip_reason = "no_gd_on";
      return;
    }
    disposeCompassBinding("replaced");
    const binding = {gd: gd, live: true, listeners: [], plotly: [], firstPaintTimer: null};
    compassBinding = binding;
    const census = compassCensus();
    census.compassBinds += 1;
    census.compassBindingsLive += 1;
    if (window.__mv_compass_diag) window.__mv_compass_diag.maybe_attach_attached += 1;

    function onPlotly(name, handler) {
      const wrapped = function (eventData) { if (binding.live) handler(eventData); };
      gd.on(name, wrapped);
      binding.plotly.push({name: name, handler: wrapped});
    }
    function listen(target, type, handler, options) {
      if (!target || typeof target.addEventListener !== "function") return;
      const wrapped = function (event) { if (binding.live) handler(event); };
      target.addEventListener(type, wrapped, options);
      binding.listeners.push({target: target, type: type, handler: wrapped, options: options});
      census.compassListeners += 1;
    }

    /* Plotly events: mouseup commit and (when emitted) per-frame
       drag updates. Both go to scheduleRedraw which coalesces. */
    onPlotly("plotly_relayout", function (eventData) { scheduleRedraw(gd, cameraFromRelayout(eventData)); });
    onPlotly("plotly_relayouting", function (eventData) { scheduleRedraw(gd, cameraFromRelayout(eventData)); });
    onPlotly("plotly_afterplot", function () {
      if (window.MatterVisOrtepOrbit) window.MatterVisOrtepOrbit.reconcile(gd, dragPollActive);
      redrawCompass(gd, null, true);
    });

    /* DOM-level drag arming. Window-level mouseup so we still
       disarm if the user releases outside the graph div. */
    const onMouseDown = function (event) { armDragPoll(event); };
    const onMouseMove = function (event) { maybeStartDragPollFromMove(gd, event); };
    const onMouseUp = function () { stopDragPoll(gd); clearDragArm(); };
    const onPointerCancel = function () { stopDragPoll(gd); clearDragArm(); };
    const onWheel = function () { pulseDragPollOnWheel(gd); };
    listen(gd, "mousedown", onMouseDown);
    listen(gd, "pointerdown", onMouseDown);
    listen(gd, "wheel", onWheel, { passive: true });
    listen(window, "mousemove", onMouseMove);
    listen(window, "pointermove", onMouseMove);
    listen(window, "mouseup", onMouseUp);
    listen(window, "pointerup", onMouseUp);
    listen(window, "blur", onPointerCancel);
    listen(window, "pointercancel", onPointerCancel);
    /* Resize redraw: SVG viewBox tracks the wrapper rect. */
    listen(window, "resize", function () { scheduleRedraw(gd, null); });

    /* First-paint: strip Plotly compass, then draw SVG. The strip
       runs through Plotly.relayout exactly ONCE; that one relayout
       happens before any drag, so it cannot interfere with a live
       rotation. */
    binding.firstPaintTimer = setTimeout(function () {
      binding.firstPaintTimer = null;
      if (!binding.live) return;
      stripPlotlyCompassOnce(gd);
      redrawCompass(gd, null, false);
    }, 0);
  }

  /* Attach to the mounted graph, or dispose the binding when its graph
     left the document and no graph replaced it. */
  function tick() {
    const gd = graphDiv();
    if (compassBinding && compassBinding.gd && compassBinding.gd !== gd &&
        compassBinding.gd.isConnected === false) {
      disposeCompassBinding("unmounted");
    }
    maybeAttach(gd);
  }

  let scopedObserver = null;
  let bodyObserver = null;
  let attachRetryTimer = null;
  let attachRetryDeadline = 0;
  function attachRetryTick() {
    attachRetryTimer = null;
    const before = window.__mv_compass_diag ? window.__mv_compass_diag.maybe_attach_attached : -1;
    tick();
    const after = window.__mv_compass_diag ? window.__mv_compass_diag.maybe_attach_attached : -1;
    if (after > before) {
      /* Schedule one more redraw a tick later so the gl3d scene's
         _scene is fully built before we sample its camera. */
      setTimeout(function () { redrawCompass(graphDiv(), null, false); }, 200);
      return;
    }
    /* Already bound to the mounted graph: nothing left to wait for. */
    if (compassBinding && compassBinding.gd && compassBinding.gd === graphDiv()) return;
    if (Date.now() > attachRetryDeadline) return;
    attachRetryTimer = window.setTimeout(attachRetryTick, 200);
  }
  function startAttachRetry() {
    attachRetryDeadline = Date.now() + 15000;
    if (attachRetryTimer === null) attachRetryTick();
  }
  function bindObservers() {
    const root = graphRoot();
    if (root) {
      if (bodyObserver) { bodyObserver.disconnect(); bodyObserver = null; }
      /* A replaced #crystal-graph wrapper needs a new observer; the old
         one would watch a detached subtree forever. */
      if (scopedObserver && scopedObserver.__mvRoot !== root) {
        scopedObserver.disconnect();
        scopedObserver = null;
      }
      if (!scopedObserver) {
        scopedObserver = new MutationObserver(function () {
          tick();
          /* On any DOM mutation in the graph wrapper (Dash callback,
             scene swap, ...) we need to re-strip and re-draw because
             Plotly may have reinjected the compass annotations. */
          const gd = graphDiv();
          stripPlotlyCompassOnce(gd);
          scheduleRedraw(gd, null);
        });
        scopedObserver.__mvRoot = root;
        scopedObserver.observe(root, { childList: true, subtree: true });
      }
      startAttachRetry();
      return;
    }
    if (scopedObserver) {
      scopedObserver.disconnect();
      scopedObserver = null;
    }
    tick();
    if (!bodyObserver) {
      bodyObserver = new MutationObserver(function () {
        if (graphRoot()) bindObservers();
      });
      bodyObserver.observe(document.body, { childList: true, subtree: true });
    }
  }
  /* The page's rebind pass calls this. It is cheap when the wrapper and
     graph are unchanged. */
  function syncCompassMount() {
    const root = graphRoot();
    if (!root || !scopedObserver || scopedObserver.__mvRoot !== root) {
      bindObservers();
      return;
    }
    tick();
  }

  /* Explicit bridge used by view_compass.js. */
  window.MatterVisCompass = {
    redraw: function (gd, camera, preferLive) { redrawCompass(gd, camera, preferLive); },
    clear: function () {
      var root = graphRoot();
      var svg = root ? root.querySelector("#" + SVG_LAYER_ID) : null;
      if (svg) clearSvg(svg);
    },
    strip: function (gd) { stripPlotlyCompassOnce(gd); },
    sync: syncCompassMount,
    dispose: function () { return disposeCompassBinding("external"); },
    bound: function () { return compassBinding ? compassBinding.gd : null; },
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bindObservers);
  } else {
    bindObservers();
  }
})();
