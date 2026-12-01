/* Keep the corner lattice compass aligned with a standalone Plotly scene.
 *
 * Static exports intentionally bake a paper-coordinate compass. Interactive
 * HTML uses this sibling SVG instead: it can redraw from the live WebGL
 * camera without calling Plotly.relayout during a drag.
 *
 * ``{plot_id}`` is substituted when this file is a Plotly ``post_script``.
 * A shared helper leaves that token in place and does not auto-attach;
 * ``MatterVis.mount`` calls ``__mattervisAttachStandaloneCompass`` instead.
 */
(function (root) {
  "use strict";

  function attachStandaloneCompass(gd) {
    if (!gd || (gd.dataset && gd.dataset.mvStandaloneCompass === "1")) {
      return gd && gd.__mvStandaloneCompass ? gd.__mvStandaloneCompass : null;
    }
    var doc = gd.ownerDocument || root.document;
    if (!doc) return null;
    var view = doc.defaultView || root;
    if (!view) return null;

    function compassContext() {
      var meta = gd.layout && gd.layout.meta;
      if (typeof meta === "string") {
        try { meta = JSON.parse(meta); } catch (_) { return null; }
      }
      return meta && meta.compass ? meta.compass : null;
    }

    function currentCompass() {
      var ctx = compassContext();
      if (!ctx || !Array.isArray(ctx.M) || ctx.M.length !== 3) return null;
      return ctx;
    }

    if (!currentCompass()) return null;
    gd.dataset.mvStandaloneCompass = "1";

    var diagnostics = {
      redraws: 0,
      drag_frames: 0,
      relayouts: 0,
    };
    gd.__mvStandaloneCompass = diagnostics;

    function xyz(value, fallback) {
      if (!value) return fallback.slice();
      if (Array.isArray(value)) {
        return [Number(value[0]), Number(value[1]), Number(value[2])];
      }
      function component(raw, defaultValue) {
        if (raw === undefined || raw === null) return defaultValue;
        var parsed = Number(raw);
        return Number.isFinite(parsed) ? parsed : defaultValue;
      }
      return [
        component(value.x, fallback[0]),
        component(value.y, fallback[1]),
        component(value.z, fallback[2]),
      ];
    }

    function cross(a, b) {
      return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
      ];
    }

    function dot(a, b) {
      return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
    }

    function normalise(v) {
      var length = Math.hypot(v[0], v[1], v[2]);
      if (!Number.isFinite(length) || length < 1e-12) return null;
      return [v[0] / length, v[1] / length, v[2] / length];
    }

    function screenBasis(camera) {
      if (!camera || !camera.eye || !camera.up) return null;
      var eye = xyz(camera.eye, [0, 0, 1]);
      var center = xyz(camera.center, [0, 0, 0]);
      var up = xyz(camera.up, [0, 1, 0]);
      var viewDirection = normalise([
        center[0] - eye[0],
        center[1] - eye[1],
        center[2] - eye[2],
      ]);
      if (!viewDirection) return null;
      var right = normalise(cross(viewDirection, up));
      if (!right) return null;
      var screenUp = normalise(cross(right, viewDirection));
      return screenUp ? {right: right, screenUp: screenUp} : null;
    }

    function projectLattice(camera) {
      var ctx = currentCompass();
      if (!ctx) return null;
      var basis = screenBasis(camera);
      if (!basis) return null;
      return ctx.M.map(function (row, index) {
        var vector = [Number(row[0]), Number(row[1]), Number(row[2])];
        if (Array.isArray(ctx.cube_scale) && ctx.cube_scale.length === 3) {
          vector = vector.map(function (value, axis) {
            return value / (Number(ctx.cube_scale[axis]) || 1);
          });
        }
        vector = normalise(vector);
        if (!vector) throw new Error("invalid lattice vector " + index);
        return [dot(vector, basis.right), dot(vector, basis.screenUp)];
      });
    }

    function liveCamera() {
      var fullScene = gd._fullLayout && gd._fullLayout.scene;
      var internal = fullScene && fullScene._scene;
      if (internal && typeof internal.getCamera === "function") {
        try {
          var camera = internal.getCamera();
          if (camera && camera.eye && camera.center && camera.up) return camera;
        } catch (_) {}
      }
      var layoutScene = gd.layout && gd.layout.scene;
      return (
        (layoutScene && layoutScene.camera) ||
        (fullScene && fullScene.camera) ||
        null
      );
    }

    var parent = gd.parentElement || doc.body;
    if (parent && typeof view.getComputedStyle === "function") {
      var position = view.getComputedStyle(parent).position;
      if (!position || position === "static") parent.style.position = "relative";
    }

    var svg = doc.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("data-mattervis-compass", "standalone");
    svg.style.position = "absolute";
    svg.style.pointerEvents = "none";
    svg.style.zIndex = "5";
    if (parent) parent.appendChild(svg);

    function element(name, attributes) {
      var node = doc.createElementNS("http://www.w3.org/2000/svg", name);
      Object.keys(attributes).forEach(function (key) {
        node.setAttribute(key, String(attributes[key]));
      });
      return node;
    }

    function fitSvg() {
      svg.style.left = gd.offsetLeft + "px";
      svg.style.top = gd.offsetTop + "px";
      svg.style.width = gd.clientWidth + "px";
      svg.style.height = gd.clientHeight + "px";
      svg.setAttribute("viewBox", "0 0 " + gd.clientWidth + " " + gd.clientHeight);
    }

    function draw(camera) {
      var ctx = currentCompass();
      if (!ctx || !camera || gd.clientWidth < 1 || gd.clientHeight < 1) {
        if (!ctx && svg.replaceChildren) svg.replaceChildren();
        return;
      }
      var projected;
      try { projected = projectLattice(camera); } catch (_) { return; }
      if (!projected) return;

      fitSvg();
      svg.replaceChildren();
      diagnostics.redraws += 1;

      var labels = ctx.labels || ["a", "b", "c"];
      var colors = ctx.colors || ["#2F2F2F", "#2F2F2F", "#2F2F2F"];
      var anchor = ctx.anchor || [0.10, 0.18];
      var originX = Number(anchor[0]) * gd.clientWidth;
      var originY = (1 - Number(anchor[1])) * gd.clientHeight;
      var pixelLength = Number(ctx.pixel_length || 50);
      var lineWidth = Number(ctx.line_width || 2);
      var labelOffset = Number(ctx.label_pixel_offset || 10);
      var fontSize = Number(ctx.font_size || 14);
      var dotThreshold = Number(ctx.dot_threshold || 0.05);
      var dotRadius = Number(ctx.dot_radius_px || 4);
      var norms = projected.map(function (p) { return Math.hypot(p[0], p[1]); });
      var maxNorm = Math.max.apply(null, norms);
      if (!Number.isFinite(maxNorm) || maxNorm < 1e-8) return;

      svg.appendChild(element("circle", {
        cx: originX, cy: originY, r: 1.4,
        fill: "#2F2F2F", "fill-opacity": 0.75,
      }));

      projected.forEach(function (projection, index) {
        var relative = norms[index] / maxNorm;
        var color = colors[index] || colors[0] || "#2F2F2F";
        var label = labels[index] || String(index + 1);
        if (relative < dotThreshold) {
          svg.appendChild(element("circle", {
            cx: originX, cy: originY, r: dotRadius, fill: color,
          }));
          return;
        }

        var dx = projection[0] * pixelLength / maxNorm;
        var dy = -projection[1] * pixelLength / maxNorm;
        var tipX = originX + dx;
        var tipY = originY + dy;
        var length = Math.hypot(dx, dy);
        var ux = dx / length;
        var uy = dy / length;
        var arrowLength = 7;
        var arrowWidth = 4;
        var baseX = tipX - ux * arrowLength;
        var baseY = tipY - uy * arrowLength;
        var px = -uy;
        var py = ux;

        svg.appendChild(element("line", {
          x1: originX, y1: originY, x2: tipX, y2: tipY,
          stroke: color, "stroke-width": lineWidth, "stroke-linecap": "round",
        }));
        svg.appendChild(element("polygon", {
          points: [
            tipX + "," + tipY,
            (baseX + px * arrowWidth) + "," + (baseY + py * arrowWidth),
            (baseX - px * arrowWidth) + "," + (baseY - py * arrowWidth),
          ].join(" "),
          fill: color,
        }));
        var text = element("text", {
          x: tipX + ux * labelOffset,
          y: tipY + uy * labelOffset,
          fill: color,
          "font-size": fontSize,
          "font-family": "sans-serif",
          "font-style": ctx.italic ? "italic" : "normal",
          "text-anchor": "middle",
          "dominant-baseline": "central",
        });
        text.textContent = label;
        svg.appendChild(text);
      });
    }

    var dragging = false;
    var frame = null;

    function dragFrame() {
      if (!dragging) return;
      diagnostics.drag_frames += 1;
      draw(liveCamera());
      frame = view.requestAnimationFrame(dragFrame);
    }

    function onMouseDown(event) {
      if (event.button !== 0 || dragging) return;
      dragging = true;
      dragFrame();
    }

    function onMouseUp() {
      if (!dragging) return;
      dragging = false;
      if (frame !== null) view.cancelAnimationFrame(frame);
      frame = null;
      draw(liveCamera());
    }

    function onWheel() {
      view.requestAnimationFrame(function () { draw(liveCamera()); });
    }

    function onRelayout() {
      diagnostics.relayouts += 1;
      draw(liveCamera());
    }

    function onAfterPlot() {
      draw(liveCamera());
    }

    function onWindowResize() {
      draw(liveCamera());
    }

    function dispose() {
      gd.removeEventListener("mousedown", onMouseDown);
      view.removeEventListener("mouseup", onMouseUp);
      gd.removeEventListener("wheel", onWheel);
      view.removeEventListener("resize", onWindowResize);
      if (typeof gd.removeListener === "function") {
        gd.removeListener("plotly_relayout", onRelayout);
        gd.removeListener("plotly_afterplot", onAfterPlot);
      }
      if (frame !== null && view.cancelAnimationFrame) {
        view.cancelAnimationFrame(frame);
      }
      frame = null;
      dragging = false;
      if (svg.parentNode) svg.parentNode.removeChild(svg);
      if (gd.dataset) delete gd.dataset.mvStandaloneCompass;
      delete gd.__mvStandaloneCompassRedraw;
      delete gd.__mvStandaloneCompassDispose;
    }

    gd.addEventListener("mousedown", onMouseDown);
    view.addEventListener("mouseup", onMouseUp);
    gd.addEventListener("wheel", onWheel, {passive: true});
    if (typeof gd.on === "function") {
      gd.on("plotly_relayout", onRelayout);
      gd.on("plotly_afterplot", onAfterPlot);
    }
    view.addEventListener("resize", onWindowResize);
    diagnostics.dispose = dispose;
    gd.__mvStandaloneCompassDispose = dispose;
    gd.__mvStandaloneCompassRedraw = function () { draw(liveCamera()); };
    draw(liveCamera());
    return diagnostics;
  }

  root.__mattervisAttachStandaloneCompass = attachStandaloneCompass;

  var doc = root.document;
  if (!doc || typeof doc.getElementById !== "function") return;
  var autoId = "{plot_id}";
  if (String(autoId).indexOf("plot_id") !== -1) return;
  var auto = doc.getElementById(autoId);
  if (auto) attachStandaloneCompass(auto);
})(typeof window !== "undefined" ? window : globalThis);
