"""Rejected and indeterminate scientific results are strict, status-tagged records."""

from __future__ import annotations

import pytest

from mat_viewer.effects.errors import ValidationError
from mat_viewer.workbench.contracts import Capability, Parameters, Product
from mat_viewer.effects.refs import StructureRef
from mat_viewer.workbench.operands import ConstructionRequest, PeriodicBundleOperand, prepare_operand
from mat_viewer.workbench.results import validate_product


class _Echo(Parameters):
    value: int


def _unused(inputs, params):
    return Product({"value": 1})


def _spec(**overrides):
    payload = dict(
        name="echo",
        title="Echo",
        kind="AnalysisReport",
        parameters=Parameters,
        run=_unused,
        data_model=_Echo,
    )
    payload.update(overrides)
    return Capability(**payload)


def test_malformed_rejected_and_indeterminate_payloads_are_rejected():
    spec = _spec()
    rejected = Product({"surprise": True}, status="rejected")
    with pytest.raises(ValidationError, match="rejected result failed"):
        validate_product(spec, rejected, {"surprise": True})

    missing_message = {"refusal": {"type": "ValueError"}}
    with pytest.raises(ValidationError, match="rejected result failed"):
        validate_product(spec, Product(missing_message, status="rejected"), missing_message)

    indeterminate = {"reason": "cannot decide", "extra": 1}
    with pytest.raises(ValidationError, match="indeterminate result failed"):
        validate_product(spec, Product(indeterminate, status="indeterminate"), indeterminate)

    failure = {"reason": "boom"}
    with pytest.raises(ValidationError, match="failure result failed"):
        validate_product(spec, Product(failure, status="failure"), failure)


def test_strict_non_success_payloads_and_operand_kind_are_accepted():
    spec = _spec()
    refusal = {"refusal": {"type": "ValueError", "message": "not an integer image"}}
    assert validate_product(spec, Product(refusal, status="rejected"), refusal) == refusal
    gap = {"reason": "no unique correspondence"}
    assert validate_product(spec, Product(gap, status="indeterminate"), gap) == gap
    failed = {"reason": "writer failed", "error_type": "OSError"}
    assert validate_product(spec, Product(failed, status="failure"), failed) == failed
    assert validate_product(spec, Product({"value": 3}), {"value": 3}) == {"value": 3}

    construction = _spec(name="build_periodic_chains", kind="PeriodicBundle", operand_model=ConstructionRequest)
    parent = StructureRef("crystal", 1)
    standalone, _ = prepare_operand(construction, {})
    backed, _ = prepare_operand(construction, {}, ref=parent)
    assert standalone.source is None and backed.source.ref == parent
    inspect = _spec(name="inspect_periodic_bundle", kind="PeriodicBundle", operand_model=PeriodicBundleOperand)
    with pytest.raises(ValidationError, match="structure revision"):
        prepare_operand(inspect, {}, ref=parent)
    with pytest.raises(ValidationError, match="requires a PeriodicBundle"):
        prepare_operand(inspect, {}, operand=backed)
