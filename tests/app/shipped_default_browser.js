/* The app started with shipped defaults draws an orthographic camera at the
 * server's recommended default view. ``expected`` carries the direction and
 * up vector of the shared default function, computed by the Python test. */
module.exports = async function shippedDefault(page, expectedJson) {
  const expected = JSON.parse(expectedJson);
  const read = () => page.evaluate(async () => {
    const gd = document.querySelector("#crystal-graph .js-plotly-plot");
    const scene = gd && gd._fullLayout && gd._fullLayout.scene && gd._fullLayout.scene._scene;
    const meta = gd && gd.layout && gd.layout.meta && gd.layout.meta.mattervis_render;
    if (!scene || !scene.camera || !meta || !meta.scene_id) return null;
    const vec = (value) => value && [0, 1, 2].map((i, k) => Number(
      value[i] !== undefined ? value[i] : value["xyz"[k]]));
    const state = await fetch("/api/v2/state?scene_id=" + encodeURIComponent(meta.scene_id),
      {cache: "no-store"}).then((response) => response.json());
    const radio = document.querySelector("#view-projection input:checked");
    // ``state.camera`` stays empty until a client stores one; the camera
    // endpoint returns the camera the server resolves for the scene.
    const camera = (await fetch("/api/v2/camera?scene_id=" + encodeURIComponent(meta.scene_id),
      {cache: "no-store"}).then((response) => response.json())).camera || {};
    return {
      ortho: !!scene.camera._ortho,
      radio: radio ? radio.value : "",
      stateProjection: state.projection,
      live: {
        eye: vec(scene.camera.eye),
        center: vec(scene.camera.center || (gd._fullLayout.scene.camera || {}).center) || [0, 0, 0],
        up: vec(scene.camera.up || (gd._fullLayout.scene.camera || {}).up),
      },
      server: {eye: vec(camera.eye), center: vec(camera.center) || [0, 0, 0], up: vec(camera.up)},
    };
  });
  const unit = (v) => {
    const n = Math.hypot(v[0], v[1], v[2]);
    return v.map((x) => x / n);
  };
  const toward = (c) => unit([c.eye[0] - c.center[0], c.eye[1] - c.center[1], c.eye[2] - c.center[2]]);
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const deadline = Date.now() + 30000;
  let last = null;
  while (Date.now() < deadline) {
    last = await read().catch(() => null);
    if (last && last.ortho && last.server.eye && last.live.eye) break;
    await page.waitForTimeout(200);
  }
  const text = JSON.stringify(last);
  if (!last) throw new Error("no live camera " + text);
  if (!last.ortho) throw new Error("initial camera is not orthographic " + text);
  if (last.stateProjection !== "orthographic") throw new Error("server projection is not orthographic " + text);
  if (last.radio && last.radio !== "orthographic") throw new Error("projection radio is not orthographic " + text);
  const want = unit(expected.direction);
  const wantUp = unit(expected.up);
  for (const [label, camera, tolerance] of [["server", last.server, 1e-6], ["live", last.live, 1e-4]]) {
    const direction = toward(camera);
    const up = camera.up ? unit(camera.up) : null;
    if (dot(direction, want) < 1 - tolerance) throw new Error(label + " direction differs from the recommended default " + text);
    if (up && dot(up, wantUp) < 1 - tolerance) throw new Error(label + " up differs from the recommended default " + text);
  }
  console.log("shipped default " + text);
};
