"""Scientific operands passed to a capability, independent of the result destination."""

from __future__ import annotations

import base64
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from ..effects.errors import ValidationError
from ..effects.refs import StructureRef


MAX_PAIRED_MEMBER_BYTES = 12 * 1024 * 1024
OperandKind = Literal["Structure", "PeriodicBundle", "ConstructionRequest", "StatisticalDisorderModel"]


class OperandFields(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class RevisionSource(OperandFields):
    ref: StructureRef
    # A candidate handle is local to the session. The manifest identifies it
    # through the sealed fingerprint in its corresponding input record.
    candidate_id: str | None = Field(default=None, exclude=True)


class StructureOperand(OperandFields):
    kind: Literal["Structure"] = "Structure"
    source: RevisionSource
    target: RevisionSource | None = None


class ConstructionRequest(OperandFields):
    kind: Literal["ConstructionRequest"] = "ConstructionRequest"
    source: RevisionSource | None = None


class PeriodicBundleOperand(OperandFields):
    kind: Literal["PeriodicBundle"] = "PeriodicBundle"
    structure_base64: str = Field(max_length=4 * ((MAX_PAIRED_MEMBER_BYTES + 2) // 3),
                                  description="Exact structure file bytes, encoded as base64.")
    sidecar_base64: str | None = Field(default=None, max_length=4 * ((MAX_PAIRED_MEMBER_BYTES + 2) // 3),
                                      description="Exact bytes of the matching MolCrysKit JSON.")
    sidecar_text: str | None = Field(default=None, max_length=MAX_PAIRED_MEMBER_BYTES,
                                     description="Complete matching JSON as UTF-8 text.",
                                     json_schema_extra={"format": "multiline"})

    @model_validator(mode="after")
    def canonical_sidecar(self):
        if (self.sidecar_base64 is None) == (self.sidecar_text is None):
            raise ValueError("provide exactly one of sidecar_base64 and sidecar_text")
        if self.sidecar_text is not None:
            self.sidecar_base64 = base64.b64encode(self.sidecar_text.encode("utf-8")).decode("ascii")
            self.sidecar_text = None
        return self


class StatisticalDisorderOperand(OperandFields):
    kind: Literal["StatisticalDisorderModel"] = "StatisticalDisorderModel"
    artifact_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$",
                                    description="ID of a constructed statistical disorder model in the artifact repository.")
    average_cif: str | None = Field(default=None, max_length=MAX_PAIRED_MEMBER_BYTES,
                                    description="Exact UTF-8 CIF paired with this companion.",
                                    json_schema_extra={"format": "multiline"})
    companion_text: str | None = Field(default=None, max_length=MAX_PAIRED_MEMBER_BYTES,
                                       description="Versioned MCK statistical companion JSON.",
                                       json_schema_extra={"format": "multiline"})

    @model_validator(mode="after")
    def require_model(self):
        files = (self.average_cif, self.companion_text)
        if self.artifact_id:
            if any(file is not None for file in files):
                raise ValueError("provide one statistical model source")
        elif any(file is None for file in files):
            raise ValueError("provide a statistical artifact_id or the paired average_cif and companion_text")
        return self


    def paired_text(self, artifacts) -> tuple[str, str]:
        if self.artifact_id is None:
            return self.average_cif, self.companion_text
        model = artifacts.read(self.artifact_id)
        if model["kind"] != self.kind or model["status"] != "constructed":
            raise ValidationError("artifact_id must name a constructed statistical disorder model")
        cif = artifacts.member(model, model["data"]["projection_member"]).decode("utf-8")
        companion = artifacts.member(model, model["data"]["sidecar_member"]).decode("utf-8")
        return cif, companion


ScientificOperand = Annotated[
    StructureOperand | ConstructionRequest | PeriodicBundleOperand | StatisticalDisorderOperand,
    Field(discriminator="kind"),
]
_ADAPTER = TypeAdapter(ScientificOperand)


def revision_sources(operand) -> tuple[RevisionSource, ...]:
    if isinstance(operand, StructureOperand):
        return (operand.source, operand.target) if operand.target else (operand.source,)
    if isinstance(operand, ConstructionRequest) and operand.source:
        return (operand.source,)
    return ()


def file_fields(model) -> set[str]:
    if model in (PeriodicBundleOperand, StatisticalDisorderOperand):
        return set(model.model_fields) - {"kind"}
    return set()


def prepare_operand(spec, parameters, operand=None, *, ref=None, target_ref=None,
                    source_candidate_id=None, target_candidate_id=None):
    """Normalize the explicit operand and the original revision/inline-file API once."""

    if parameters is not None and not isinstance(parameters, dict):
        raise ValidationError("scientific parameters must be a JSON object")
    raw = dict(parameters or {})
    pair_fields = file_fields(spec.operand_model)
    if operand is not None:
        if any(x is not None for x in (ref, target_ref, source_candidate_id, target_candidate_id)):
            raise ValidationError("pass either a typed operand or legacy revision addresses")
        operand = _ADAPTER.validate_python(operand)
        if not isinstance(operand, spec.operand_model):
            raise ValidationError(f"{spec.name} requires a {spec.input_kind} operand")
        if pair_fields.intersection(raw):
            raise ValidationError("supply the scientific files once, in the operand or the parameters")
    else:
        if (source_candidate_id and ref is None) or (target_candidate_id and target_ref is None):
            raise ValidationError("a candidate requires its parent revision")
        source = RevisionSource(ref=ref, candidate_id=source_candidate_id) if ref is not None else None
        if spec.operand_model is StructureOperand:
            if source is None:
                raise ValidationError(f"{spec.name} requires a source revision")
            target = RevisionSource(ref=target_ref, candidate_id=target_candidate_id) if target_ref is not None else None
            operand = StructureOperand(source=source, target=target)
        elif target_ref is not None:
            raise ValidationError(f"{spec.name} does not take a target revision")
        elif spec.operand_model is ConstructionRequest:
            operand = ConstructionRequest(source=source)
        else:
            if source_candidate_id or (source and spec.operand_model is PeriodicBundleOperand):
                raise ValidationError(f"a structure revision is not a {spec.input_kind} operand")
            # The original select_ordered_realization API could carry the active
            # scene as a launch context. It never supplied the statistical model.
            operand = spec.operand_model.model_validate({k: raw.pop(k) for k in pair_fields if k in raw})
    sources = revision_sources(operand)
    if spec.target_required != (len(sources) == 2):
        raise ValidationError(f"{spec.name} requires {2 if spec.target_required else 1} input revision(s)")
    if sources and sources[0].candidate_id and spec.kind in {"Structure", "StructureSet", "PeriodicBundle", "StatisticalDisorderModel"}:
        raise ValidationError("commit the parent candidate before building another structure from it")
    return operand, spec.parameters.model_validate(raw)


def validate_operand_record(spec, manifest) -> None:
    """Validate a sealed v2 recipe without checking out a revision or resolving a seed."""

    raw = manifest.get("operand")
    if not isinstance(raw, dict):
        raise ValidationError("scientific artifact requires a typed operand")
    operand, _ = prepare_operand(spec, manifest["parameters"], raw)
    if operand.kind != manifest["input_kind"]:
        raise ValidationError("scientific artifact operand disagrees with its input kind")
    sources = revision_sources(operand)
    if any(source.candidate_id is not None for source in sources):
        raise ValidationError("a sealed operand cannot reference session-local candidate handles")
    if [source.ref.to_dict() for source in sources] != [item["ref"] for item in manifest["inputs"]]:
        raise ValidationError("scientific artifact input revisions disagree with its operand")
    requested = manifest.get("requested_parameters")
    effective = manifest.get("effective_parameters")
    if requested is not None or effective is not None:
        if not isinstance(requested, dict) or not isinstance(effective, dict):
            raise ValidationError("scientific artifact has an incomplete execution recipe")
        if spec.parameters.model_validate(requested).model_dump(mode="json") != manifest["parameters"]:
            raise ValidationError("scientific artifact requested parameters disagree with its recipe")
        spec.parameters.model_validate(effective)
