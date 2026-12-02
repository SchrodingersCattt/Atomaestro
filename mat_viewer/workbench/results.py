"""Capability-versioned, status-discriminated scientific result payloads."""

from __future__ import annotations

from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError as SchemaError

from ..effects.errors import ValidationError
from .contracts import ArtifactKind
from .operands import OperandKind


ResultStatus = Literal["reported", "constructed", "rejected", "indeterminate", "failure"]
_SUCCESS = {"reported", "constructed"}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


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


_Data = TypeVar("_Data", bound=BaseModel)


class ScientificResult(_Strict, Generic[_Data]):
    status: ResultStatus
    output_kind: ArtifactKind
    input_kind: OperandKind
    data: _Data


class ReportedResult(ScientificResult[_Data], Generic[_Data]):
    status: Literal["reported"]


class ConstructedResult(ScientificResult[_Data], Generic[_Data]):
    status: Literal["constructed"]


class RejectedResult(ScientificResult[_Data], Generic[_Data]):
    status: Literal["rejected"]


class IndeterminateResult(ScientificResult[_Data], Generic[_Data]):
    status: Literal["indeterminate"]


class FailureResult(ScientificResult[FailureData]):
    status: Literal["failure"]




def validate_product(spec, product, data: dict) -> dict:
    return validate_result(spec, product.status, data, version=spec.version)


def validate_result(spec, status, data, *, version: int) -> dict:
    """Validate the declared wire version without translating archived evidence."""
    success_model = spec.data_model if version == spec.version else spec.legacy_data_models.get(version)
    if success_model is None:
        raise ValidationError(f"unsupported {spec.name} scientific capability version {version}")
    if status in _SUCCESS and spec.kind != "PeriodicBundle":
        expected = "reported" if spec.kind == "AnalysisReport" else "constructed"
        if status != expected:
            raise ValidationError(f"{spec.name} {status} result requires status {expected}")
    if status == "reported":
        model = ReportedResult[success_model]
    elif status == "constructed":
        model = ConstructedResult[success_model]
    elif status == "rejected":
        refusal = ExceptionRefusal | ReasonRefusal
        if spec.rejected_model is not None:
            refusal = refusal | spec.rejected_model
        model = RejectedResult[refusal]
    elif status == "indeterminate":
        evidence = IndeterminateReason | IndeterminateComparison
        if spec.indeterminate_model is not None:
            evidence = evidence | spec.indeterminate_model
        model = IndeterminateResult[evidence]
    elif status == "failure":
        model = FailureResult
    else:
        raise ValidationError(f"unknown scientific status {status!r}")
    try:
        result = model.model_validate({
            "status": status, "output_kind": spec.kind, "input_kind": spec.input_kind, "data": data,
        })
    except SchemaError as exc:
        raise _schema_error(spec, status, exc) from exc
    return result.data.model_dump(mode="json", exclude_unset=status not in _SUCCESS)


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
    "validate_product",
]
