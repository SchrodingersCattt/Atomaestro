"""Read-only scientific selectors, image jobs and figure downloads for Dash and agents."""

from base64 import b64decode
from functools import partial
from io import BytesIO
import json
from struct import unpack

from flask import jsonify, request, send_file

from ..app.science_views import artifact_views, figure_package, path_movie, scene_context, site_targets
from ..effects.errors import RevisionConflict, ValidationError
from .v2_science import required_ref, workbench


def _download(data, name):
    return send_file(BytesIO(data), mimetype="application/zip", as_attachment=True, download_name=name)


def _captured_render_metadata(body):
    """Keep bounded browser evidence separate from the server's scientific manifest."""
    policy = body.get("captured_ortep_adp")
    if policy is None:
        return {}
    if not isinstance(policy, dict) or not isinstance(policy.get("mode"), str) or not policy["mode"]:
        raise ValidationError("captured_ortep_adp requires a display mode")
    probability = policy.get("probability")
    if type(probability) not in (float, int) or not 0 < probability < 1:
        raise ValidationError("captured_ortep_adp requires a probability between zero and one")
    try:
        # The renderer owns optional, version-specific lengths and ceilings.
        size = len(json.dumps(policy, allow_nan=False, ensure_ascii=True))
    except (ValueError, RecursionError) as exc:
        raise ValidationError("captured_ortep_adp must be finite JSON") from exc
    if size > 2048:
        raise ValidationError("captured_ortep_adp exceeds the 2 KiB render metadata limit")
    return {"captured_render_metadata": {"ortep_adp": policy}}


def register_science_view_routes(v2, backend):
    @v2.get("/science/scenes/<scene_id>")
    def scientific_scene_context(scene_id):
        return jsonify(scene_context(backend, scene_id, request.args.get("q", ""),
                                     int(request.args.get("offset", 0)), int(request.args.get("limit", 80))))

    @v2.post("/science/scenes/<scene_id>/targets")
    def scientific_site_targets(scene_id):
        body = request.get_json() or {}
        return jsonify(site_targets(backend, scene_id, body.get("site_ids"), body.get("fingerprint")))

    @v2.post("/science/artifacts/<artifact_id>/views")
    def scientific_artifact_views(artifact_id):
        board = workbench(backend)
        body = request.get_json() or {}
        mode = body.get("mode", "panels")
        if mode == "gif":
            render = partial(path_movie, board, artifact_id, view_mode=body.get("view_mode"))
        elif mode == "panels":
            render = partial(artifact_views, board, artifact_id, index=body.get("index", 0),
                             reference=body.get("reference", "source"), contact_id=body.get("contact_id"),
                             fmt=body.get("format", "png"), view_mode=body.get("view_mode"))
        else:
            raise ValidationError("view mode must be panels or gif")
        return jsonify(backend.scientific_jobs().submit(
            lambda cancel: render(cancel=cancel), pool="display",
        )), 202

    @v2.get("/science/artifacts/<artifact_id>/views/<job_id>/export")
    def scientific_view_export(artifact_id, job_id):
        job = backend.scientific_jobs().status(job_id)
        result = job.get("result", {})
        if job["status"] != "ready" or result.get("artifact_id") != artifact_id:
            raise ValidationError("the view is unavailable for this artifact")
        if "download" in result:
            return _download(b64decode(result["download"]), result["filename"])
        manifest = workbench(backend).artifacts.read(artifact_id)
        files, descriptions = {}, []
        for i, panel in enumerate(result["panels"]):
            name = f"panel-{i + 1}.png"
            files[name] = b64decode(panel["src"].split(",", 1)[1])
            descriptions.append({"member": name, "label": panel["label"], "camera": panel["camera"],
                                 "plan_sha256": panel["plan_sha256"], "viewport_pixels": panel["viewport_pixels"],
                                 "options": panel["options"]})
        return _download(figure_package(manifest, {"index": result["index"], "reference": result["reference"],
                                                   "contact": result.get("contact"), "view_mode": result.get("view_mode"),
                                                   "renderer": "cpu",
                                                   "panels": descriptions}, files),
                         "scientific-comparison.zip")

    @v2.post("/science/artifacts/<artifact_id>/figure")
    def scientific_figure_capture(artifact_id):
        # A page capture includes its own Plotly camera, which may be newer
        # than the last server camera acknowledgement during a drag.
        if request.content_length is not None and request.content_length > 12 * 1024 * 1024:
            raise ValidationError("figure upload exceeds 12 MiB")
        body = request.get_json()
        ref = required_ref(backend, body)
        scene = backend.get_state(body["scene_id"])
        manifest = workbench(backend).artifacts.read(artifact_id)
        if (not manifest["inputs"] or manifest["inputs"][0]["ref"] != ref.to_dict()
                or scene.get("scientific_artifact") != artifact_id):
            raise RevisionConflict("the report is not bound to the displayed source")
        if (body.get("render_revision") != scene.get("render_revision") or
                any(body[k] != scene.get(k) for k in ("display_version", "scene_generation") if k in body)):
            raise RevisionConflict("the scene changed while capturing its figure")
        png = b64decode(body.get("png", ""), validate=True)
        if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) < 24 or png[12:16] != b"IHDR":
            raise ValidationError("expected a PNG from the displayed figure")
        from ..app.selectors import stored_state
        recipe = stored_state(scene)
        recipe.update(_captured_render_metadata(body))
        recipe.update(renderer="plotly", camera=body["camera"], scene_id=body["scene_id"],
                      render_revision=scene["render_revision"], structure=ref.to_dict(),
                      viewport_pixels=list(unpack(">II", png[16:24])))
        return _download(figure_package(manifest, recipe, {"figure.png": png}), "scientific-figure.zip")

    return {}
