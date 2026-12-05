"""Write the original flat ZIP format to exercise readers against legacy bytes."""

from hashlib import sha256
import json
from zipfile import ZipFile


def write_v1_archive(directory, metadata, members):
    def encoded(value):
        return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":")).encode("utf-8")

    v2_fields = {"artifact_id", "manifest_sha256", "operand", "requested_parameters", "effective_parameters"}
    manifest = {key: value for key, value in metadata.items() if key not in v2_fields}
    manifest.update(schema="atomaestro.scientific-artifact/v1", capability_version=1)
    manifest["files"] = {name: {"sha256": sha256(data).hexdigest(), "bytes": len(data)}
                         for name, data in members.items()}
    manifest["artifact_id"] = sha256(encoded(manifest)).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    with ZipFile(directory / (manifest["artifact_id"] + ".zip"), "w") as archive:
        archive.writestr("manifest.json", encoded(manifest))
        for name, data in members.items():
            archive.writestr(name, data)
    return manifest
