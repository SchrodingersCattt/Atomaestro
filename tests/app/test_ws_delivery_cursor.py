"""A frame injected after the history snapshot must survive the next poll."""
import json

import pytest
from flask import Flask

from mat_viewer.api import ws


def test_completion_between_history_and_latest_is_delivered(monkeypatch):
    routes = {}

    class Sock:
        def __init__(self, server):
            pass

        def route(self, path, **kwargs):
            def register(fn):
                routes[path] = fn
                return fn
            return register

    class Backend:
        def __init__(self):
            self.events = []
            self.injected = False

        def websocket_snapshot(self, **kwargs):
            return {"version": 0}

        def figure_broadcasts_since(self, seq):
            history = [event for event in self.events if event["figure_seq"] > seq]
            if not self.injected:
                self.injected = True
                self.events.append({"type": "figure", "figure_seq": 1})
            return history

        def latest_figure_seq(self):
            return 1 if self.injected else 0

    class Disconnected(Exception):
        pass

    class Socket:
        def __init__(self):
            self.sent = []
            self.receives = 0

        def send(self, message):
            self.sent.append(json.loads(message))

        def receive(self, **kwargs):
            self.receives += 1
            if self.receives == 1:
                return json.dumps({"type": "subscribe_figure"})
            if self.receives >= 3:
                raise Disconnected
            return None

    # The token-less loopback path applies only when no token is configured.
    monkeypatch.delenv("ATOMAESTRO_API_TOKEN", raising=False)
    monkeypatch.setattr(ws, "Sock", Sock)
    ws.register_ws_routes(object(), Backend())
    socket = Socket()
    with Flask("ws-delivery").test_request_context(
        "/api/v2/ws", environ_base={"REMOTE_ADDR": "127.0.0.1"}
    ):
        with pytest.raises(Disconnected):
            routes["/api/v2/ws"](socket)
    assert [p["figure_seq"] for p in socket.sent if p.get("type") == "figure"] == [1]


def test_idle_subscription_skips_snapshots_but_sees_late_frames_and_resubscribe(monkeypatch):
    routes = {}

    class Sock:
        def __init__(self, server):
            pass

        def route(self, path, **kwargs):
            return lambda fn: routes.setdefault(path, fn)

    class Backend:
        version = 0
        head = 0
        snapshots = []
        reads = []

        def websocket_snapshot(self, *, include_figure, scene_id):
            self.snapshots.append((self.version, scene_id))
            return {"version": self.version, "scene": scene_id}

        def figure_journal_seq(self):
            return self.head

        def figure_broadcasts_since_with_head(self, seq):
            self.reads.append(seq)
            return [{"type": "figure", "figure_seq": self.head}], self.head

    backend = Backend()
    sent = []

    class Disconnected(Exception):
        pass

    class Socket:
        def send(self, message):
            sent.append(json.loads(message))

        def receive(self, **kwargs):
            return next(messages)

    def turns():
        yield json.dumps({"type": "subscribe_figure", "scene_id": "A"})
        for _ in range(120):
            yield None
        assert backend.snapshots == [(0, None), (0, "A")]
        assert backend.reads == []
        backend.head += 1
        yield None
        assert sent[-1] == {"type": "figure", "figure_seq": 1}
        backend.version += 1
        yield None
        yield json.dumps({"type": "subscribe_figure", "scene_id": "B"})
        raise Disconnected

    messages = turns()
    monkeypatch.delenv("ATOMAESTRO_API_TOKEN", raising=False)
    monkeypatch.setattr(ws, "Sock", Sock)
    ws.register_ws_routes(object(), backend)
    with Flask("idle").test_request_context("/api/v2/ws", environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        with pytest.raises(Disconnected):
            routes["/api/v2/ws"](Socket())
    assert backend.reads == [0]
    assert backend.snapshots == [(0, None), (0, "A"), (1, "A"), (1, "B")]
    assert sent[-2:] == [{"version": 1, "scene": "A"}, {"version": 1, "scene": "B"}]
