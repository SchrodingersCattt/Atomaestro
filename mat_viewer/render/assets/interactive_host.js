/* Host API for MatterVis interactive HTML.
 *
 * Complete documents run this after Plotly.newPlot, with ``{plot_id}``
 * replaced. A host page loads this file once, then each fragment calls
 * ``MatterVis.mount`` with a prepared export payload.
 *
 * ``setCamera`` accepts the camera record the Plotly adapter already
 * wrote (eye, center, up, projection, and deterministic axis ranges).
 * ``setStructure`` and a styled ``setStyle`` accept
 * ``mattervis.interactive-export/v1``, not a bare trace list.
 * A partial ``setStyle`` only toggles background and trace roles that
 * are already in the scene: ``show_cell``, ``show_labels``, ``show_axes``.
 */
(function (root) {
  "use strict";

  var EXPORT_SCHEMA = "mattervis.interactive-export/v1";
  var CAMERA_SCHEMA = "mattervis.plotly-camera/v1";
  var STYLE_SCHEMA = "mattervis.display-style/v1";
  var SELECTION_SCHEMA = "mattervis.selection/v1";
  var PARTIAL_STYLE_KEYS = {
    schema: true,
    background: true,
    show_cell: true,
    show_labels: true,
    show_axes: true,
  };
  var ROLE_FLAGS = {
    show_cell: {unit_cell: true, cell: true},
    show_labels: {atom_label: true, label: true, labels: true},
    show_axes: {axes: true, "axes-shafts": true, "axes-labels": true},
  };
  var viewers = Object.create(null);
  var elements = new WeakMap();

  function plotly() {
    var lib = root.Plotly;
    if (!lib || typeof lib.newPlot !== "function") {
      throw new Error("Plotly.js is not loaded");
    }
    return lib;
  }

  function asPromise(value) {
    if (value && typeof value.then === "function") return value;
    return Promise.resolve(value);
  }

  function enqueue(handle, fn) {
    var run = (handle._tail || Promise.resolve()).then(function () {
      if (handle._disposed) return handle;
      return fn();
    });
    handle._tail = run.then(function (value) {
      return value;
    }, function () {
      return null;
    });
    return run;
  }

  function clone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function isExportPayload(value) {
    return Boolean(value) && !Array.isArray(value) && value.schema === EXPORT_SCHEMA;
  }

  function assertExport(payload) {
    if (Array.isArray(payload) || (payload && Array.isArray(payload.data) && !payload.schema)) {
      throw new Error(
        "setStructure expects a prepared MatterVis export payload, not a trace list"
      );
    }
    if (!isExportPayload(payload)) {
      throw new Error("setStructure expects schema " + EXPORT_SCHEMA);
    }
    if (
      !payload.figure ||
      !Array.isArray(payload.figure.data) ||
      !payload.figure.layout ||
      typeof payload.figure.layout !== "object"
    ) {
      throw new Error("prepared export payload is missing figure data and layout");
    }
    return payload;
  }

  function finiteVector(value, name) {
    var source = value;
    if (value && !Array.isArray(value)) {
      source = [value.x, value.y, value.z];
    }
    if (!Array.isArray(source) || source.length !== 3) {
      throw new Error("camera " + name + " must have x, y, and z");
    }
    var out = {x: Number(source[0]), y: Number(source[1]), z: Number(source[2])};
    if (![out.x, out.y, out.z].every(Number.isFinite)) {
      throw new Error("camera " + name + " must be finite");
    }
    return out;
  }

  function finiteRange(value, name) {
    if (!Array.isArray(value) || value.length !== 2) {
      throw new Error("camera range " + name + " must be a pair");
    }
    var pair = [Number(value[0]), Number(value[1])];
    if (!pair.every(Number.isFinite)) {
      throw new Error("camera range " + name + " must be finite");
    }
    return pair;
  }

  function assertCamera(camera) {
    if (!camera || Array.isArray(camera) || camera.schema !== CAMERA_SCHEMA) {
      throw new Error("setCamera expects schema " + CAMERA_SCHEMA);
    }
    var projection = camera.projection;
    if (projection && typeof projection === "object") projection = projection.type;
    if (projection !== "orthographic" && projection !== "perspective") {
      throw new Error("camera projection must be orthographic or perspective");
    }
    if (!camera.ranges) throw new Error("camera record is missing axis ranges");
    return {
      schema: CAMERA_SCHEMA,
      eye: finiteVector(camera.eye, "eye"),
      center: finiteVector(camera.center, "center"),
      up: finiteVector(camera.up, "up"),
      projection: projection,
      ranges: {
        x: finiteRange(camera.ranges.x, "x"),
        y: finiteRange(camera.ranges.y, "y"),
        z: finiteRange(camera.ranges.z, "z"),
      },
    };
  }

  function assertPartialStyle(style) {
    if (!style || Array.isArray(style) || style.schema !== STYLE_SCHEMA) {
      throw new Error("setStyle expects schema " + STYLE_SCHEMA);
    }
    Object.keys(style).forEach(function (key) {
      if (!PARTIAL_STYLE_KEYS[key]) {
        throw new Error(
          "changing " + key + " requires a prepared interactive export payload"
        );
      }
    });
    ["show_cell", "show_labels", "show_axes"].forEach(function (key) {
      if (style[key] !== undefined && typeof style[key] !== "boolean") {
        throw new Error(key + " must be a boolean");
      }
    });
    if (style.background !== undefined && typeof style.background !== "string") {
      throw new Error("background must be a colour string");
    }
    return style;
  }

  function containerSize(element) {
    var width = element.clientWidth || 0;
    var height = element.clientHeight || 0;
    if ((width < 1 || height < 1) && element.parentElement) {
      width = element.parentElement.clientWidth || width;
      height = element.parentElement.clientHeight || height;
    }
    return {width: width, height: height};
  }

  function shown(element) {
    var size = containerSize(element);
    return size.width >= 1 && size.height >= 1;
  }

  function applyContainerSize(layout, element) {
    var size = containerSize(element);
    if (size.width < 1 || size.height < 1) return layout;
    layout.width = size.width;
    layout.height = size.height;
    layout.autosize = true;
    return layout;
  }

  function applyCameraToLayout(layout, camera) {
    var scene = layout.scene || (layout.scene = {});
    scene.camera = {
      eye: camera.eye,
      center: camera.center,
      up: camera.up,
      projection: {type: camera.projection},
    };
    scene.xaxis = Object.assign({}, scene.xaxis, {
      range: camera.ranges.x.slice(),
      autorange: false,
    });
    scene.yaxis = Object.assign({}, scene.yaxis, {
      range: camera.ranges.y.slice(),
      autorange: false,
    });
    scene.zaxis = Object.assign({}, scene.zaxis, {
      range: camera.ranges.z.slice(),
      autorange: false,
    });
    return layout;
  }

  function refreshCompass(gd) {
    if (!gd) return;
    var attach = root.__mattervisAttachStandaloneCompass;
    if (gd.dataset && gd.dataset.mvStandaloneCompass === "1") {
      if (typeof gd.__mvStandaloneCompassRedraw === "function") {
        gd.__mvStandaloneCompassRedraw();
      }
      return;
    }
    if (typeof attach === "function") attach(gd);
  }

  function styleFromElement(element) {
    var meta = element && element.layout && element.layout.meta;
    if (meta && meta.mattervis_style && meta.mattervis_style.schema === STYLE_SCHEMA) {
      return clone(meta.mattervis_style);
    }
    return {schema: STYLE_SCHEMA};
  }

  function remember(handle) {
    elements.set(handle.element, handle);
    if (handle.id) viewers[handle.id] = handle;
    return handle;
  }

  // Keep host events small. A mesh vertex is not an atom index. Only the
  // explicit atom selection record supplies an index in the source structure.
  function selection(handle, point) {
    var meta = (point.data && point.data.meta) || {};
    var record = point.customdata;
    var atom = Array.isArray(record) && record[0] === "atom";
    return Object.freeze({
      schema: SELECTION_SCHEMA,
      viewer: handle.id,
      role: atom ? "atom" : (typeof meta.mv_role === "string" ? meta.mv_role : null),
      id: atom ? (typeof record[6] === "string" ? record[6] : null)
               : (typeof meta.mv_id === "string" ? meta.mv_id : null),
      sourceIndex: atom && Number.isSafeInteger(record[7]) && record[7] >= 0 ? record[7] : null,
      trace: Number.isSafeInteger(point.curveNumber) ? point.curveNumber : null,
      point: Number.isSafeInteger(point.pointNumber) ? point.pointNumber : null,
    });
  }

  function listen(handle) {
    var element = handle.element;
    if (typeof element.on !== "function" || handle._click) return;
    handle._click = function (event) {
      var point = event && event.points && event.points[0];
      if (!point || handle._disposed) return;
      var detail = selection(handle, point);
      if (typeof element.dispatchEvent === "function" && typeof root.CustomEvent === "function") {
        element.dispatchEvent(new root.CustomEvent("mattervis.select", {detail: detail, bubbles: true}));
      }
      handle._subscribers.forEach(function (listener) { listener(detail); });
    };
    element.on("plotly_click", handle._click);
  }

  function createHandle(element, payload, mounted) {
    var handle = {
      id: element && element.id ? element.id : "",
      element: element,
      payload: payload || null,
      style: (payload && payload.style) ? clone(payload.style) : styleFromElement(element),
      mounted: Boolean(mounted),
      observer: null,
      _width: 0,
      _height: 0,
      _resizing: false,
      _subscribers: new Set(),
    };
    handle.onSelect = function (listener) {
      if (typeof listener !== "function") throw new TypeError("onSelect expects a function");
      if (!handle._disposed) handle._subscribers.add(listener);
      return function () { handle._subscribers.delete(listener); };
    };
    handle.setCamera = function (camera) {
      return enqueue(handle, function () { return setCamera(handle, camera); });
    };
    handle.setStructure = function (next) {
      return enqueue(handle, function () { return setStructure(handle, next); });
    };
    handle.setStyle = function (style) {
      return enqueue(handle, function () { return setStyle(handle, style); });
    };
    handle.resize = function () {
      return enqueue(handle, function () { return handle.mounted ? resize(handle) : show(handle); });
    };
    handle.dispose = function () {
      return enqueue(handle, function () {
        handle._disposed = true;
        return dispose(handle);
      });
    };
    return remember(handle);
  }

  function roleIndices(data, roles) {
    var indices = [];
    for (var index = 0; index < data.length; index += 1) {
      var meta = data[index] && data[index].meta;
      var role = meta && meta.mv_role;
      if (roles[role]) indices.push(index);
    }
    return indices;
  }

  function applyVisibility(handle, style) {
    var data = handle.mounted
      ? (handle.element.data || [])
      : (((handle.payload || {}).figure || {}).data || []);
    var updates = [];
    Object.keys(ROLE_FLAGS).forEach(function (flag) {
      if (typeof style[flag] !== "boolean") return;
      var indices = roleIndices(data, ROLE_FLAGS[flag]);
      if (!indices.length) return;
      updates.push({indices: indices, visible: style[flag]});
    });
    if (!handle.mounted) {
      updates.forEach(function (update) {
        update.indices.forEach(function (index) {
          data[index].visible = update.visible;
        });
      });
      return Promise.resolve(handle);
    }
    var chain = Promise.resolve();
    updates.forEach(function (update) {
      chain = chain.then(function () {
        return asPromise(plotly().restyle(
          handle.element,
          {visible: update.visible},
          update.indices
        ));
      });
    });
    return chain.then(function () { return handle; });
  }

  function applyBackground(handle, color) {
    if (typeof color !== "string") return Promise.resolve(handle);
    var layout = handle.mounted
      ? handle.element.layout
      : (((handle.payload || {}).figure || {}).layout);
    if (layout) {
      layout.paper_bgcolor = color;
      layout.plot_bgcolor = color;
    }
    if (!handle.mounted) return Promise.resolve(handle);
    return asPromise(plotly().relayout(handle.element, {
      paper_bgcolor: color,
      plot_bgcolor: color,
    })).then(function () { return handle; });
  }

  function setCamera(handle, camera) {
    var record = assertCamera(camera);
    if (handle.payload && handle.payload.figure && handle.payload.figure.layout) {
      applyCameraToLayout(handle.payload.figure.layout, record);
      handle.payload.camera = record;
    }
    if (!handle.mounted) return Promise.resolve(handle);
    return asPromise(plotly().relayout(handle.element, {
      "scene.camera.eye": record.eye,
      "scene.camera.center": record.center,
      "scene.camera.up": record.up,
      "scene.camera.projection": {type: record.projection},
      "scene.xaxis.range": record.ranges.x,
      "scene.yaxis.range": record.ranges.y,
      "scene.zaxis.range": record.ranges.z,
      "scene.xaxis.autorange": false,
      "scene.yaxis.autorange": false,
      "scene.zaxis.autorange": false,
    })).then(function () {
      refreshCompass(handle.element);
      return handle;
    });
  }

  function setStructure(handle, payload) {
    var next = clone(assertExport(payload));
    handle.payload = next;
    if (next.style && next.style.schema === STYLE_SCHEMA) handle.style = next.style;
    if (!handle.mounted) return Promise.resolve(handle);
    var layout = applyContainerSize(clone(next.figure.layout), handle.element);
    return asPromise(plotly().react(
      handle.element,
      clone(next.figure.data),
      layout
    )).then(function () {
      refreshCompass(handle.element);
      return handle;
    });
  }

  function setStyle(handle, style) {
    if (isExportPayload(style)) {
      if (!style.style || style.style.schema !== STYLE_SCHEMA) {
        throw new Error(
          "setStyle requires MatterVis display semantics on a prepared export payload"
        );
      }
      return setStructure(handle, style);
    }
    var partial = assertPartialStyle(style);
    handle.style = Object.assign({}, handle.style || {schema: STYLE_SCHEMA}, partial);
    return applyBackground(handle, partial.background).then(function () {
      return applyVisibility(handle, partial);
    });
  }

  function resize(handle) {
    if (!handle.mounted) return Promise.resolve(handle);
    var size = containerSize(handle.element);
    if (size.width < 1 || size.height < 1) return Promise.resolve(handle);
    if (handle._resizing) return Promise.resolve(handle);
    if (handle._width === size.width && handle._height === size.height) {
      refreshCompass(handle.element);
      return Promise.resolve(handle);
    }
    handle._resizing = true;
    handle._width = size.width;
    handle._height = size.height;
    var done = function () {
      handle._resizing = false;
      refreshCompass(handle.element);
      return handle;
    };
    return asPromise(plotly().relayout(handle.element, {
      width: size.width,
      height: size.height,
      autosize: true,
    })).then(function () {
      var plots = plotly().Plots;
      if (plots && typeof plots.resize === "function") {
        return asPromise(plots.resize(handle.element));
      }
      return null;
    }).then(done, function (error) {
      handle._resizing = false;
      throw error;
    });
  }

  function dispose(handle) {
    if (handle.observer && typeof handle.observer.disconnect === "function") {
      handle.observer.disconnect();
    }
    handle.observer = null;
    var element = handle.element;
    if (handle._click && typeof element.removeListener === "function") {
      element.removeListener("plotly_click", handle._click);
    }
    handle._click = null;
    handle._subscribers.clear();
    if (elements.get(element) === handle) elements.delete(element);
    if (element && typeof element.__mvStandaloneCompassDispose === "function") {
      element.__mvStandaloneCompassDispose();
    }
    if (handle.mounted && root.Plotly && typeof root.Plotly.purge === "function") {
      root.Plotly.purge(element);
    }
    handle.mounted = false;
    if (handle.id && viewers[handle.id] === handle) delete viewers[handle.id];
    return handle;
  }

  function watch(handle) {
    if (typeof root.ResizeObserver !== "function" || !handle.element) return;
    var target = handle.element.parentElement || handle.element;
    handle.observer = new root.ResizeObserver(function () {
      return enqueue(handle, function () {
        if (!handle.mounted) return show(handle);
        return resize(handle);
      });
    });
    handle.observer.observe(target);
  }

  function show(handle) {
    if (handle._disposed || handle.mounted || handle._showing || !shown(handle.element)) {
      return Promise.resolve(handle);
    }
    handle._showing = true;
    var payload = assertExport(handle.payload);
    var layout = applyContainerSize(clone(payload.figure.layout), handle.element);
    var size = containerSize(handle.element);
    handle._width = size.width;
    handle._height = size.height;
    return asPromise(plotly().newPlot(
      handle.element,
      clone(payload.figure.data),
      layout,
      {responsive: true}
    )).then(function () {
      handle._showing = false;
      handle.mounted = true;
      listen(handle);
      refreshCompass(handle.element);
      return handle;
    }, function (error) {
      handle._showing = false;
      throw error;
    });
  }

  function mount(target, payload) {
    var element = typeof target === "string" ? root.document.getElementById(target) : target;
    if (!element) throw new Error("MatterVis.mount requires a host element");
    var prepared = clone(assertExport(payload));
    var existing = elements.get(element) || (element.id && viewers[element.id]);
    var handle = createHandle(element, prepared, false);
    // An old newPlot can still be pending. Chain the replacement behind
    // its purge, even when the host did not assign an id.
    if (existing) handle._tail = existing.dispose();
    watch(handle);
    handle.ready = enqueue(handle, function () { return show(handle); });
    return handle;
  }

  function registerPlot(element) {
    if (!element) throw new Error("MatterVis.registerPlot requires a plot element");
    if (elements.has(element)) return elements.get(element);
    if (element.id && viewers[element.id]) return viewers[element.id];
    var handle = createHandle(element, null, true);
    handle.ready = Promise.resolve(handle);
    listen(handle);
    var size = containerSize(element);
    handle._width = size.width;
    handle._height = size.height;
    refreshCompass(element);
    return handle;
  }

  var api = root.MatterVis || {};
  api.schemas = {
    export: EXPORT_SCHEMA,
    camera: CAMERA_SCHEMA,
    style: STYLE_SCHEMA,
    selection: SELECTION_SCHEMA,
  };
  api.mount = mount;
  api.registerPlot = registerPlot;
  api.get = function (id) { return viewers[id] || null; };
  root.MatterVis = api;

  var doc = root.document;
  if (!doc || typeof doc.getElementById !== "function") return;
  var autoId = "{plot_id}";
  if (String(autoId).indexOf("plot_id") !== -1) return;
  var auto = doc.getElementById(autoId);
  if (auto) api.registerPlot(auto);
})(typeof window !== "undefined" ? window : globalThis);
