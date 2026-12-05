"""Run registered MCK adapters on immutable input and retain their evidence."""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from importlib.metadata import version
from pathlib import Path

from ..effects.errors import OperationRejected, RevisionConflict, UnsupportedOperation, ValidationError
from ..effects.lineage import validate_lineage
from ..effects.operations import Outcome
from ..effects.refs import StructureRef
from ..effects.snapshot import to_jsonable
from .artifacts import Artifacts, StagedArtifact, digest, encoded, encode_structure_record
from .contracts import Inputs
from .registry import capabilities, implementation
from .operands import prepare_operand, revision_sources
from .results import validate_product


def import_file(session, path, *, structure_id=None, frame_index=0, input_format=None):
    from ..agent import load_structure
    from ..structure.inspect import file_sha256

    source = Path(path)
    loaded = load_structure(source, frame=frame_index, input_format=input_format)
    frame = loaded.frames[0]
    crystal = frame.bundle.crystal
    if crystal is None:
        raise ValidationError("the selected frame has no scientific crystal")
    checksum = getattr(frame.bundle, "source_sha256", None) or file_sha256(source)
    return session.register(crystal, structure_id=structure_id or source.stem,
                            frame_ref=getattr(frame.bundle, "scientific_frame", frame.index),
                            properties=frame.bundle.frame_info.get("scientific_properties"),
                            provenance={"path": str(source), "source_sha256": checksum,
                                        "source_format": frame.bundle.scene.get("input_format") or loaded.input_format})


class ScientificWorkbench:
    def __init__(self, session, directory):
        self.session = session
        self.artifacts = Artifacts(directory)

    def run(self, capability: str, ref: StructureRef | None = None, parameters=None, *, target_ref=None,
            source_candidate_id=None, target_candidate_id=None, operand=None, cancelled=lambda: False, expected_heads=None) -> dict:
        staged = self.stage(capability, ref, parameters, target_ref=target_ref,
                            source_candidate_id=source_candidate_id, target_candidate_id=target_candidate_id,
                            operand=operand, cancelled=cancelled, expected_heads=expected_heads)
        return self.artifacts.publish(staged)

    def stage(self, capability: str, ref: StructureRef | None = None, parameters=None, *, target_ref=None,
              source_candidate_id=None, target_candidate_id=None, operand=None, cancelled=lambda: False, expected_heads=None
              ) -> StagedArtifact:
        try:
            spec = capabilities()[capability]
        except KeyError:
            raise UnsupportedOperation(f"unknown scientific capability {capability!r}") from None
        missing = spec.missing()
        if missing:
            raise UnsupportedOperation("installed MolCrysKit lacks " + ", ".join(missing))
        operand, requested = prepare_operand(
            spec, parameters, operand, ref=ref, target_ref=target_ref,
            source_candidate_id=source_candidate_id, target_candidate_id=target_candidate_id,
        )
        args = requested.effective_recipe(self.artifacts)
        sources = revision_sources(operand)
        refs = [source.ref for source in sources]
        handles = [source.candidate_id for source in sources]
        heads = expected_heads if expected_heads is not None else [
            self.session.current_ref(r.id, r.frame_ref) for r in refs
        ]
        self._check(heads, cancelled)
        snapshots = []
        inputs = []
        for i, (r, handle) in enumerate(zip(refs, handles)):
            if handle:
                crystal, snap = self.session.candidate_input(handle, r)
            else:
                crystal, snap = None, self.session.snapshot(r)
            snapshots.append((crystal, snap))
            imported = self.session.snapshot(StructureRef(r.id, 1, r.frame_ref))
            inputs.append({"ref": r.to_dict(), "fingerprint": snap.fingerprint,
                           "source_sha256": dict(imported.provenance).get("source_sha256"),
                           "input_kind": "candidate" if handle else "revision", "member": f"inputs/{i}.json"})
            if handle:
                provenance = dict(snap.provenance)
                if "artifact_id" in provenance and "member_index" in provenance:
                    inputs[-1]["source_artifact"] = {"id": provenance["artifact_id"], "index": provenance["member_index"]}
        app_version, revision = implementation()
        recipe = {"capability": capability, "capability_version": spec.version, "atomaestro_version": app_version,
                  "atomaestro_commit": revision, "molcryskit_version": version("molcrys-kit"),
                  "input_kind": spec.input_kind,
                  "operand": operand.model_dump(mode="json", exclude_none=True),
                  "parameters": requested.model_dump(mode="json"),
                  "inputs": inputs}
        if args is not requested:
            recipe["requested_parameters"] = requested.model_dump(mode="json", exclude_unset=True)
            recipe["effective_parameters"] = args.model_dump(mode="json")
        self._check(heads, cancelled)
        check_publication = partial(self._check, tuple(heads), cancelled)
        report_key = digest(encoded(recipe)) if spec.kind == "AnalysisReport" else None
        if report_key is not None:
            cached = self.artifacts.cached(report_key)
            if cached is not None:
                return replace(cached, check_publication=check_publication)
        source, source_snapshot = snapshots[0] if snapshots else (None, None)
        if source is None and refs:
            source = self.session.checkout(refs[0])
        target, target_snapshot = snapshots[1] if len(snapshots) == 2 else (None, None)
        if target is None and len(refs) == 2:
            target = self.session.checkout(refs[1])
        context = Inputs(
            source, source_snapshot, target, target_snapshot,
            cancelled=cancelled, artifacts=self.artifacts, operand=operand,
        )
        self._check(heads, cancelled)
        product = spec.run(context, args)
        data = validate_product(spec, product, to_jsonable(product.data))
        files = dict(product.files)
        for (crystal, snap), descriptor, handle in zip(snapshots, inputs, handles):
            if product.status not in {"reported", "constructed"}:
                descriptor.pop("member", None)
                continue
            from ..effects.native_io import native_bytes

            name = descriptor["member"]
            if name in files:
                raise ValidationError("duplicate input companion name")
            # Decode the scientific revision again. An adapter may have edited
            # the private copy in its Inputs while constructing an output.
            immutable = self.session.checkout(snap.ref) if handle is None else self.session.candidate_input(handle, snap.ref)[0]
            files[name] = native_bytes(immutable, snap)
        structures = []
        if product.structures:
            import numpy as np
            from ..effects.crystal_codec import CrystalCodec
            from ..loader.cif_export import crystal_to_cif

            for i, (label, outcome) in enumerate(product.structures):
                member = f"structures/{i + 1}"
                ancestry = validate_lineage(outcome, source_snapshot)
                record = {"crystal": CrystalCodec().dump(outcome.crystal),
                          "diagnostics": outcome.diagnostics,
                          "invalid_structure_fields": sorted(outcome.invalid_structure_fields),
                          "lineage": [edge.as_dict() for edge in ancestry.edges],
                          "provenance": outcome.provenance}
                if member + ".json" in files or member + ".cif" in files:
                    raise ValidationError("duplicate structure companion name")
                files[member + ".json"] = encode_structure_record(to_jsonable(record))
                losses = ["The native JSON retains site identities, graph edges, site arrays and metadata."]
                cif = None
                if np.linalg.matrix_rank(outcome.crystal.lattice) == 3:
                    cif = member + ".cif"
                    files[cif] = crystal_to_cif(outcome.crystal, representation="p1").encode("utf-8")
                else:
                    losses.append("CIF requires three independent cell vectors; this output has a native member only.")
                if cif and not all(outcome.crystal.pbc):
                    losses.append("CIF consumers may assume three-dimensional periodicity.")
                structures.append({"label": label, "member": member + ".json", "cif": cif,
                                   "representation": "p1" if cif else None, "export_notes": losses})
        self._check(heads, cancelled)
        staged = self.artifacts.stage({
            **recipe, "kind": spec.kind, "status": product.status,
            "data": data, "structures": structures, "warnings": to_jsonable(product.warnings),
        }, files, report_key=report_key if product.status == "reported" else None)
        return replace(staged, check_publication=check_publication)

    def _check(self, refs, cancelled):
        if cancelled():
            raise OperationRejected("scientific job was cancelled")
        for ref in refs:
            if self.session.current_ref(ref.id, ref.frame_ref) != ref:
                raise RevisionConflict("scientific input revision changed")

    def preview(self, artifact_id: str, index: int, *, destination_ref=None, property_policy=None):
        """Stage exactly one archived structure at the existing commit boundary."""
        artifact = self.artifacts.read(artifact_id)
        if artifact["status"] != "constructed" or not 0 <= index < len(artifact["structures"]):
            raise ValidationError("select a constructed output by its zero-based index")
        from ..effects.native_io import read_structure_member

        ref = None
        if artifact["inputs"]:
            parent = artifact["inputs"][0]
            ref = StructureRef(**parent["ref"])
            self._check([ref], lambda: False)
            if self.session.snapshot(ref).fingerprint != parent["fingerprint"]:
                raise RevisionConflict("artifact source fingerprint differs from this revision")
        elif destination_ref is None:
            raise ValidationError("select a destination revision to stage this standalone output")
        crystal, record = read_structure_member(
            self.artifacts.member(artifact, artifact["structures"][index]["member"])
        )

        record["provenance"].update({"artifact_id": artifact_id, "member_index": index,
                                     "parameters": artifact["parameters"], "molcryskit_version": artifact["molcryskit_version"]})
        return self.session.preview_outcome(
            ref, artifact["capability"], Outcome.from_record(crystal, record),
            parameters={"artifact_id": artifact_id, "member_index": index}, property_policy=property_policy,
            destination_ref=destination_ref,
        )
