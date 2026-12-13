"""Disorder caches follow file bytes and do not store failures."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from mat_viewer.operations.disorder import (
    _ReplicaBatch,
    _call_mck_replicas,
    clear_disorder_replica_cache,
)
from mat_viewer.structure.disorder_index import (
    _scan_disorder_info,
    clear_disorder_scan_cache,
)
from mat_viewer.structure.disorder_status import (
    CANDIDATES,
    FAILURE,
    DisorderResolution,
)


@pytest.fixture
def isolated_caches():
    clear_disorder_scan_cache()
    clear_disorder_replica_cache()
    yield
    clear_disorder_scan_cache()
    clear_disorder_replica_cache()


def test_scan_cache_is_cold_then_hot_and_misses_a_rewrite(tmp_path, monkeypatch, isolated_caches):
    path = tmp_path / "cell.cif"
    path.write_text("first-bytes\n", encoding="utf-8")
    calls = {"n": 0}

    def scan(_cif_path):
        calls["n"] += 1
        return SimpleNamespace(frac_coords=[[0.1, 0.2, 0.3]], symbols=["C"])

    monkeypatch.setattr("molcrys_kit.io.cif.scan_cif_disorder", scan)

    first = _scan_disorder_info(str(path))
    second = _scan_disorder_info(str(path))
    assert first == second
    assert calls["n"] == 1

    path.write_text("rewritten-bytes\n", encoding="utf-8")
    third = _scan_disorder_info(str(path))
    assert third == first
    assert calls["n"] == 2


def test_failed_scan_is_not_cached(tmp_path, monkeypatch, isolated_caches):
    path = tmp_path / "cell.cif"
    path.write_text("bytes\n", encoding="utf-8")
    calls = {"n": 0}

    def scan(_cif_path):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient scan failure")
        return SimpleNamespace(frac_coords=[[0.2, 0.3, 0.4]], symbols=["O"])

    monkeypatch.setattr("molcrys_kit.io.cif.scan_cif_disorder", scan)

    assert _scan_disorder_info(str(path)) is None
    rows = _scan_disorder_info(str(path))
    assert rows
    assert calls["n"] == 2
    assert _scan_disorder_info(str(path)) == rows
    assert calls["n"] == 2


def test_unreadable_scan_path_is_not_content_cached(tmp_path, monkeypatch, isolated_caches):
    missing = tmp_path / "gone.cif"
    calls = {"n": 0}

    def scan(_cif_path):
        calls["n"] += 1
        raise FileNotFoundError("gone")

    monkeypatch.setattr("molcrys_kit.io.cif.scan_cif_disorder", scan)

    assert _scan_disorder_info(str(missing)) is None
    assert _scan_disorder_info(str(missing)) is None
    assert calls["n"] == 2


def _batch(mark):
    return _ReplicaBatch(
        [(object(), (mark,))],
        DisorderResolution(CANDIDATES, "ok", path="primary"),
    )


def test_replica_cache_is_cold_then_hot_and_misses_a_rewrite(
    tmp_path, monkeypatch, isolated_caches
):
    path = tmp_path / "same.cif"
    path.write_text("first\n", encoding="utf-8")
    calls = []

    def invoke(cif_path, *, method, count, seed):
        calls.append(path.read_text(encoding="utf-8"))
        return _batch(len(calls))

    monkeypatch.setattr(
        "mat_viewer.operations.disorder._invoke_mck_replicas", invoke
    )

    first = _call_mck_replicas(str(path), method="enumerate", count=2, seed=1)
    second = _call_mck_replicas(str(path), method="enumerate", count=2, seed=1)
    assert len(calls) == 1
    assert first.replicas[0][1] == second.replicas[0][1] == (1,)

    path.write_text("second\n", encoding="utf-8")
    third = _call_mck_replicas(str(path), method="enumerate", count=2, seed=1)
    assert len(calls) == 2
    assert calls[-1] == "second\n"
    assert third.replicas[0][1] == (2,)


def test_replica_failure_is_not_cached(tmp_path, monkeypatch, isolated_caches):
    path = tmp_path / "same.cif"
    path.write_text("data\n", encoding="utf-8")
    state = {"fail": True}
    calls = {"n": 0}

    def invoke(_cif_path, *, method, count, seed):
        calls["n"] += 1
        if state["fail"]:
            return _ReplicaBatch(
                [],
                DisorderResolution(FAILURE, "boom", path="mck_error"),
            )
        return _batch(calls["n"])

    monkeypatch.setattr(
        "mat_viewer.operations.disorder._invoke_mck_replicas", invoke
    )

    failed = _call_mck_replicas(str(path), method="optimal", count=1, seed=None)
    assert failed.status == FAILURE
    state["fail"] = False
    recovered = _call_mck_replicas(str(path), method="optimal", count=1, seed=None)
    assert recovered.status == CANDIDATES
    assert calls["n"] == 2


def test_unseeded_random_replica_batch_is_not_cached(
    tmp_path, monkeypatch, isolated_caches
):
    path = tmp_path / "same.cif"
    path.write_text("data\n", encoding="utf-8")
    calls = {"n": 0}

    def invoke(_cif_path, *, method, count, seed):
        calls["n"] += 1
        return _batch(calls["n"])

    monkeypatch.setattr(
        "mat_viewer.operations.disorder._invoke_mck_replicas", invoke
    )

    first = _call_mck_replicas(str(path), method="random", count=3, seed=None)
    second = _call_mck_replicas(str(path), method="random", count=3, seed=None)
    assert first.replicas[0][1] != second.replicas[0][1]
    assert calls["n"] == 2


def test_caches_are_keyed_by_the_molcryskit_release(tmp_path, monkeypatch, isolated_caches):
    path = tmp_path / "cell.cif"
    path.write_text("bytes\n", encoding="utf-8")
    scans = {"n": 0}
    calls = []
    release = {"value": "0.9.0"}

    def scan(_cif_path):
        scans["n"] += 1
        return SimpleNamespace(frac_coords=[[0.1, 0.2, 0.3]], symbols=["C"])

    def invoke(_cif_path, *, method, count, seed):
        calls.append(method)
        return _batch(len(calls))

    monkeypatch.setattr("molcrys_kit.io.cif.scan_cif_disorder", scan)
    monkeypatch.setattr("mat_viewer.operations.disorder._invoke_mck_replicas", invoke)
    monkeypatch.setattr(
        "mat_viewer.mck_compat.registry.installed_molcryskit_version",
        lambda: release["value"],
    )

    for _ in range(2):
        _scan_disorder_info(str(path))
        _call_mck_replicas(str(path), method="enumerate", count=2, seed=1)
    assert scans["n"] == 1
    assert len(calls) == 1

    release["value"] = "0.9.1"
    _scan_disorder_info(str(path))
    _call_mck_replicas(str(path), method="enumerate", count=2, seed=1)
    assert scans["n"] == 2
    assert len(calls) == 2


def test_replica_cache_bounds_calls_and_retained_crystals(
    tmp_path, monkeypatch, isolated_caches
):
    from mat_viewer.operations import disorder

    path = tmp_path / "same.cif"
    path.write_text("data\n", encoding="utf-8")

    def invoke(_cif_path, *, method, count, seed):
        return _ReplicaBatch(
            [(object(), (index,)) for index in range(count)],
            DisorderResolution(CANDIDATES, "ok", path="primary"),
        )

    monkeypatch.setattr("mat_viewer.operations.disorder._invoke_mck_replicas", invoke)

    for seed in range(disorder._REPLICA_CACHE_ENTRIES + 3):
        _call_mck_replicas(str(path), method="enumerate", count=1, seed=seed)
    assert len(disorder._REPLICA_CACHE) == disorder._REPLICA_CACHE_ENTRIES

    ceiling = disorder._REPLICA_CACHE_MAX_CRYSTALS
    _call_mck_replicas(str(path), method="enumerate", count=ceiling, seed=10_000)
    retained = sum(len(batch.replicas) for batch in disorder._REPLICA_CACHE.values())
    assert retained <= ceiling
    _call_mck_replicas(str(path), method="enumerate", count=ceiling + 1, seed=10_001)
    assert all(
        len(batch.replicas) <= ceiling for batch in disorder._REPLICA_CACHE.values()
    )


def test_replica_cache_survives_concurrent_lookups_and_eviction(
    tmp_path, monkeypatch, isolated_caches
):
    import threading

    path = tmp_path / "same.cif"
    path.write_text("data\n", encoding="utf-8")

    def invoke(_cif_path, *, method, count, seed):
        return _batch(seed)

    monkeypatch.setattr("mat_viewer.operations.disorder._invoke_mck_replicas", invoke)
    errors: list[BaseException] = []
    barrier = threading.Barrier(6)

    def hammer(offset):
        try:
            barrier.wait(5)
            for round_index in range(200):
                seed = (offset + round_index) % 12
                batch = _call_mck_replicas(
                    str(path), method="enumerate", count=1, seed=seed
                )
                assert batch.replicas[0][1] == (seed,)
        except BaseException as exc:  # reported by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=hammer, args=(offset,)) for offset in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
        assert not thread.is_alive()
    assert errors == []
