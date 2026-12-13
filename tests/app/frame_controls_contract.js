// Executable contract for frontend/assets/frame_controls.js.
// Source frames are stored structures, not Plotly paint frames.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const root = {};
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), {window: root});
const api = root.MatterVisFrameControls;
// Values built inside the VM have their own prototypes; compare as JSON.
const plain = (value) => JSON.parse(JSON.stringify(value === undefined ? null : value));
const same = (actual, expected) => assert.deepEqual(plain(actual), plain(expected));

const store = {scene_id: 's1', index: 2, count: 5, kind: 'trajectory'};
const decide = (extra) => api.decide(Object.assign(
  {store, request: null, ack: null, playing: false, painted: true, now: 1000}, extra));

// A manual pick sends one request and pauses playback.
same(decide({trigger: 'source-frame-slider', slider: 4, playing: true}),
  {request: {scene_id: 's1', index: 4, seq: 1}, playing: false});
// The committed frame, an out-of-range index and a fraction are not requests.
same(decide({trigger: 'source-frame-slider', slider: 2}), {playing: false});
same(decide({trigger: 'source-frame-input', input: 9}), {playing: false});
same(decide({trigger: 'source-frame-input', input: '1.5'}), {playing: false});
// The same pick while its request is still in flight is not sent twice.
const inFlight = {scene_id: 's1', index: 4, seq: 3};
same(decide({trigger: 'source-frame-slider', slider: 4, request: inFlight, ack: {seq: 2, ok: true}}),
  {playing: false});

// Play waits for the first tick; a tick advances one source frame.
same(decide({trigger: 'source-frame-play'}), {playing: true});
same(decide({trigger: 'source-frame-timer', playing: true}),
  {request: {scene_id: 's1', index: 3, seq: 1}, playing: true});
// A tick without playback does nothing.
same(decide({trigger: 'source-frame-timer'}), {playing: false});

// Throttle: an unacknowledged request blocks the next tick.
const sent = {scene_id: 's1', index: 3, seq: 4};
same(decide({trigger: 'source-frame-timer', playing: true, request: sent,
  ack: {seq: 3, ok: true, scene_id: 's1', index: 2}}), {playing: true});
// Acknowledged but not drawn yet: wait for the canvas.
const ack = {seq: 4, ok: true, scene_id: 's1', index: 3, geometry_version: 7};
same(decide({trigger: 'source-frame-timer', playing: true, request: sent, ack, painted: false}),
  {playing: true});
// Drawn: the next frame follows the acknowledged index, not the older panel copy.
same(decide({trigger: 'source-frame-timer', playing: true, request: sent, ack}),
  {request: {scene_id: 's1', index: 4, seq: 5}, playing: true});

// The last frame stops playback; Play there restarts at index 0.
const last = {scene_id: 's1', index: 4, seq: 6};
const lastAck = {seq: 6, ok: true, scene_id: 's1', index: 4, geometry_version: 8};
same(decide({trigger: 'source-frame-timer', playing: true, request: last, ack: lastAck}),
  {playing: false});
same(decide({trigger: 'source-frame-play', request: last, ack: lastAck}),
  {request: {scene_id: 's1', index: 0, seq: 7}, playing: true});
// A failed load stops playback; Play while playing pauses.
same(decide({trigger: 'source-frame-timer', playing: true, request: last,
  ack: {seq: 6, ok: false, scene_id: 's1'}}), {playing: false});
same(decide({trigger: 'source-frame-play', playing: true}), {playing: false});

// Mercury documents select stored structures but never play.
const documentStore = Object.assign({}, store, {kind: 'document'});
same(decide({trigger: 'source-frame-play', store: documentStore}), {playing: false});
same(decide({trigger: 'source-frame-timer', playing: true, store: documentStore}), {playing: false});
assert.equal(decide({trigger: 'source-frame-slider', slider: 0, store: documentStore}).request.index, 0);

// Another scene or a single-frame panel stops playback.
same(decide({trigger: 'source-frame-timer', playing: true,
  request: {scene_id: 'other', index: 1, seq: 1}, ack: {seq: 1, ok: true, scene_id: 'other', index: 1}}),
  {playing: false});
same(decide({trigger: 'source-frame-timer', playing: true, store: null}), {playing: false});
same(decide({trigger: 'source-frame-timer', playing: true,
  store: Object.assign({}, store, {count: 1})}), {playing: false});

// The paint gate reads the committed geometry clock from the mounted figure.
function documentWith(meta) {
  const gd = {layout: {meta}};
  const host = {classList: {contains: () => false}, querySelector: () => gd};
  return {getElementById: (id) => (id === 'crystal-graph' ? host : null)};
}
const paintAck = {seq: 11, ok: true, scene_id: 's1', geometry_version: 5};
assert.equal(api.painted(paintAck, 0, documentWith({mattervis_render: {scene_id: 's1', geometry_version: 4}})), false);
assert.equal(api.painted(paintAck, 10, documentWith({mattervis_render: {scene_id: 's1', geometry_version: 5}})), true);
assert.equal(api.painted(paintAck, 20,
  documentWith(JSON.stringify({mattervis_render: {scene_id: 'other', geometry_version: 9}}))), false);
// The wait is bounded.
assert.equal(api.painted(paintAck, api.PAINT_WAIT_LIMIT_MS + 1, documentWith(null)), true);
assert.equal(api.painted(null, 0, documentWith(null)), true);

// drive(): Dash's no_update sentinel and the Play label follow the decision.
const skip = {skip: true};
root.dash_clientside = {no_update: skip, callback_context: {triggered: [{prop_id: 'source-frame-play.n_clicks'}]}};
root.document = documentWith(null);
same(api.drive(2, 2, store, null, null, true), [skip, false, 'Pause']);
root.dash_clientside.callback_context.triggered = [
  {prop_id: 'source-frame-slider.value'}, {prop_id: 'source-frame-input.value'}];
same(api.drive(2, 2, store, null, null, true), [skip, skip, skip]);
same(api.drive(3, 2, store, null, null, false), [{scene_id: 's1', index: 3, seq: 1}, true, 'Play']);

console.log('source frame controller contracts passed');
