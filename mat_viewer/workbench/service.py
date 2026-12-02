"""Run registered MCK adapters on immutable input and retain their evidence."""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path

from ..effects.errors import OperationRejected, RevisionConflict, UnsupportedOperation, ValidationError
from ..effects.operations import Outcome
from ..effects.refs import StructureRef
from ..effects.snapshot import to_jsonable
from .artifacts import Artifacts, digest, encoded, encode_structure_record
from .contracts import Inputs
from .registry import capabilities, implementation
from .results import assert_runtime_kinds, validate_product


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
            source_candidate_id=None, target_candidate_id=None, cancelled=lambda: False, expected_heads=None) -> dict:
        try:
            spec = capabilities()[capability]
        except KeyError:
            raise UnsupportedOperation(f"unknown scientific capability {capability!r}") from None
        missing = spec.missing()
        if missing:
            raise UnsupportedOperation("installed MolCrysKit lacks " + ", ".join(missing))
        if spec.target_required != (target_ref is not None):
            raise ValidationError(f"{capability} requires {2 if spec.target_required else 1} input revision(s)")
        assert_runtime_kinds(
            spec, ref=ref, source_candidate_id=source_candidate_id, target_ref=target_ref,
        )
        if ref is None and (not spec.source_optional or source_candidate_id or target_ref):
            raise ValidationError(f"{capability} requires a source revision")
        if target_candidate_id and target_ref is None:
            raise ValidationError("a target candidate requires its parent revision")
        if source_candidate_id and spec.kind in {"Structure", "StructureSet", "PeriodicBundle", "StatisticalDisorderModel"}:
            raise ValidationError("commit the parent candidate before building another structure from it")
        args = spec.parameters.model_validate({} if parameters is None else parameters)
        refs = [r for r in (ref, target_ref) if r is not None]
        heads = expected_heads if expected_heads is not None else [
            self.session.current_ref(r.id, r.frame_ref) for r in refs
        ]
        self._check(heads, cancelled)
        operands = []
        inputs = []
        for i, (r, handle) in enumerate(zip(refs, (source_candidate_id, target_candidate_id))):
            if handle:
                crystal, snap = self.session.candidate_input(handle, r)
            else:
                crystal, snap = None, self.session.snapshot(r)
            operands.append((crystal, snap))
            imported = self.session.snapshot(StructureRef(r.id, 1, r.frame_ref))
            inputs.append({"ref": r.to_dict(), "fingerprint": snap.fingerprint,
                           "source_sha256": dict(imported.provenance).get("source_sha256"),
                           "input_kind": "candidate" if handle else "revision", "member": f"inputs/{i}.json"})
            if handle:
                provenance = dict(snap.provenance)
                if "artifact_id" in provenance and "member_index" in provenance:
                    inputs[-1]["source_artifact"] = {"id": provenance["artifact_id"], "index": provenance["member_index"]}
        app_version, revision = implementation()
        recipe = {"capability": capability, "capability_version": 1, "atomaestro_version": app_version,
                  "atomaestro_commit": revision, "molcryskit_version": version("molcrys-kit"),
                  "input_kind": spec.input_kind,
                  "parameters": args.model_dump(mode="json"), "inputs": inputs}
        self._check(heads, cancelled)
        cache = self.artifacts.directory / "reports" / digest(encoded(recipe))
        if spec.kind == "AnalysisReport" and cache.is_file():
            return self.artifacts.read(cache.read_text(encoding="ascii"))
        source, source_snapshot = operands[0] if operands else (None, None)
        if source is None and ref is not None:
            source = self.session.checkout(ref)
        target, target_snapshot = operands[1] if target_ref else (None, None)
        if target is None and target_ref:
            target = self.session.checkout(target_ref)
        context = Inputs(
            source, source_snapshot, target, target_snapshot,
            cancelled=cancelled, artifacts=self.artifacts,
        )
        self._check(heads, cancelled)
        product = spec.run(context, args)
        data = validate_product(spec, product, to_jsonable(product.data))
        files = dict(product.files)
        for (crystal, snap), descriptor, handle in zip(operands, inputs, (source_candidate_id, target_candidate_id)):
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
                record = {"crystal": CrystalCodec().dump(outcome.crystal), "index_map": outcome.index_map,
                          "mappings": outcome.mappings, "diagnostics": outcome.diagnostics,
                          "invalid_structure_fields": sorted(outcome.invalid_structure_fields),
                          "site_orientations": outcome.site_orientations,
                          "lineage": [edge.as_dict() for edge in outcome.lineage],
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
        manifest = self.artifacts.put({
            **recipe, "kind": spec.kind, "status": product.status,
            "data": data, "structures": structures, "warnings": to_jsonable(product.warnings),
        }, files)
        if spec.kind == "AnalysisReport" and product.status == "reported":
            from tempfile import NamedTemporaryFile
            cache.parent.mkdir(exist_ok=True)
            with NamedTemporaryFile(dir=cache.parent, delete=False) as temporary:
                temporary.write(manifest["artifact_id"].encode("ascii"))
            try:
                Path(temporary.name).replace(cache)
            finally:
                Path(temporary.name).unlink(missing_ok=True)
        return manifest

    def _check(self, refs, cancelled):
        if cancelled():
            raise OperationRejected("scientific job was cancelled")
        for ref in refs:
            if self.session.current_ref(ref.id, ref.frame_ref) != ref:
                raise RevisionConflict("scientific input revision changed")

    def preview(self, artifact_id: str, index: int, *, property_policy=None):
        """Stage exactly one archived structure at the existing commit boundary."""
        artifact = self.artifacts.read(artifact_id)
        if artifact["status"] != "constructed" or not 0 <= index < len(artifact["structures"]):
            raise ValidationError("select a constructed output by its zero-based index")
        from ..effects.lineage import SiteLineage
        from ..effects.native_io import read_structure_member

        parent = artifact["inputs"][0]
        ref = StructureRef(**parent["ref"])
        self._check([ref], lambda: False)
        if self.session.snapshot(ref).fingerprint != parent["fingerprint"]:
            raise RevisionConflict("artifact source fingerprint differs from this revision")
        crystal, record = read_structure_member(
            self.artifacts.member(artifact, artifact["structures"][index]["member"])
        )

        record["site_orientations"] = {int(k): v for k, v in record.get("site_orientations", {}).items()}
        record["lineage"] = tuple(SiteLineage.from_dict(item) for item in record.get("lineage") or ())
        record["provenance"].update({"artifact_id": artifact_id, "member_index": index,
                                     "parameters": artifact["parameters"], "molcryskit_version": artifact["molcryskit_version"]})
        return self.session.preview_outcome(
            ref, artifact["capability"], Outcome(crystal=crystal, **record),
            parameters={"artifact_id": artifact_id, "member_index": index}, property_policy=property_policy,
        )
