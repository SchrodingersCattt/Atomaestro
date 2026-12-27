// Interactive viewer for many small structures on one page.
//
// Atoms and bonds are ray-cast on quads (orthographic), so a scene is a list
// of centres, radii and palette indices, not a mesh. One hidden WebGL2 canvas
// draws for every visible canvas on the page, because browsers cap the number
// of live WebGL contexts.
(() => {
  "use strict";

  const COMMON = `#version 300 es
precision highp float;
`;
  const VIEW = `
uniform mat3 uRotation; uniform vec3 uTarget; uniform vec2 uScale; uniform float uDepth;`;
  const SHADE = `
uniform float uFlat;
vec3 shade(vec3 colour, vec3 normal) {
  if (uFlat > 0.5) return colour * mix(0.5, 1.0, smoothstep(0.42, 0.52, normal.z));
  float diffuse = max(dot(normal, normalize(vec3(-0.35, 0.5, 0.8))), 0.0);
  float glint = pow(max(dot(normal, normalize(vec3(-0.18, 0.26, 0.95))), 0.0), 40.0);
  return colour * (0.42 + 0.62 * diffuse) + 0.22 * glint;
}`;
  const SPHERE_VERTEX = COMMON + VIEW + `
in vec2 corner; in vec4 atom; in vec4 colour;
out vec2 vOffset; flat out vec4 vColour; flat out float vRadius; flat out float vZ;
void main() {
  vec3 p = uRotation * (atom.xyz - uTarget);
  vOffset = corner; vColour = colour; vRadius = atom.w; vZ = p.z;
  gl_Position = vec4((p.xy + corner * atom.w) * uScale, 0.0, 1.0);
}`;
  const SPHERE_FRAGMENT = COMMON + VIEW + SHADE + `
in vec2 vOffset; flat in vec4 vColour; flat in float vRadius; flat in float vZ;
out vec4 result;
void main() {
  float d = dot(vOffset, vOffset);
  if (d > 1.0) discard;
  float h = sqrt(1.0 - d);
  gl_FragDepth = 0.5 - 0.5 * (vZ + vRadius * h) / uDepth;
  result = vec4(shade(vColour.rgb, vec3(vOffset, h)), vColour.a);
}`;
  const BOND_VERTEX = COMMON + VIEW + `
in vec2 corner; in vec4 start; in vec4 end; in vec4 colourA; in vec4 colourB;
out vec2 vPoint; flat out vec4 vA; flat out vec4 vB; flat out vec3 vStart; flat out vec3 vAxis;
flat out float vRadius; flat out float vLength; flat out float vBlend;
void main() {
  vec3 a = uRotation * (start.xyz - uTarget), b = uRotation * (end.xyz - uTarget), d = b - a;
  float flatLength = length(d.xy);
  vec2 along = flatLength > 1e-5 ? d.xy / flatLength : vec2(1.0, 0.0);
  vLength = length(d); vAxis = d / max(vLength, 1e-6);
  vRadius = start.w; vBlend = end.w; vStart = a; vA = colourA; vB = colourB;
  vPoint = mix(a.xy - along * vRadius, b.xy + along * vRadius, corner.x * 0.5 + 0.5)
         + vec2(-along.y, along.x) * vRadius * corner.y;
  gl_Position = vec4(vPoint * uScale, 0.0, 1.0);
}`;
  const BOND_FRAGMENT = COMMON + VIEW + SHADE + `
in vec2 vPoint; flat in vec4 vA; flat in vec4 vB; flat in vec3 vStart; flat in vec3 vAxis;
flat in float vRadius; flat in float vLength; flat in float vBlend;
out vec4 result;
void main() {
  vec3 origin = vec3(vPoint, 0.0) - vStart;
  vec3 u = vec3(0.0, 0.0, 1.0) - vAxis.z * vAxis;
  vec3 w = origin - dot(origin, vAxis) * vAxis;
  float a = dot(u, u), b = dot(u, w), c = dot(w, w) - vRadius * vRadius, h = b * b - a * c;
  if (a < 1e-6 || h < 0.0) discard;
  float t = (sqrt(h) - b) / a, y = dot(origin, vAxis) + t * vAxis.z;
  if (y < 0.0 || y > vLength) discard;
  vec4 colour = vBlend > 0.5 ? mix(vA, vB, y / vLength) : (y < 0.5 * vLength ? vA : vB);
  gl_FragDepth = 0.5 - 0.5 * t / uDepth;
  result = vec4(shade(colour.rgb, (w + t * u) / vRadius), colour.a);
}`;
  const LINE_VERTEX = COMMON + VIEW + `
in vec3 point;
void main() {
  vec3 p = uRotation * (point - uTarget);
  gl_Position = vec4(p.xy * uScale, -p.z / uDepth, 1.0);
}`;
  const LINE_FRAGMENT = COMMON + `
uniform vec4 uColour; out vec4 result;
void main() { result = uColour; }`;

  let shared = null;

  function program(gl, vertex, fragment) {
    const result = gl.createProgram();
    for (const [kind, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
      const shader = gl.createShader(kind);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
        throw new Error(gl.getShaderInfoLog(shader));
      }
      gl.attachShader(result, shader);
    }
    gl.linkProgram(result);
    return result;
  }

  function context() {
    if (shared && !shared.gl.isContextLost()) return shared;
    const canvas = document.createElement("canvas");
    const gl = canvas.getContext("webgl2", {antialias: true, preserveDrawingBuffer: true});
    if (!gl) return null;
    const corners = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, corners);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    shared = {
      canvas, gl, corners,
      sphere: program(gl, SPHERE_VERTEX, SPHERE_FRAGMENT),
      bond: program(gl, BOND_VERTEX, BOND_FRAGMENT),
      line: program(gl, LINE_VERTEX, LINE_FRAGMENT),
    };
    return shared;
  }

  function decode(text, Type) {
    const raw = atob(text);
    const bytes = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    return new Type(bytes.buffer);
  }

  const channels = (hex) => [0, 2, 4, 6].map((i) => parseInt(hex.substr(i, 2), 16) / 255);

  // Vertex arrays for one scene. They belong to one WebGL context.
  function buffers(shared, scene) {
    if (scene.cache && scene.cache.gl === shared.gl) return scene.cache;
    const {gl, corners} = shared;
    const position = decode(scene.points, Int16Array);
    const point = (i) => [0, 1, 2].map((k) => (position[3 * i + k] + 32767) * scene.step + scene.origin[k]);
    const palette = scene.palette.map(channels);
    const atoms = decode(scene.atoms, Uint8Array);
    const ends = decode(scene.bond_ends, scene.wide_index ? Uint32Array : Uint16Array);
    const looks = decode(scene.bond_looks, Uint8Array);
    const solidAtoms = [], clearAtoms = [], solidBonds = [], clearBonds = [];
    for (let i = 0; i < scene.atom_count; i++) {
      const colour = palette[atoms[2 * i]];
      (colour[3] > 0.99 ? solidAtoms : clearAtoms)
        .push(...point(i), scene.radii[atoms[2 * i + 1]], ...colour);
    }
    for (let i = 0; i < scene.bond_count; i++) {
      const a = palette[looks[4 * i]], b = palette[looks[4 * i + 1]];
      (Math.min(a[3], b[3]) > 0.99 ? solidBonds : clearBonds)
        .push(...point(ends[2 * i]), scene.radii[looks[4 * i + 2]],
              ...point(ends[2 * i + 1]), looks[4 * i + 3], ...a, ...b);
    }
    const upload = (target, data, layout, instanced) => {
      const array = gl.createVertexArray();
      gl.bindVertexArray(array);
      if (instanced) {
        gl.bindBuffer(gl.ARRAY_BUFFER, corners);
        const corner = gl.getAttribLocation(target, "corner");
        gl.enableVertexAttribArray(corner);
        gl.vertexAttribPointer(corner, 2, gl.FLOAT, false, 0, 0);
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data), gl.STATIC_DRAW);
      const width = layout.reduce((sum, [, size]) => sum + size, 0);
      let offset = 0;
      for (const [name, size] of layout) {
        const location = gl.getAttribLocation(target, name);
        gl.enableVertexAttribArray(location);
        gl.vertexAttribPointer(location, size, gl.FLOAT, false, width * 4, offset);
        if (instanced) gl.vertexAttribDivisor(location, 1);
        offset += size * 4;
      }
      gl.bindVertexArray(null);
      return {array, count: data.length / width};
    };
    const atomLayout = [["atom", 4], ["colour", 4]];
    const bondLayout = [["start", 4], ["end", 4], ["colourA", 4], ["colourB", 4]];
    let reach = 1;
    for (let i = 0; i < position.length / 3; i++) {
      const p = point(i);
      reach = Math.max(reach, Math.hypot(...p.map((x, k) => x - scene.camera.target[k])));
    }
    scene.cache = {
      gl,
      solidAtoms: upload(shared.sphere, solidAtoms, atomLayout, true),
      clearAtoms: upload(shared.sphere, clearAtoms, atomLayout, true),
      solidBonds: upload(shared.bond, solidBonds, bondLayout, true),
      clearBonds: upload(shared.bond, clearBonds, bondLayout, true),
      lines: scene.lines.map((line) => {
        const packed = decode(line.points, Int16Array);
        const data = Array.from(packed, (v, i) => (v + 32767) * scene.step + scene.origin[i % 3]);
        return {...upload(shared.line, data, [["point", 3]], false), colour: channels(line.colour)};
      }),
      reach: reach + Math.max(0, ...scene.radii),
    };
    return scene.cache;
  }

  function startRotation(scene) {
    const d = scene.camera.direction, u = scene.camera.up;
    return [[u[1] * d[2] - u[2] * d[1], u[2] * d[0] - u[0] * d[2], u[0] * d[1] - u[1] * d[0]], u, d];
  }

  function draw(canvas, scene, view, flat) {
    const shared = context();
    if (!shared) return false;
    const {gl} = shared, data = buffers(shared, scene), {width, height} = canvas;
    if (shared.canvas.width !== width || shared.canvas.height !== height) {
      shared.canvas.width = width;
      shared.canvas.height = height;
    }
    const aspect = width / height, own = scene.camera.width / scene.camera.height;
    const half = scene.camera.half_height * Math.max(1, own / aspect) / view.zoom;
    const target = scene.camera.target.map(
      (t, k) => t - (view.rotation[0][k] * view.pan[0] + view.rotation[1][k] * view.pan[1]) * half);
    const depth = data.reach + Math.hypot(...view.pan) * half;
    const matrix = [];
    for (let column = 0; column < 3; column++) {
      for (let row = 0; row < 3; row++) matrix.push(view.rotation[row][column]);
    }
    const use = (target_program) => {
      const at = (name) => gl.getUniformLocation(target_program, name);
      gl.useProgram(target_program);
      gl.uniformMatrix3fv(at("uRotation"), false, matrix);
      gl.uniform3fv(at("uTarget"), target);
      gl.uniform2f(at("uScale"), 1 / (half * aspect), 1 / half);
      gl.uniform1f(at("uDepth"), depth);
      gl.uniform1f(at("uFlat"), flat ? 1 : 0);
    };
    const instances = (part) => {
      if (!part.count) return;
      gl.bindVertexArray(part.array);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, part.count);
    };
    gl.viewport(0, 0, width, height);
    gl.colorMask(true, true, true, true);
    gl.depthMask(true);
    gl.depthFunc(gl.LESS);
    gl.enable(gl.DEPTH_TEST);
    gl.disable(gl.BLEND);
    gl.clearColor(...channels(scene.background + "ff"));
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    use(shared.sphere); instances(data.solidAtoms);
    use(shared.bond); instances(data.solidBonds);
    use(shared.line);
    for (const line of data.lines) {
      gl.uniform4fv(gl.getUniformLocation(shared.line, "uColour"), line.colour);
      gl.bindVertexArray(line.array);
      gl.drawArrays(gl.LINES, 0, line.count);
    }
    // Translucent parts: lay down the nearest surface first, then blend only
    // that surface, so the picture does not depend on the drawing order.
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    for (const colourPass of [false, true]) {
      gl.colorMask(colourPass, colourPass, colourPass, false);
      gl.depthMask(!colourPass);
      gl.depthFunc(colourPass ? gl.LEQUAL : gl.LESS);
      if (colourPass) gl.enable(gl.BLEND);
      use(shared.bond); instances(data.clearBonds);
      use(shared.sphere); instances(data.clearAtoms);
    }
    canvas.getContext("2d").drawImage(shared.canvas, 0, 0);
    return true;
  }

  const multiply = (a, b) => a.map((row) => [0, 1, 2].map(
    (k) => row[0] * b[0][k] + row[1] * b[1][k] + row[2] * b[2][k]));

  function turned(rotation, dx, dy) {
    const a = dx * 0.008, b = dy * 0.008;
    const yaw = [[Math.cos(a), 0, Math.sin(a)], [0, 1, 0], [-Math.sin(a), 0, Math.cos(a)]];
    const pitch = [[1, 0, 0], [0, Math.cos(b), -Math.sin(b)], [0, Math.sin(b), Math.cos(b)]];
    return multiply(pitch, multiply(yaw, rotation));
  }

  // options: {flat, wheel, onClick}. Returns {setFlat, reset, view, redraw}.
  function mount(canvas, scene, options = {}) {
    const fresh = () => ({rotation: startRotation(scene), zoom: 1, pan: [0, 0]});
    const view = {...fresh(), ...(options.view || {})};
    let flat = Boolean(options.flat), queued = false, travelled = 0;
    const pointers = new Map();
    const redraw = () => {
      if (queued) return;
      queued = true;
      requestAnimationFrame(() => {
        queued = false;
        const ratio = Math.min(window.devicePixelRatio || 1, 2);
        const width = Math.round(canvas.clientWidth * ratio);
        const height = Math.round(canvas.clientHeight * ratio);
        if (!canvas.isConnected || !width || !height) return;
        if (canvas.width !== width || canvas.height !== height) {
          canvas.width = width;
          canvas.height = height;
        }
        if (!draw(canvas, scene, view, flat)) {
          const pen = canvas.getContext("2d");
          pen.font = `${14 * ratio}px sans-serif`;
          pen.fillText("WebGL2 is not available", 10 * ratio, 24 * ratio);
        }
      });
    };
    const reset = () => { Object.assign(view, fresh()); redraw(); };
    const zoom = (factor) => { view.zoom = Math.min(30, Math.max(0.3, view.zoom * factor)); redraw(); };
    canvas.tabIndex = 0;
    canvas.addEventListener("pointerdown", (event) => {
      canvas.setPointerCapture(event.pointerId);
      if (!pointers.size) travelled = 0;
      pointers.set(event.pointerId, [event.clientX, event.clientY]);
    });
    canvas.addEventListener("pointermove", (event) => {
      const before = pointers.get(event.pointerId);
      if (!before) return;
      const now = [event.clientX, event.clientY], dx = now[0] - before[0], dy = now[1] - before[1];
      travelled += Math.hypot(dx, dy);
      if (pointers.size > 1) {
        const other = [...pointers].find(([id]) => id !== event.pointerId)[1];
        const gap = (p) => Math.max(1, Math.hypot(p[0] - other[0], p[1] - other[1]));
        zoom(gap(now) / gap(before));
      } else if (event.shiftKey || event.buttons === 2) {
        view.pan[0] += 2 * dx / canvas.clientHeight;
        view.pan[1] -= 2 * dy / canvas.clientHeight;
      } else {
        view.rotation = turned(view.rotation, dx, dy);
      }
      pointers.set(event.pointerId, now);
      redraw();
    });
    canvas.addEventListener("pointerup", (event) => {
      pointers.delete(event.pointerId);
      if (options.onClick && event.button === 0 && travelled < 4) options.onClick();
    });
    canvas.addEventListener("pointercancel", (event) => pointers.delete(event.pointerId));
    canvas.addEventListener("contextmenu", (event) => event.preventDefault());
    canvas.addEventListener("dblclick", () => { if (!options.onClick) reset(); });
    canvas.addEventListener("keydown", (event) => {
      const step = {ArrowLeft: [-20, 0], ArrowRight: [20, 0], ArrowUp: [0, -20], ArrowDown: [0, 20]}[event.key];
      if (step) { view.rotation = turned(view.rotation, ...step); redraw(); }
      else if (event.key === "+" || event.key === "=") zoom(1.2);
      else if (event.key === "-") zoom(1 / 1.2);
      else if (event.key === "0") reset();
      else if (event.key === "Enter" && options.onClick) options.onClick();
      else return;
      event.preventDefault();
    });
    if (options.wheel) {
      canvas.addEventListener("wheel", (event) => {
        event.preventDefault();
        zoom(Math.exp(-event.deltaY * 0.0015));
      }, {passive: false});
    }
    new ResizeObserver(redraw).observe(canvas);
    redraw();
    return {view, redraw, reset, setFlat(value) { flat = Boolean(value); redraw(); }};
  }

  window.AtomaestroBoard = {mount};
})();
