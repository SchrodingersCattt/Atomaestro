"""Figure-socket disconnect/recover cycles (issue 411).

The ``connectWS`` block of ``mattervis.js`` runs in a Node ``vm`` sandbox
with a fake socket, ``fetch`` and virtual timers, so no test sleeps.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]

_PRELUDE = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1] + '/frontend/assets/mattervis.js', 'utf8');
const begin = source.indexOf('(function connectWS()');
const end = source.indexOf('function ensureSceneTabTooltips', begin);
assert.ok(begin > 0 && end > begin, 'connectWS block not found');

const flush = () => new Promise((resolve) => setImmediate(resolve));
let clock = 0, nextTimer = 1;
const timers = new Map();
async function advance(ms) {
  const stop = clock + ms;
  for (;;) {
    let best = null;
    for (const entry of timers) {
      if (entry[1].at <= stop && (!best || entry[1].at < best[1].at)) best = entry;
    }
    if (!best) break;
    timers.delete(best[0]);
    clock = best[1].at;
    best[1].fn();
    await flush();
  }
  clock = stop;
}

const fetches = [], sockets = [], delivered = [];
class FakeSocket {
  constructor() { this.readyState = 0; this.handlers = {}; sockets.push(this); }
  addEventListener(name, fn) { (this.handlers[name] = this.handlers[name] || []).push(fn); }
  emit(name, event) { (this.handlers[name] || []).forEach((fn) => fn(event || {})); }
  send() {}
  open() { this.readyState = 1; this.emit('open'); }
  frame(seq) { this.emit('message', {data: JSON.stringify({type: 'view_update', seq})}); }
  drop() { this.readyState = 3; this.emit('close'); }
  refuse() { this.emit('error'); this.drop(); }
}
const win = {
  Plotly: {}, WebSocket: FakeSocket, location: {protocol: 'http:', host: 'localhost'},
  MatterVisViewUpdates: {submit: (p) => delivered.push(p.seq)},
  fetch(url) {
    let resolve;
    const promise = new Promise((done) => { resolve = done; });
    fetches.push({url, resolve: () => resolve({ok: true, json: () => Promise.resolve({updates: []})})});
    return promise;
  },
};
const context = {
  window: win, WebSocket: FakeSocket, console, latestFigureSeqByScene: {}, pendingFigureByScene: {},
  setTimeout(fn, ms) { const id = nextTimer++; timers.set(id, {fn, at: clock + Number(ms || 0)}); return id; },
  clearTimeout(id) { timers.delete(id); },
  requestAnimationFrame() { throw new Error('Plotly is present'); },
  noteBuildIdentity() {}, currentSceneId: () => 'A',
};
vm.createContext(context);
vm.runInContext(source.slice(begin, end), context);

const live = () => sockets.filter((s) => s.readyState < 2);
const polls = () => [...timers.values()].filter((t) => String(t.fn).startsWith('function poll')).length;
async function answerAll() {
  while (fetches.length) fetches.shift().resolve();
  await flush();
}
"""


def _run(program: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the frontend regression")
    result = subprocess.run(
        [node, "-e", _PRELUDE + "(async () => {" + program + "})();", str(ROOT)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_ten_disconnect_recover_cycles_keep_one_delivery_path():
    """The first poll is still unanswered when the next drop restarts polling."""
    _run(r"""
let socket = live()[0];
socket.open();
socket.frame(1);
for (let cycle = 0; cycle < 10; cycle += 1) {
  socket.drop();                       // fallback starts; its fetch stays open
  await advance(5000);                 // reconnect
  assert.equal(live().length, 1, 'one socket after cycle ' + cycle);
  socket = live()[0];
  socket.open();
  socket.frame(cycle + 2);             // stops the fallback
  socket.drop();                       // a second restart before any answer
  await answerAll();
  assert.equal(polls(), 1, 'one poll chain while disconnected, cycle ' + cycle);
  await advance(5000);
  socket = live()[0];
  socket.open();
  socket.frame(cycle + 100);
  await answerAll();
  assert.equal(polls(), 0, 'no poll behind a healthy socket, cycle ' + cycle);
}
await advance(60000);
assert.equal(fetches.length, 0);
assert.equal(timers.size, 0);
""")


def test_refused_retries_after_delivery_keep_retrying_until_recovery():
    _run(r"""
let socket = live()[0];
socket.open();
socket.frame(1);
socket.drop();
for (let attempt = 0; attempt < 10; attempt += 1) {
  await advance(5000);
  assert.equal(live().length, 1, 'retry ' + attempt);
  live()[0].refuse();                  // the server is still restarting
  await answerAll();
  assert.equal(polls(), 1, 'one poll chain, retry ' + attempt);
}
await advance(5000);
socket = live()[0];
socket.open();
socket.frame(2);
await answerAll();
assert.equal(polls(), 0);
assert.deepEqual(delivered, [1, 2]);
""")


def test_endpoint_that_never_delivered_is_not_retried():
    _run(r"""
live()[0].refuse();
await answerAll();
await advance(60000);
assert.equal(sockets.length, 1);
assert.equal(win.__mattervisFigureWsDisabled, true);
assert.equal(polls() + fetches.length, 1, 'the HTTP journal stays the delivery path');
""")
