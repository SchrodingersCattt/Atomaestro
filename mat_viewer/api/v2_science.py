"""Scientific jobs, immutable artifact downloads and explicitly staged outputs."""

from __future__ import annotations

from pathlib import Path

from flask import Response, jsonify, request, send_file

from ..effects.errors import UnsupportedOperation, ValidationError
from ..workbench.operands import ConstructionRequest, StatisticalDisorderOperand
from ..workbench.registry import capabilities, describe
from ..workbench.service import ScientificWorkbench


def workbench(backend):
    return ScientificWorkbench(backend.effect_session(), Path(backend.root_dir) / ".local" / "scientific-artifacts")


def _request_object():
    body = request.get_json()
    if not isinstance(body, dict):
        raise ValidationError("a scientific request must be a JSON object")
    return body


def required_ref(backend, payload, prefix=""):
    scene_id = payload.get(prefix + "scene_id")
    structure_id = payload.get(prefix + "structure_id")
    revision = payload.get("target_revision" if prefix else "expected_revision")
    if not scene_id or not structure_id or type(revision) is not int:
        raise ValidationError("specify each scene ID, structure ID and integer revision")
    return backend.scientific_scene_ref(scene_id, structure_id=structure_id, expected_revision=revision,
                                        frame_ref=payload.get(prefix + "frame_ref"))


def submit(backend, payload):
    board = workbench(backend)
    name = payload.get("capability")
    spec = capabilities().get(name) if isinstance(name, str) else None
    if not isinstance(name, str) or not name:
        raise ValidationError("capability is required")
    if spec is None:
        raise UnsupportedOperation(f"unknown scientific capability {name!r}")
    operand = payload.get("operand")
    fallback = payload.get("fallback_source")
    if fallback is not None:
        if operand is not None or spec.operand_model is not ConstructionRequest or not isinstance(fallback, dict):
            raise ValidationError("fallback_source requires a construction recipe and a scene address")
        operand = {"kind": "ConstructionRequest"}
        if spec.needs_active_revision(payload.get("parameters") or {}):
            operand["source"] = fallback
    addresses = {}
    refs = []
    if operand is not None:
        if not isinstance(operand, dict):
            raise ValidationError("a scientific operand must be a JSON object")
        old_fields = ("scene_id", "structure_id", "expected_revision", "frame_ref",
                      "target_scene_id", "target_structure_id", "target_revision", "target_frame_ref",
                      "source_candidate_id", "target_candidate_id")
        if any(key in payload for key in old_fields):
            raise ValidationError("pass the scene addresses inside the typed operand")
        operand = dict(operand)
        for role in ("source", "target"):
            if operand.get(role) is not None:
                pin = operand[role]
                if not isinstance(pin, dict):
                    raise ValidationError(f"the {role} must be a scene and revision address")
                ref = required_ref(backend, pin)
                operand[role] = {"ref": ref, "candidate_id": pin.get("candidate_id")}
                refs.append(ref)
        addresses["operand"] = operand
    else:
        has_revision = any(key in payload for key in ("scene_id", "structure_id", "expected_revision", "frame_ref"))
        ref = required_ref(backend, payload) if has_revision or not spec.source_optional else None
        target = required_ref(backend, payload, "target_") if payload.get("target_scene_id") else None
        addresses.update(ref=ref, target_ref=target, source_candidate_id=payload.get("source_candidate_id"),
                         target_candidate_id=payload.get("target_candidate_id"))
        # A legacy selection request may include the active scene. Its
        # statistical pair does not depend on that scene remaining current.
        if spec.operand_model is not StatisticalDisorderOperand:
            refs = [r for r in (ref, target) if r is not None]
    heads = [board.session.current_ref(r.id, r.frame_ref) for r in refs]
    return backend.scientific_jobs().submit(
        lambda cancelled: board.stage(name, parameters=payload.get("parameters"), **addresses,
                                    cancelled=cancelled, expected_heads=heads),
        publish=board.artifacts.publish, capability=name,
    )


def register_science_routes(v2, backend) -> dict:
    @v2.get("/science/capabilities")
    def science_capabilities():
        return jsonify(describe())

    @v2.get("/science/jobs")
    def science_jobs():
        return jsonify({"jobs": backend.scientific_jobs().list()})

    @v2.post("/science/jobs")
    def science_submit():
        return jsonify(submit(backend, _request_object())), 202

    @v2.get("/science/jobs/<job_id>")
    @v2.delete("/science/jobs/<job_id>")
    def science_job(job_id):
        jobs = backend.scientific_jobs()
        return jsonify(jobs.cancel(job_id) if request.method == "DELETE" else jobs.status(job_id))

    @v2.get("/science/artifacts")
    def science_artifacts():
        return jsonify(workbench(backend).artifacts.list(int(request.args.get("limit", 20)),
                                                        request.args.get("before")))

    @v2.get("/science/artifacts/<artifact_id>")
    def science_artifact(artifact_id):
        return jsonify(workbench(backend).artifacts.read(artifact_id))

    @v2.get("/science/artifacts/<artifact_id>/export")
    def science_export(artifact_id):
        return send_file(workbench(backend).artifacts.path(artifact_id).resolve(),
                         mimetype="application/zip", as_attachment=True, download_name=f"{artifact_id}.zip")

    @v2.get("/science/artifacts/<artifact_id>/members/<path:member>")
    def science_member(artifact_id, member):
        artifacts = workbench(backend).artifacts
        return Response(artifacts.member(artifacts.read(artifact_id), member),
                        mimetype="application/octet-stream")

    @v2.post("/science/artifacts/<artifact_id>/bind")
    def science_bind(artifact_id):
        from ..app.scientific_layers import bind

        body = _request_object()
        visible = body.get("visible", True)
        if type(visible) is not bool:
            raise ValidationError("visible must be a boolean")
        artifact = workbench(backend).artifacts.read(artifact_id)
        ref = required_ref(backend, body)
        return jsonify(bind(backend, artifact, body["scene_id"], ref,
                            visible=visible, selected=body.get("contact_id"),
                            network_index=body.get("network_index"), kinds=body.get("kinds")))

    @v2.post("/science/artifacts/<artifact_id>/preview")
    def science_preview(artifact_id):
        body = _request_object()
        if type(body.get("index")) is not int:
            raise ValidationError("supply the integer index of a single output")
        destination = body.get("destination")
        if destination is not None and not isinstance(destination, dict):
            raise ValidationError("destination must be a scene and revision address")
        ref = required_ref(backend, destination) if destination is not None else None
        result = workbench(backend).preview(artifact_id, body["index"], destination_ref=ref,
                                           property_policy=body.get("property_policy"))
        return jsonify(result.to_dict())

    return {}
