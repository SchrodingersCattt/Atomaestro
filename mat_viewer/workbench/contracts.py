"""Versioned capability descriptors and the in-process MolCrysKit adapter boundary.

An adapter reads private crystal copies. Only EffectSession can publish a
scientific revision. Binary companions are explicit members of the export.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import import_module
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..effects.errors import ValidationError
from ..effects.lineage import SiteLineage, source_ref_token, validate_lineage
from ..effects.operations import Outcome
from ..effects.snapshot import ScientificSnapshot
from .operands import ConstructionRequest, OperandKind, ScientificOperand, StructureOperand, file_fields


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    def effective_recipe(self, artifacts):
        """Resolve execution-time choices before the scientific adapter runs."""
        return self

    def validate_archived_recipe(self, manifest):
        requested = manifest.get("requested_parameters")
        effective = manifest.get("effective_parameters")
        model = type(self)
        if model.effective_recipe is Parameters.effective_recipe and requested is None and effective is None:
            return
        if not isinstance(requested, dict) or not isinstance(effective, dict):
            raise ValidationError("scientific artifact has an incomplete execution recipe")
        if model.model_validate(requested) != self:
            raise ValidationError("scientific artifact requested parameters disagree with its recipe")
        model.model_validate(effective)


class InputRecord(Parameters):
    ref: dict[str, str | int]
    fingerprint: str
    source_sha256: str | None
    input_kind: Literal["revision", "candidate"]
    member: str | None = None
    source_artifact: dict[str, str | int] | None = None


class StructureMember(Parameters):
    label: str
    member: str
    cif: str | None
    representation: Literal["p1"] | None
    export_notes: list[str]


class Companion(Parameters):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bytes: int = Field(ge=0)


ArtifactKind = Literal["AnalysisReport", "Structure", "StructureSet", "Path", "PeriodicBundle", "StatisticalDisorderModel"]


class ArtifactRecord(Parameters):
    """Common portable envelope. Adapters publish their scientific data fields separately."""

    schema_version: Literal["atomaestro.scientific-artifact/v2"] = Field(alias="schema")
    artifact_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    capability: str
    capability_version: int = Field(ge=1)
    atomaestro_version: str | None = None
    atomaestro_commit: str | None = None
    kind: ArtifactKind
    input_kind: OperandKind
    operand: ScientificOperand | None = None
    requested_parameters: dict[str, Any] | None = None
    effective_parameters: dict[str, Any] | None = None
    status: Literal["reported", "constructed", "rejected", "indeterminate", "failure"]
    molcryskit_version: str
    parameters: dict[str, Any]
    inputs: list[InputRecord]
    data: dict[str, Any]
    structures: list[StructureMember]
    files: dict[str, Companion]
    warnings: list[Any]


@dataclass(frozen=True)
class Inputs:
    crystal: Any
    snapshot: ScientificSnapshot | None
    target: Any = None
    target_snapshot: ScientificSnapshot | None = None
    cancelled: Callable[[], bool] = field(default=lambda: False, repr=False, compare=False)
    artifacts: Any = None
    operand: ScientificOperand | None = None

    def check_cancelled(self) -> None:
        from ..effects.errors import OperationRejected

        if self.cancelled():
            raise OperationRejected("scientific job was cancelled")


@dataclass
class Product:
    """Report data, explicitly selectable outputs, and named companion files.

    Only supply structures for selectable scientific outputs. Paths and
    bundles keep their ordered frames, mappings and graph sidecars in files.
    An adapter may return a qualified scientific refusal with its evidence.
    """

    data: dict[str, Any]
    structures: list[tuple[str, Outcome]] = field(default_factory=list)
    files: dict[str, bytes] = field(default_factory=dict)
    warnings: list[Any] = field(default_factory=list)
    status: Literal["reported", "constructed", "rejected", "indeterminate", "failure"] = "reported"


def structure_outcome(crystal, snapshot, *, source_ids: list[str | None], image_shifts=None, provenance=None) -> Outcome:
    """Bridge an adapter's declared output→parent mapping to the commit boundary.

    A newly constructed or unmappable site is explicitly represented by None.
    The caller determines lineage from its MCK operation, never by proximity.
    """
    sites = list(crystal.get_site_records())
    if len(sites) != len(source_ids):
        raise ValueError("one source ID or null is required per output site")
    if image_shifts is None:
        image_shifts = [site.image_shift for site in sites]
    if len(image_shifts) != len(sites):
        raise ValueError("one image shift is required per output site")
    ref = source_ref_token(snapshot)
    edges = tuple(
        SiteLineage(str(site.site_id), ref if source is not None else None, source,
                    (0, 0, 0) if shift is None else shift)
        for site, source, shift in zip(sites, source_ids, image_shifts)
    )
    outcome = Outcome(crystal=crystal, lineage=edges, provenance={} if provenance is None else provenance)
    bound = validate_lineage(outcome, snapshot)
    outcome.index_map, outcome.mappings = bound.index_map, bound.mappings
    return outcome


@dataclass(frozen=True)
class Capability:
    name: str
    title: str
    kind: ArtifactKind
    parameters: type[Parameters]
    run: Callable[[Inputs, Any], Product]
    requires: tuple[str, ...] = ()
    target_required: bool = False
    data_model: type[BaseModel] | None = None
    operand_model: type[BaseModel] = StructureOperand
    version: int = 1
    legacy_data_models: dict[int, type[BaseModel]] = field(default_factory=dict)
    rejected_model: type[BaseModel] | None = None
    indeterminate_model: type[BaseModel] | None = None

    @property
    def input_kind(self):
        return self.operand_model.model_fields["kind"].default

    @property
    def source_optional(self):
        return self.operand_model is not StructureOperand

    def needs_active_revision(self, parameters) -> bool:
        """Decide whether an implicit scene/terminal revision is a scientific input."""
        if self.operand_model is ConstructionRequest:
            return self.parameters.model_validate(parameters).needs_source_revision()
        return self.operand_model is StructureOperand

    def missing(self) -> list[str]:
        missing = []
        for path in self.requires:
            module, name = path.rsplit(".", 1)
            try:
                getattr(import_module(module), name)
            except (AttributeError, ImportError):
                missing.append(path)
        return missing

    def describe(self) -> dict:
        missing = self.missing()
        operand_schema = self.operand_model.model_json_schema()
        # The original inline form remains discoverable for CLI and GUI clients.
        # The adapter and the archive keep operand content out of operation options.
        form = self.parameters.model_json_schema()
        fields = file_fields(self.operand_model)
        for key, schema in operand_schema["properties"].items():
            if key in fields:
                form["properties"][key] = schema
        required = [key for key in operand_schema.get("required", []) if key in fields]
        if required:
            form.setdefault("required", []).extend(required)
        return {
            "name": self.name, "title": self.title, "version": self.version,
            "input_kind": self.input_kind, "source_optional": self.source_optional, "target_required": self.target_required,
            "output_kind": self.kind, "parameters": form, "operand_schema": operand_schema,
            "data_schema": self.data_model.model_json_schema() if self.data_model else {"type": "object"},
            "available": not missing, "missing": missing, "requires": list(self.requires),
        }
