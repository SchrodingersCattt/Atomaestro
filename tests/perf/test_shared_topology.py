"""Concurrent direct renders and worker renders can share a cold topology."""
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event, Lock
from types import SimpleNamespace

import pytest

from mat_viewer.app import backend_topology


@pytest.mark.parametrize("fail", [False, True])
def test_cold_geometry_shared_only_within_bundle(monkeypatch, fail):
    started, joined, release = Event(), Event(), Event()

    class ObservedFuture(Future):
        def result(self, timeout=None):
            joined.set()
            return super().result(timeout=5)

    monkeypatch.setattr(backend_topology, "Future", ObservedFuture)
    backend = backend_topology._TopologyBackendMixin()
    backend._topology_init_lock = Lock()
    primary, replacement = SimpleNamespace(), SimpleNamespace()
    context = dict(bundle=primary, cache_key=("same",), scene={},
                   effective_specs=[], site_index=0, cutoff=10)
    calls = []
    geometry = {"spec_results": []}

    def compute(*, bundle, **kwargs):
        calls.append(bundle)
        if bundle is replacement:
            return {"other": True}
        if len(calls) == 1:
            started.set()
            assert release.wait(5)
            if fail:
                raise ValueError("analysis failed")
        return geometry

    backend._compute_topology_geometry = compute
    get = backend._shared_topology_geometry
    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(get, context)
        try:
            assert started.wait(5)
            second = pool.submit(get, context)
            assert joined.wait(5)
            other = pool.submit(get, dict(context, bundle=replacement))
            assert other.result(timeout=5) == {"other": True}
        finally:
            release.set()
        for result in (first, second):
            if fail:
                with pytest.raises(ValueError, match="analysis failed"):
                    result.result(timeout=5)
            else:
                assert result.result(timeout=5) is geometry
    assert not primary._topology_pending
    assert get(context) is geometry
    assert get(dict(context, bundle=replacement)) == {"other": True}
    assert len(calls) == (3 if fail else 2)
