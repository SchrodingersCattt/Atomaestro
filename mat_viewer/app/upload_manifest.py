"""Ordered upload-manifest writes outside the backend lock.

A caller copies the manifest under ``backend._lock`` and replaces the
file after releasing it, so a slow disk does not stall scene commits. Two
such writers can finish in either order. Each copy carries a sequence
taken with it, and a copy older than the last one written is skipped, so
an earlier snapshot never replaces a newer upload record.
"""

from __future__ import annotations

import copy
import threading


def snapshot_upload_manifest(backend):
    """Copy the manifest with its sequence. The caller holds ``backend._lock``."""
    if getattr(backend, "_upload_manifest_write_lock", None) is None:
        backend._upload_manifest_write_lock = threading.Lock()
    seq = int(getattr(backend, "_upload_manifest_seq", 0) or 0) + 1
    backend._upload_manifest_seq = seq
    return backend.upload_manifest_path, copy.deepcopy(backend.upload_manifest), seq


def write_upload_manifest(backend, snapshot) -> bool:
    """Install ``snapshot`` unless a newer one is already on disk.

    Returns whether this snapshot was written. ``OSError`` propagates.
    """
    from ..presets.core import replace_json_file

    path, payload, seq = snapshot
    lock = getattr(backend, "_upload_manifest_write_lock", None)
    if lock is None:
        lock = backend._upload_manifest_write_lock = threading.Lock()
    with lock:
        if seq <= int(getattr(backend, "_upload_manifest_written_seq", 0) or 0):
            return False
        replace_json_file(path, payload)
        backend._upload_manifest_written_seq = seq
        return True
