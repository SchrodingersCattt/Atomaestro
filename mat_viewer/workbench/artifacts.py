"""Immutable scientific archives and a transactional catalog of published results."""

from __future__ import annotations

import heapq
import json
import logging
import os
import re
import sqlite3
import tempfile
import time
import zipfile
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from pydantic import ValidationError as SchemaError

from ..effects.crystal_codec import MAX_MEMBER_BYTES
from ..effects.crystal_codec import content_digest as digest
from ..effects.crystal_codec import decode_structure_record as decode_structure_record
from ..effects.crystal_codec import encode_json as encoded
from ..effects.crystal_codec import encode_structure_record as encode_structure_record
from ..effects.errors import ValidationError
from .contracts import ArtifactRecord
from .operands import validate_operand_record
from .registry import capabilities
from .results import validate_result


SCHEMA = "atomaestro.scientific-artifact/v2"
PREVIOUS_SCHEMA = "atomaestro.scientific-artifact/v1"
MAX_ARTIFACT_BYTES = MAX_MEMBER_BYTES
_ARTIFACT_ID = re.compile(r"[0-9a-f]{64}")
# An unpublished blob younger than this is never treated as an orphan.
ORPHAN_MIN_AGE_S = 60.0
# A staging lease protects a blob between ``stage`` and ``publish``. A lease
# this old belongs to a job that was cancelled or died, and stops protecting.
STAGING_LEASE_S = 3600.0


def _summary(manifest):
    return {key: manifest[key] for key in ("artifact_id", "kind", "status", "capability", "inputs")}


def _scientific_id(body: dict) -> str:
    # The producing app build remains authenticated by the full manifest seal.
    scientific = {key: value for key, value in body.items() if key not in {"atomaestro_version", "atomaestro_commit"}}
    return digest(encoded(scientific))


def _verify_identity(manifest: dict, expected_id: str):
    body = dict(manifest)
    if body.get("schema") == SCHEMA:
        seal = body.pop("manifest_sha256", None)
        if digest(encoded(body)) != seal:
            raise ValidationError("scientific manifest seal mismatch")
        identity = body.pop("artifact_id", None)
        calculated = _scientific_id(body)
    else:
        identity = body.pop("artifact_id", None)
        calculated = digest(encoded(body))
    if identity != expected_id or calculated != expected_id:
        raise ValidationError("scientific artifact fingerprint mismatch")


def _check_name(name: str):
    path = PurePosixPath(name)
    if (not path.parts or path.is_absolute() or ".." in path.parts or ":" in name or
            "\\" in name or str(path) != name or name in {"manifest.json", "summary.json"}):
        raise ValidationError(f"invalid scientific companion name {name!r}")


def _validate(manifest, *, writing=False):
    """Read the original wire version. Only the validation view gets legacy defaults."""
    schema = manifest.get("schema")
    if schema != SCHEMA and (writing or schema != PREVIOUS_SCHEMA):
        raise ValidationError("unsupported scientific artifact schema")
    name = manifest.get("capability")
    spec = capabilities().get(name) if isinstance(name, str) else None
    if spec is None:
        raise ValidationError(f"unknown archived scientific capability {name!r}")
    view = manifest
    if schema == PREVIOUS_SCHEMA:
        view = {"capability_version": 1, **manifest, "input_kind": spec.input_kind,
                "manifest_sha256": manifest["artifact_id"], "schema": SCHEMA}
        if isinstance(view.get("inputs"), list):
            view["inputs"] = [{"input_kind": "revision", **row} if isinstance(row, dict) else row
                              for row in view["inputs"]]
        if isinstance(view.get("structures"), list):
            view["structures"] = [{"representation": None, "export_notes": [], **row} if isinstance(row, dict) else row
                                  for row in view["structures"]]
        # These builders originally declared a structure operand even for an explicit construction recipe.
        old_kind = manifest.get("input_kind", spec.input_kind)
        if old_kind != spec.input_kind and not (
            old_kind == "Structure" and name in {"construct_molecular_crystal", "construct_statistical_disorder"}
        ):
            raise ValidationError(f"{name} has an unsupported v1 scientific input kind")
    try:
        record = ArtifactRecord.model_validate(view)
        if schema == SCHEMA:
            validate_operand_record(spec, manifest)
    except SchemaError as exc:
        raise ValidationError(f"invalid scientific artifact manifest: {exc}") from exc
    if record.kind != spec.kind or record.input_kind != spec.input_kind:
        raise ValidationError(f"{name} scientific artifact kind disagrees with its capability")
    if writing and record.capability_version != spec.version:
        raise ValidationError(f"cannot write {name} scientific capability version {record.capability_version}")
    validate_result(spec, record.status, record.data, version=record.capability_version)
    if record.structures and record.status != "constructed":
        raise ValidationError("only a constructed result may publish selectable structures")
    for companion in record.files:
        _check_name(companion)
    members = [row.member for row in record.inputs if row.member is not None]
    for row in record.structures:
        members.append(row.member)
        if row.cif is not None:
            members.append(row.cif)
    if not set(members).issubset(record.files):
        raise ValidationError("scientific manifest references a missing companion")


def _touch(path: Path) -> None:
    """Make a reused blob new again for the orphan age check."""
    try:
        os.utime(path, None)
    except OSError:
        # The staging lease still protects it.
        pass


def _read_archive(path: Path, artifact_id: str, *, seal=None) -> dict:
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo("manifest.json")
        if info.file_size > MAX_ARTIFACT_BYTES:
            raise ValidationError("scientific manifest exceeds the archive size limit")
        manifest = json.loads(archive.read(info))
        if not isinstance(manifest, dict):
            raise ValidationError("scientific manifest must be an object")
        _verify_identity(manifest, artifact_id)
        if seal is not None and manifest.get("manifest_sha256") != seal:
            raise ValidationError("scientific archive differs from the sealed catalog blob")
        _validate(manifest)
        sizes = {name: descriptor["bytes"] for name, descriptor in manifest["files"].items()}
        if info.file_size + sum(sizes.values()) > MAX_ARTIFACT_BYTES:
            raise ValidationError("scientific artifact exceeds the 64 MiB export limit")
        entries = {item.filename: item.file_size for item in archive.infolist()}
        if len(entries) != len(archive.infolist()):
            raise ValidationError("duplicate scientific archive member")
        entries.pop("manifest.json")
        entries.pop("summary.json", None)
        if entries != sizes:
            raise ValidationError("scientific companion directory disagrees with the manifest")
    return manifest


@dataclass(frozen=True)
class StagedArtifact:
    """A validated blob and the live precondition for this request's publication."""
    manifest: dict
    report_key: str | None = None
    check_publication: Callable[[], None] | None = field(default=None, repr=False, compare=False)


class Artifacts:
    def __init__(self, directory: str | Path):
        self.directory = Path(directory)
        self._index = self.directory / "catalog.sqlite3"
        self._blobs = self.directory / "blobs"

    def _legacy_entries(self):
        for path in self.directory.glob("*.zip"):
            if _ARTIFACT_ID.fullmatch(path.stem):
                yield path.stat().st_mtime_ns, path.stem

    @contextmanager
    def _catalog(self, *, write=False):
        """Import the old flat store exactly once in the first publication transaction."""
        if not write and not self._index.is_file():
            yield None
            return
        db = sqlite3.connect(self._index, timeout=5.0)
        try:
            db.execute("PRAGMA busy_timeout=5000")
            if write:
                db.execute("PRAGMA journal_mode=WAL")
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                initialized = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='published'"
                ).fetchone()
                if not initialized:
                    if not write:
                        yield None
                        return
                    db.execute("""CREATE TABLE published (
                        id TEXT PRIMARY KEY, published_ns INTEGER NOT NULL, summary BLOB NOT NULL, blob TEXT
                    )""")
                    db.execute("CREATE INDEX latest_publications ON published(published_ns, id)")
                    db.execute("CREATE TABLE reports (recipe TEXT PRIMARY KEY, id TEXT NOT NULL)")
                    for stamp, identity in self._legacy_entries():
                        try:
                            manifest = _read_archive(self.directory / f"{identity}.zip", identity)
                        except (ValueError, KeyError, zipfile.BadZipFile) as exc:
                            logging.getLogger(__name__).warning(
                                "Skipping invalid legacy scientific archive %s: %s", identity, exc
                            )
                            continue
                        db.execute(
                            "INSERT INTO published VALUES (?, ?, ?, NULL)",
                            (identity, stamp, encoded(_summary(manifest))),
                        )
                if write:
                    db.execute(
                        "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
                    )
                    row = db.execute("SELECT value FROM schema_meta WHERE key = 'version'").fetchone()
                    if row is None:
                        db.execute("INSERT INTO schema_meta (key, value) VALUES ('version', '1')")
                    db.execute(
                        "CREATE TABLE IF NOT EXISTS staging (blob TEXT PRIMARY KEY, leased_ns INTEGER NOT NULL)"
                    )
                yield db
        finally:
            db.close()

    def _published_path(self, artifact_id: str) -> Path:
        if not isinstance(artifact_id, str) or not _ARTIFACT_ID.fullmatch(artifact_id):
            raise ValidationError("invalid scientific artifact ID")
        legacy = self.directory / f"{artifact_id}.zip"
        with self._catalog() as db:
            if db is None:
                if legacy.is_file():
                    return legacy
                raise KeyError(artifact_id)
            row = db.execute("SELECT blob FROM published WHERE id = ?", (artifact_id,)).fetchone()
            if row is None:
                raise KeyError(artifact_id)
        path = self._blobs / f"{row[0]}.zip" if row[0] else legacy
        if not path.is_file():
            raise ValidationError("published scientific archive is unavailable")
        return path

    def path(self, artifact_id: str) -> Path:
        """Return the portable export after checking its manifest and companion directory."""
        path = self._published_path(artifact_id)
        self._read_path(path, artifact_id)
        return path

    def _read_path(self, path: Path, artifact_id: str) -> dict:
        return _read_archive(path, artifact_id, seal=path.stem if path.parent == self._blobs else None)

    def cached(self, report_key: str) -> StagedArtifact | None:
        with self._catalog() as db:
            row = db.execute("SELECT id FROM reports WHERE recipe = ?", (report_key,)).fetchone() if db else None
        return StagedArtifact(self.read(row[0]), report_key) if row else None

    def stage(self, metadata: dict, files: dict[str, bytes], *, report_key=None) -> StagedArtifact:
        for name in files:
            _check_name(name)
        if {"artifact_id", "manifest_sha256", "schema", "files"}.intersection(metadata):
            raise ValidationError("scientific archive identity and file descriptors are generated by the store")
        manifest = {
            **metadata, "schema": SCHEMA,
            "files": {name: {"sha256": digest(data), "bytes": len(data)} for name, data in files.items()},
        }
        manifest["artifact_id"] = _scientific_id(manifest)
        manifest["manifest_sha256"] = digest(encoded(manifest))
        _validate(manifest, writing=True)
        record = encoded(manifest)
        if len(record) + sum(map(len, files.values())) > MAX_ARTIFACT_BYTES:
            raise ValidationError("scientific artifact exceeds the 64 MiB export limit")
        self._blobs.mkdir(parents=True, exist_ok=True)
        identity = manifest["artifact_id"]
        destination = self._blobs / (manifest["manifest_sha256"] + ".zip")
        # Lease the blob before looking for it. Orphan cleanup decides under
        # the catalog write lock and skips a leased blob, so it cannot delete
        # a file this call reuses or has just written.
        self._lease(manifest["manifest_sha256"])
        if destination.exists():
            _touch(destination)
            return StagedArtifact(self._read_path(destination, identity), report_key)
        with tempfile.NamedTemporaryFile(dir=self._blobs, suffix=".tmp", delete=False) as handle:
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
                # Windows may already be streaming this identical immutable blob.
                if not destination.is_file():
                    raise
                _touch(destination)
                manifest = self._read_path(destination, identity)
        finally:
            temporary.unlink(missing_ok=True)
        return StagedArtifact(manifest, report_key)

    def publish(self, staged: StagedArtifact) -> dict:
        """Commit catalog visibility and the reusable report recipe together."""
        manifest = staged.manifest
        identity, blob = manifest["artifact_id"], manifest["manifest_sha256"]
        _verify_identity(manifest, identity)
        with self._catalog(write=True) as db:
            db.execute("INSERT OR IGNORE INTO published VALUES (?, ?, ?, ?)",
                       (identity, time.time_ns(), encoded(_summary(manifest)), blob))
            canonical, = db.execute("SELECT blob FROM published WHERE id = ?", (identity,)).fetchone()
            if canonical == blob and not (self._blobs / f"{blob}.zip").is_file():
                # Checked under the write lock that orphan cleanup also takes.
                raise ValidationError("the staged scientific blob is unavailable")
            if canonical != blob:
                # Another build produced the same science. Serve the exact originally published evidence.
                source = self._blobs / f"{canonical}.zip" if canonical else self.directory / f"{identity}.zip"
                manifest = self._read_path(source, identity)
            if staged.report_key is not None:
                db.execute("INSERT OR REPLACE INTO reports VALUES (?, ?)", (staged.report_key, identity))
            db.execute("DELETE FROM staging WHERE blob = ?", (blob,))
            if staged.check_publication is not None:
                staged.check_publication()
        # The artifact is published. Housekeeping must not turn that into a
        # failed job, for example when Windows refuses a busy file.
        try:
            self.cleanup_orphans()
        except (OSError, sqlite3.Error) as exc:
            logging.getLogger(__name__).warning("Scientific blob cleanup skipped: %s", exc)
        return manifest

    def _lease(self, blob: str) -> None:
        with self._catalog(write=True) as db:
            db.execute("INSERT OR REPLACE INTO staging VALUES (?, ?)", (blob, time.time_ns()))

    def cleanup_orphans(self, *, min_age_s: float = ORPHAN_MIN_AGE_S, lease_s: float = STAGING_LEASE_S) -> list[str]:
        """Delete blob zips that no catalog row and no live staging lease names.

        The decision and the unlink run inside one catalog write transaction.
        ``stage`` takes its lease, and ``publish`` checks its blob, under that
        same lock, so neither can interleave with a deletion. A blob younger
        than ``min_age_s`` is kept. A lease older than ``lease_s`` belongs to
        a job that never published and is dropped. A file that cannot be
        removed (Windows keeps a file a reader has open) stays for a later
        pass.
        """
        if not self._blobs.is_dir():
            return []
        removed: list[str] = []
        with self._catalog(write=True) as db:
            db.execute("DELETE FROM staging WHERE leased_ns < ?", (time.time_ns() - int(lease_s * 1e9),))
            known = {
                str(row[0])
                for row in db.execute(
                    "SELECT blob FROM published WHERE blob IS NOT NULL UNION SELECT blob FROM staging"
                )
                if row[0]
            }
            now = time.time()
            for path in self._blobs.glob("*.zip"):
                if path.stem in known:
                    continue
                try:
                    if now - path.stat().st_mtime < min_age_s:
                        continue
                    path.unlink()
                except OSError:
                    continue
                removed.append(path.name)
        return removed

    def put(self, metadata: dict, files: dict[str, bytes]) -> dict:
        return self.publish(self.stage(metadata, files))

    def read(self, artifact_id: str) -> dict:
        return self._read_path(self._published_path(artifact_id), artifact_id)

    def member(self, manifest: dict, name: str) -> bytes:
        descriptor = manifest["files"][name]
        with zipfile.ZipFile(self._published_path(manifest["artifact_id"])) as archive:
            size = archive.getinfo(name).file_size
            if size != descriptor["bytes"] or size > MAX_ARTIFACT_BYTES:
                raise ValidationError(f"scientific companion size mismatch for {name}")
            content = archive.read(name)
        if digest(content) != descriptor["sha256"]:
            raise ValidationError(f"scientific companion fingerprint mismatch for {name}")
        return content

    def list(self, limit: int = 20, before: str | None = None) -> dict:
        """Return compact, newest-first results without loading scientific arrays."""
        if not 1 <= limit <= 50:
            raise ValidationError("artifact page size must be between 1 and 50")
        cursor = None
        if before:
            tag = re.fullmatch(r"([0-9]+)-([0-9a-f]{64})", before)
            if not tag:
                raise ValidationError("invalid artifact page cursor")
            cursor = (int(tag[1]), tag[2])
        with self._catalog() as db:
            if db is None:
                page = heapq.nlargest(limit + 1, (k for k in self._legacy_entries() if cursor is None or k < cursor))
                rows = [_summary(self.read(identity)) for _, identity in page[:limit]]
            else:
                query = "SELECT published_ns, id, summary FROM published "
                if cursor is not None:
                    query += "WHERE (published_ns, id) < (?, ?) "
                query += "ORDER BY published_ns DESC, id DESC LIMIT ?"
                page = db.execute(query, (*(cursor or ()), limit + 1)).fetchall()
                rows = [json.loads(row[2]) for row in page[:limit]]
        next_cursor = f"{page[limit - 1][0]}-{page[limit - 1][1]}" if len(page) > limit else None
        return {"artifacts": rows, "next_cursor": next_cursor}
