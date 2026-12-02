"""Status-discriminated scientific results.

Success (``reported`` / ``constructed``) must match the capability
``data_model``. ``rejected``, ``indeterminate`` and ``failure`` are not
free-form objects: each must match that same model when it is one of the
capability's own reports, or the strict schema for that status. ``input_kind``
and ``output_kind`` are checked for every status.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError as SchemaError

from ..effects.errors import ValidationError
from .contracts import ArtifactKind


OperandKind = Literal["Structure", "PeriodicBundle", "ConstructionRequest", "StatisticalDisorderModel"]
ResultStatus = Literal["reported", "constructed", "rejected", "indeterminate", "failure"]
_SUCCESS = {"reported", "constructed"}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RefusalEvidence(_Strict):
    type: str = Field(min_length=1)
    message: str
    max_atoms: int | None = None
    actual_atom_count: int | None = None
    cuttable_bonds: list[list[str]] | None = None


class ExceptionRefusal(_Strict):
    """A named scientific refusal, with the evidence the adapter already published."""

    refusal: RefusalEvidence
    pose_analyses: list[dict[str, Any]] | None = None
    members: list[Any] | None = None


class ReasonRefusal(_Strict):
    """A refusal that names its cause without a nested exception record."""

    reason: str = Field(min_length=1)
    error_type: str | None = None
    frames: list[Any] | None = None
    max_pair_images: int | None = None
    estimated_pair_images: int | None = None


class FailureData(_Strict):
    reason: str = Field(min_length=1)
    error_type: str = Field(min_length=1)


class IndeterminateReason(_Strict):
    reason: str = Field(min_length=1)


class IndeterminateComparison(_Strict):
    reason: str = Field(min_length=1)
    cell: dict[str, Any]
    composition_delta: dict[str, int]


class _ResultEnvelope(_Strict):
    status: ResultStatus
    output_kind: ArtifactKind
    input_kind: OperandKind
    data: dict[str, Any]


class ReportedResult(_ResultEnvelope):
    status: Literal["reported"]


class ConstructedResult(_ResultEnvelope):
    status: Literal["constructed"]


class RejectedResult(_ResultEnvelope):
    status: Literal["rejected"]


class IndeterminateResult(_ResultEnvelope):
    status: Literal["indeterminate"]


class FailureResult(_ResultEnvelope):
    status: Literal["failure"]


ScientificResult = Annotated[
    ReportedResult | ConstructedResult | RejectedResult | IndeterminateResult | FailureResult,
    Field(discriminator="status"),
]
_RESULT_ADAPTER = TypeAdapter(ScientificResult)

_REJECTED_MODELS = (ExceptionRefusal, ReasonRefusal)
_INDETERMINATE_MODELS = (IndeterminateReason, IndeterminateComparison)


def assert_runtime_kinds(spec, *, ref, source_candidate_id=None, target_ref=None) -> None:
    """Reject an operand that contradicts the capability's declared kinds.

    ``ConstructionRequest`` and ``PeriodicBundle`` are not structure
    revisions. A launch revision may still accompany
    ``StatisticalDisorderModel``; the companion in the parameters is the
    scientific operand, and the result records that input kind.
    """

    if spec.input_kind not in OperandKind.__args__:
        raise ValidationError(f"{spec.name} declares unknown input_kind {spec.input_kind!r}")
    if spec.kind not in ArtifactKind.__args__:
        raise ValidationError(f"{spec.name} declares unknown output_kind {spec.kind!r}")
    supplied_revision = ref is not None or bool(source_candidate_id) or target_ref is not None
    if spec.input_kind in {"ConstructionRequest", "PeriodicBundle"} and supplied_revision:
        raise ValidationError(
            f"{spec.name} input_kind is {spec.input_kind}; a structure revision is not that operand"
        )


def validate_product(spec, product, data: dict) -> dict:
    """Return schema-checked result data for every product status.

    Success data is replaced by the capability model's JSON form, which is
    the existing published shape. Non-success data is accepted only when it
    matches the capability model or the strict status schema, and is left
    unchanged once that check passes.
    """

    status = product.status
    if status not in ResultStatus.__args__:
        raise ValidationError(f"unknown scientific status {status!r}")
    if status in _SUCCESS:
        if spec.data_model is None:
            raise ValidationError(f"{spec.name} must declare data_model for {status} results")
        try:
            data = spec.data_model.model_validate(data).model_dump(mode="json")
        except SchemaError as exc:
            raise _schema_error(spec, status, exc) from exc
    elif status == "failure":
        _require_model(spec, status, data, (FailureData,))
    else:
        _validate_nonsuccess(spec, status, data)
    try:
        _RESULT_ADAPTER.validate_python(
            {
                "status": status,
                "output_kind": spec.kind,
                "input_kind": spec.input_kind,
                "data": data,
            }
        )
    except SchemaError as exc:
        raise _schema_error(spec, status, exc) from exc
    return data


def _validate_nonsuccess(spec, status: str, data: dict) -> None:
    if spec.data_model is not None:
        try:
            spec.data_model.model_validate(data)
            return
        except SchemaError:
            pass
    models = _REJECTED_MODELS if status == "rejected" else _INDETERMINATE_MODELS
    _require_model(spec, status, data, models)


def _require_model(spec, status: str, data: dict, models) -> None:
    errors = []
    for model in models:
        try:
            model.model_validate(data)
            return
        except SchemaError as exc:
            errors.append(exc)
    raise _schema_error(spec, status, errors[-1])


def _schema_error(spec, status: str, exc: SchemaError) -> ValidationError:
    detail = exc.errors()[0] if exc.errors() else {}
    location = ".".join(str(part) for part in detail.get("loc", ()))
    message = str(detail.get("msg") or "schema mismatch")
    where = f" at {location}" if location else ""
    return ValidationError(f"{spec.name} {status} result failed its scientific schema{where}: {message}")


__all__ = [
    "ExceptionRefusal",
    "FailureData",
    "FailureResult",
    "IndeterminateComparison",
    "IndeterminateReason",
    "ReasonRefusal",
    "RefusalEvidence",
    "ScientificResult",
    "assert_runtime_kinds",
    "validate_product",
]
