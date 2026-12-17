"""Site ancestry is checked before staging and survives archive and session round trips."""

from dataclasses import replace

import numpy as np
import pytest

from effect_builders import f1_ordered_nonorthogonal
from tests._scientific_archive import write_v1_archive
from mat_viewer.effects import EffectSession
from mat_viewer.effects.crystal_codec import decode_structure_record, encode_structure_record
from mat_viewer.effects.errors import OperationRejected, PropertyPolicyError, ValidationError
from mat_viewer.effects.lineage import SiteLineage, orientations_for_unique_sources, source_ref_token
from mat_viewer.effects.operations import Outcome
from mat_viewer.effects.persistence import load_session, save_session
from mat_viewer.workbench.service import ScientificWorkbench


_IDENTITY = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
_Z90 = ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))


def _source(properties=None):
    session = EffectSession()
    ref = session.register(f1_ordered_nonorthogonal(), structure_id="src", properties=properties)
    return session, ref


def _edges(session, ref, indices=(0, 1)):
    snapshot = session.snapshot(ref)
    return tuple(
        SiteLineage(site.site_id, source_ref_token(snapshot), snapshot.sites[i].site_id, (0, 0, 0))
        for site, i in zip(snapshot.sites, indices, strict=True)
    )


def test_one_to_many_lineage_keeps_distinct_transforms_through_commit_and_restore(tmp_path):
    session, ref = _source({"forces": [[1., 0., 0.], [-2., 0., 0.]]})
    first, second = _edges(session, ref, (0, 0))
    edges = (replace(first, cartesian_transform=_IDENTITY),
             replace(second, image_shift=(0, 0, 1), cartesian_transform=_Z90))
    outcome = Outcome(session.checkout(ref), lineage=edges)
    policy = {"forces": {"action": "transform"}}
    preview = session.preview_outcome(ref, "symmetry", outcome, parameters={}, property_policy=policy)
    assert preview.lineage == edges
    assert preview.mappings[1]["image"] == [0, 0, 1]
    assert orientations_for_unique_sources([0, 0], edges) == {}
    # Changing a nested field in the detached preview cannot change a retained edge.
    preview.mappings[1]["image"][2] = -1
    sealed = session.candidate_snapshot(preview.candidate_id)
    assert sealed["lineage"] == [edge.as_dict() for edge in edges]
    np.testing.assert_allclose(sealed["snapshot"]["properties"]["site"]["forces"],
                               [[1., 0., 0.], [0., 1., 0.]])
    result = session.commit_candidate(preview.candidate_id, expected_revision=ref.revision, request_id="example")
    assert result.lineage == edges
    assert result.mappings[1]["image"] == [0, 0, 1]
    path = tmp_path / "session.json"
    save_session(session, str(path))
    restored = load_session(path)
    assert dict(restored.snapshot(result.output_ref).provenance)["lineage"] == sealed["lineage"]
    replay = restored.find_request_replay(structure_id=ref.id, request_id="example",
                                          command="symmetry", params={}, property_policy=policy)
    assert replay.lineage == edges


def test_copy_rejects_a_count_preserving_reorder_and_keeps_an_identity_order():
    session, ref = _source({"charges": [0.2, -0.4]})
    policy = {"charges": {"action": "copy"}}
    outcome = Outcome(session.checkout(ref), lineage=_edges(session, ref, (1, 0)))
    with pytest.raises(PropertyPolicyError, match="site order"):
        session.preview_outcome(ref, "reorder", outcome, parameters={}, property_policy=policy)
    outcome.lineage = _edges(session, ref)
    preview = session.preview_outcome(ref, "identity", outcome, parameters={}, property_policy=policy)
    charges = session.candidate_snapshot(preview.candidate_id)["snapshot"]["properties"]["site"]["charges"]
    assert tuple(charges) == (0.2, -0.4)


@pytest.mark.parametrize("defect", ["length", "order", "source", "revision", "index", "mapping", "image", "orientation"])
def test_invalid_lineage_is_rejected_even_without_input_properties(defect):
    session, ref = _source()
    first, second = _edges(session, ref)
    outcome = Outcome(session.checkout(ref), lineage=(first, second))
    if defect == "length":
        outcome.lineage = (first,)
    elif defect == "order":
        outcome.lineage = (second, first)
    elif defect == "source":
        outcome.lineage = (replace(first, source_site_id="unknown"), second)
    elif defect == "revision":
        outcome.lineage = (replace(first, source_ref="other:1:0"), second)
    elif defect == "index":
        outcome.index_map = [1, 0]
    elif defect in {"mapping", "image"}:
        outcome.mappings = [{"source_site_id": edge.source_site_id, "output_site_id": edge.output_site_id}
                            for edge in outcome.lineage]
        if defect == "mapping":
            outcome.mappings[0]["source_site_id"] = second.source_site_id
        else:
            outcome.mappings[0]["image"] = [0, 1, 0]
    else:
        outcome.site_orientations = {0: _Z90}
    with pytest.raises(ValidationError, match="lineage"):
        session.preview_outcome(ref, "invalid", outcome, parameters={})
    assert not session._candidates and session.current_ref(ref.id) == ref


def test_tampering_with_a_retained_transform_is_rejected():
    session, ref = _source()
    edges = _edges(session, ref)
    preview = session.preview_outcome(ref, "transform", Outcome(session.checkout(ref), lineage=edges), parameters={})
    session._candidates[preview.candidate_id].lineage = (replace(edges[0], cartesian_transform=_Z90), edges[1])
    with pytest.raises(OperationRejected, match="sealed"):
        session.commit_candidate(preview.candidate_id, expected_revision=1)


def test_revalidation_does_not_change_process_warning_filters(monkeypatch):
    import warnings

    import mat_viewer.effects.session as session_module

    session, ref = _source()
    preview = session.preview_outcome(
        ref, "transform", Outcome(session.checkout(ref), lineage=_edges(session, ref)),
        parameters={},
    )
    original = session_module.snapshot_from_crystal
    before = list(warnings.filters)
    calls = []

    def snapshot(*args, **kwargs):
        calls.append(list(warnings.filters))
        return original(*args, **kwargs)

    monkeypatch.setattr(session_module, "snapshot_from_crystal", snapshot)
    session.commit_candidate(preview.candidate_id, expected_revision=1)
    assert calls and all(filters == before for filters in calls)
    assert warnings.filters == before


def test_delete_periodic_copy_inherits_from_original_revision():
    session, ref = _source({"charges": [.2, -.4]})
    source_ids = [site.site_id for site in session.snapshot(ref).sites]
    result = session.operate("delete_periodic_copy",
                             {"a": 2, "b": 1, "c": 1, "source_site_id": source_ids[0], "image": [1, 0, 0]},
                             structure_id=ref.id, expected_revision=1, property_policy={"charges": {"action": "transform"}})
    assert [(e.source_site_id, e.image_shift) for e in result.lineage] == [
        (source_ids[0], (0, 0, 0)), (source_ids[1], (0, 0, 0)), (source_ids[1], (1, 0, 0))
    ]
    assert tuple(session.snapshot(result.output_ref).to_dict()["properties"]["site"]["charges"]) == (.2, -.4, -.4)


def test_materializing_a_fractional_image_cannot_create_false_lineage():
    session, ref = _source()
    site = session.snapshot(ref).sites[0]
    with pytest.raises(ValueError, match="integer lattice translation"):
        session.preview("materialize_selection", {"instances": [{"site_id": site.site_id, "image": [0.5, 0, 0]}]},
                        structure_id=ref.id, expected_revision=1)
    assert session.current_ref(ref.id) == ref


def test_source_free_staging_uses_no_destination_properties():
    session, destination = _source({"forces": [[1., 0., 0.], [0., 1., 0.]], "energy": 4.})
    crystal = session.checkout(destination)
    edges = tuple(SiteLineage(site.site_id, None, None, (0, 0, 0)) for site in crystal.get_site_records())
    candidate = session.preview_outcome(None, "create", Outcome(crystal, lineage=edges),
                                        parameters={}, destination_ref=destination)
    assert candidate.input_ref == destination
    assert session.candidate_snapshot(candidate.candidate_id)["snapshot"]["properties"] == {"site": {}, "structure": {}}
    with pytest.raises(ValidationError, match="source_ref"):
        session.preview_outcome(None, "invalid", Outcome(crystal, lineage=_edges(session, destination)),
                                parameters={}, destination_ref=destination)


def test_archive_stores_only_lineage_and_reads_a_v1_map_only_member(tmp_path):
    session, ref = _source()
    board = ScientificWorkbench(session, tmp_path)
    artifact = board.run("build_supercell", ref, {"a": 2})
    files = {name: board.artifacts.member(artifact, name) for name in artifact["files"]}
    member = artifact["structures"][0]["member"]
    record = decode_structure_record(files[member])
    edges = tuple(SiteLineage.from_dict(item) for item in record.pop("lineage"))
    assert not {"index_map", "mappings", "site_orientations"}.intersection(record)
    preview = board.preview(artifact["artifact_id"], 0)
    assert preview.lineage == edges
    record.update(lineage=[], mappings=preview.to_dict()["mappings"],
                  index_map=[m["source_global_index"] for m in preview.mappings], site_orientations={})
    old_store = ScientificWorkbench(session, tmp_path / "legacy")
    files[member] = encode_structure_record(record)
    legacy = write_v1_archive(old_store.artifacts.directory, artifact, files)
    assert old_store.preview(legacy["artifact_id"], 0).lineage == edges
    record["index_map"][0] = 1
    files[member] = encode_structure_record(record)
    conflicting = write_v1_archive(old_store.artifacts.directory, artifact, files)
    with pytest.raises(ValidationError, match="index_map"):
        old_store.preview(conflicting["artifact_id"], 0)
