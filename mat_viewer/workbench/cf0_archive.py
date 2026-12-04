"""Package a CF0 edit or packing result as a portable workbench archive."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal

from ..effects.crystal_codec import encode_json as encoded
from .cf0_budget import LimitError
from .cf0_sites import SelectionError, Sites
from .contracts import Parameters, Product, structure_outcome


class CF0Report(Parameters):
    stage: Literal["CF0"]
    outcome: Literal["CONSTRUCTED"]
    reason: str | None
    provenance: dict[str, Any]
    parent_mapping: dict[str, str]
    inventory: dict


class RefusedCF0(CF0Report):
    outcome: Literal["INCOMPATIBLE", "CLASH", "RESOURCE_LIMIT"]
    inventory: None


def write_cf0_product(inputs, args, operation):
    from molcrys_kit.operations.chemical_edit import write_cf0

    source, target = (
        Sites(inputs.snapshot, inputs.crystal),
        Sites(inputs.target_snapshot, inputs.target),
    )
    try:
        result = operation(inputs, args, source, target)
    except ValueError as error:
        status = "RESOURCE_LIMIT" if isinstance(error, LimitError) else "INCOMPATIBLE"
        record = {
            "origin": "request_validation",
            "reason": str(error),
            "seed": args.seed,
            "source_fingerprint": inputs.snapshot.fingerprint,
            "target_fingerprint": inputs.target_snapshot.fingerprint,
        }
        data = {
            "stage": "CF0",
            "outcome": status,
            "reason": str(error),
            "provenance": record,
            "parent_mapping": {},
            "inventory": None,
        }
        return Product(
            data, files={"cf0/request-refusal.json": encoded(record)}, status="rejected"
        )
    record = result.provenance
    with TemporaryDirectory() as directory:
        files = {
            "cf0/" + path.name: path.read_bytes()
            for path in write_cf0(result, Path(directory)).values()
        }
    data = {
        "stage": "CF0",
        "outcome": result.status.value,
        "reason": record.get("reason"),
        "provenance": record,
        "parent_mapping": {},
        "inventory": None,
    }
    if result.crystal is None:
        return Product(data, files=files, status="rejected")
    # MCK deliberately gives created sites new IDs while preserving every retained ID.
    parents = {site.site_id for site in inputs.snapshot.sites}
    source_ids = [
        str(row.site_id) if row.site_id in parents else None
        for row in result.crystal.get_site_records()
    ]
    mapping = {site: site for site in source_ids if site is not None}
    data.update(
        parent_mapping=mapping,
        inventory={
            "roles": list(result.inventory.roles),
            "charges": list(result.inventory.charges),
            "orbit_ids": list(result.inventory.orbit_ids),
        },
    )
    provenance = {
        "stage": "CF0",
        "parent_fingerprint": inputs.snapshot.fingerprint,
        "source_to_output": mapping,
        "upstream_result_hash": record["result_hash"],
    }
    outcome = structure_outcome(
        result.crystal, inputs.snapshot, source_ids=source_ids, provenance=provenance
    )
    return Product(
        data, structures=[("Frozen CF0", outcome)], files=files, status="constructed"
    )
