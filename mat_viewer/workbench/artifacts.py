"""Store each result as one atomic, content-addressed, downloadable archive."""

from __future__ import annotations

import hashlib
import heapq
import json
import math
import os
import re
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from ..effects.errors import ValidationError


SCHEMA = "atomaestro.scientific-artifact/v1"
MAX_ARTIFACT_BYTES = 64 * 1024 * 1024


def encoded(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _summary(manifest):
    return {key: manifest[key] for key in ("artifact_id", "kind", "status", "capability", "inputs")}


def encode_structure_record(record: dict) -> bytes:
    """Keep MCK's missing-ADP NaNs and infinities in standards-compliant JSON."""
    special = []

    def walk(value, path):
        if isinstance(value, dict):
            # JSON object ordering is immaterial. The ordered list of NaN
            # locations must be identical before and after a JSON round trip.
            return {k: walk(value[k], [*path, k]) for k in sorted(value, key=str)}
        if isinstance(value, (tuple, list)):
            return [walk(v, [*path, i]) for i, v in enumerate(value)]
        if isinstance(value, float) and not math.isfinite(value):
            special.append([path, str(value)])
            return None
        return value

    content = walk(record, [])
    return encoded({"schema": "atomaestro.structure-member/v1", "record": content, "nonfinite": special})


def decode_structure_record(content: bytes) -> dict:
    native = json.loads(content)
    if native.get("schema") != "atomaestro.structure-member/v1":
        raise ValidationError("unsupported native structure member schema")
    record = native["record"]
    for path, token in native["nonfinite"]:
        if not path or token not in {"inf", "-inf", "nan"}:
            raise ValidationError("invalid nonfinite value in scientific structure")
        owner = record
        for key in path[:-1]:
            owner = owner[key]
        owner[path[-1]] = float(token)
    return record


class Artifacts:
    def __init__(self, directory: str | Path):
        self.directory = Path(directory)

    def path(self, artifact_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{64}", artifact_id):
            raise ValidationError("invalid scientific artifact ID")
        path = self.directory / f"{artifact_id}.zip"
        if not path.is_file():
            raise KeyError(artifact_id)
        return path

    def put(self, metadata: dict, files: dict[str, bytes]) -> dict:
        for name in files:
            path = PurePosixPath(name)
            if (not path.parts or path.is_absolute() or ".." in path.parts or
                    ":" in name or "\\" in name or str(path) != name or name in {"manifest.json", "summary.json"}):
                raise ValidationError(f"invalid scientific companion name {name!r}")
        manifest = {
            "schema": SCHEMA, **metadata,
            "files": {name: {"sha256": digest(data), "bytes": len(data)} for name, data in files.items()},
        }
        manifest["artifact_id"] = digest(encoded(manifest))
        record = encoded(manifest)
        if len(record) + sum(map(len, files.values())) > MAX_ARTIFACT_BYTES:
            raise ValidationError("scientific artifact exceeds the 64 MiB export limit")
        self.directory.mkdir(parents=True, exist_ok=True)
        destination = self.directory / (manifest["artifact_id"] + ".zip")
        if destination.exists():
            return self.read(manifest["artifact_id"])
        with tempfile.NamedTemporaryFile(dir=self.directory, suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
        try:
            with zipfile.ZipFile(temporary, "w") as archive:
                members = {**files, "manifest.json": record, "summary.json": encoded(_summary(manifest))}
                for name, data in sorted(members.items()):
                    entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    entry.create_system = 3
                    archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED)
            try:
                os.replace(temporary, destination)
            except PermissionError:
                # A concurrent publisher can win and begin streaming the file
                # on Windows. Its immutable manifest must name this content.
                if not destination.is_file():
                    raise
                return self.read(manifest["artifact_id"])
        finally:
            temporary.unlink(missing_ok=True)
        return manifest

    def read(self, artifact_id: str) -> dict:
        with zipfile.ZipFile(self.path(artifact_id)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        if manifest.get("schema") != SCHEMA:
            raise ValidationError("unsupported scientific artifact schema")
        identity = manifest.pop("artifact_id", None)
        if identity != artifact_id or digest(encoded(manifest)) != artifact_id:
            raise ValidationError("scientific artifact fingerprint mismatch")
        return {**manifest, "artifact_id": identity}

    def member(self, manifest: dict, name: str) -> bytes:
        descriptor = manifest["files"][name]
        with zipfile.ZipFile(self.path(manifest["artifact_id"])) as archive:
            size = archive.getinfo(name).file_size
            if size != descriptor["bytes"] or size > MAX_ARTIFACT_BYTES:
                raise ValidationError(f"scientific companion size mismatch for {name}")
            content = archive.read(name)
        if digest(content) != descriptor["sha256"]:
            raise ValidationError(f"scientific companion fingerprint mismatch for {name}")
        return content

    def list(self, limit: int = 20, before: str | None = None) -> dict:
        """Return compact, newest-first results without loading their scientific arrays."""
        if not 1 <= limit <= 50:
            raise ValidationError("artifact page size must be between 1 and 50")
        cursor = None
        if before:
            tag = re.fullmatch(r"([0-9]+)-([0-9a-f]{64})", before)
            if not tag:
                raise ValidationError("invalid artifact page cursor")
            cursor = (int(tag[1]), tag[2])
        keys = ((p.stat().st_mtime_ns, p.stem) for p in self.directory.glob("*.zip")
                if re.fullmatch(r"[0-9a-f]{64}", p.stem))
        page = heapq.nlargest(limit + 1, (k for k in keys if cursor is None or k < cursor))
        rows = []
        for _, artifact_id in page[:limit]:
            with zipfile.ZipFile(self.path(artifact_id)) as archive:
                if "summary.json" in archive.namelist():
                    rows.append(json.loads(archive.read("summary.json")))
                else:
                    rows.append(_summary(self.read(artifact_id)))
        next_cursor = f"{page[limit-1][0]}-{page[limit-1][1]}" if len(page) > limit else None
        return {"artifacts": rows, "next_cursor": next_cursor}
