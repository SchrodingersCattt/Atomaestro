"""Read-only artifact images from the existing CPU renderer and publication exports."""

from __future__ import annotations

from base64 import b64encode
from dataclasses import asdict, replace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from ..effects.errors import OperationRejected, RevisionConflict, ValidationError
from ..effects.refs import StructureRef
from ..workbench.artifacts import decode_structure_record, digest, encoded


TILE_PIXELS = 420
CONTACT_WIDTH, CONTACT_HEIGHT = 540, 260
MAX_ANIMATION_FRAMES = 128


def scene_context(backend, scene_id, query="", offset=0, limit=80):
    """Expose revision-local pick identities, with paged options for large cells."""
    if scene_id not in backend.scene_store.scenes:
        raise KeyError(scene_id)
    ref = backend.scientific_scene_ref(scene_id)
    session = backend.effect_session()
    snap = session.snapshot(ref)
    state = backend.get_state(scene_id)
    selected = []
    by_index = {s.global_index: s for s in snap.sites}
    for target in (state.get("selection") or {}).get("targets", []):
        index = target.get("source_index")
        if target.get("kind") != "atom" or not isinstance(index, int) or index not in by_index:
            continue
        site = by_index[index]
        selected.append({"site_id": site.site_id, "molecule_index": site.molecule_index,
                         "image": target.get("image_shift") or [0, 0, 0]})
    term = query.casefold()
    hits = [s for s in snap.sites if not term or term in
            f"{s.label} {s.site_id} {s.symbol} {s.molecule_index}".casefold()]
    if offset < 0 or not 1 <= limit <= 200:
        raise ValidationError("site options require a nonnegative offset and a limit from 1 to 200")
    return {
        "scene_id": scene_id, "label": state.get("scene_label") or ref.id, "ref": ref.to_dict(),
        "history": session.history_actions(ref),
        "fingerprint": snap.fingerprint, "artifact_id": state.get("scientific_artifact"),
        "selected": selected, "site_count": snap.n_sites, "matching_sites": len(hits),
        "sites": [{"site_id": s.site_id, "label": s.label, "symbol": s.symbol,
                   "molecule_index": s.molecule_index} for s in hits[offset:offset + limit]],
    }


def _input(board, manifest, index):
    item = manifest["inputs"][index]
    ref = StructureRef(**item["ref"])
    if item.get("member"):
        from ..effects.persistence import _crystal_from_payload
        native = decode_structure_record(board.artifacts.member(manifest, item["member"]))
        if native.get("fingerprint", item["fingerprint"]) != item["fingerprint"]:
            raise RevisionConflict("the native input differs from the scientific report fingerprint")
        name = (f"{ref.id} · candidate {item['fingerprint'][:10]}" if item.get("input_kind") == "candidate"
                else f"{ref.id} · revision {ref.revision}")
        return _crystal_from_payload(native["crystal"]), name
    if item.get("input_kind") == "candidate":
        raise ValidationError("this older artifact did not archive its candidate input geometry")
    if board.session.fingerprint(ref) != item["fingerprint"]:
        raise RevisionConflict("the displayed input differs from the artifact input")
    return board.session.checkout(ref), f"{ref.id} · revision {ref.revision}"


def _member(board, manifest, item):
    record = decode_structure_record(board.artifacts.member(manifest, item["member"]))
    from ..effects.persistence import _crystal_from_payload

    return _crystal_from_payload(record["crystal"]), item["label"]


def _trajectory(board, manifest, index, member=None):
    from molcrys_kit.io import read_extxyz

    name = member or manifest["data"].get("trajectory")
    if not name:
        return None
    with TemporaryDirectory() as directory:
        source = Path(directory) / "path.extxyz"
        source.write_bytes(board.artifacts.member(manifest, name))
        return read_extxyz(str(source), index=index)


def _frame(board, manifest, index, trajectory=None):
    from molcrys_kit.io import read_mol_crystal

    frames = manifest["data"].get("frames", [])
    if not 0 <= index < len(frames):
        raise ValidationError("path frame index is outside the artifact")
    row = frames[index]
    if trajectory is not None:
        crystal = trajectory[index]
    elif row.get("native_member"):
        crystal = _trajectory(board, manifest, 0, row["native_member"])
    else:
        crystal = _trajectory(board, manifest, index)
    if crystal is None:
        cif = board.artifacts.member(manifest, row["member"])
        crystal = read_mol_crystal(cif_text=cif.decode("utf-8"))
    return crystal, f"Image {index + 1} · λ {row['lambda']:.4g}"


def _plan(crystal, *, motion=False):
    from ..agent import prepare_render
    from ..render import RenderSpec, ViewSpec

    view = ViewSpec(display="cluster" if motion else "unit_cell", include_boundary_replicas=not motion)
    style = RenderSpec(width=TILE_PIXELS, height=TILE_PIXELS, scale=1, show_cell=not motion and all(crystal.pbc))
    source = crystal
    if motion:
        from ..effects.materialize import loaded_crystal_from_crystal
        source = loaded_crystal_from_crystal(crystal, name="path-frame")
    plan = prepare_render(source, view=view, render_spec=style)
    recipe = {"view_spec": asdict(view), "render_spec": asdict(style)}
    if motion:
        import numpy as np
        expected = {int(s.global_index): s.cartesian_position_A for s in crystal.get_site_records()}
        drawn = {p.metadata["source_index"]: p.metadata["_raster_center"] for p in plan.primitives
                 if p.metadata.get("kind") == "atom" and "_raster_center" in p.metadata}
        if drawn.keys() != expected.keys() or any(not np.allclose(drawn[i], p, atol=1e-6, rtol=0)
                                                  for i, p in expected.items()):
            raise ValidationError("the molecular motion view does not preserve the recorded Cartesian sites")
        recipe.update(source_sites=len(expected), displayed_sites=len(drawn), coordinate_basis="native Cartesian Å")
    return replace(plan, metadata={**plan.metadata, "view_recipe": recipe})


def _path_mode(manifest, requested):
    has_bounds = all(row.get("bounds_A") is not None for row in manifest["data"]["frames"])
    mode = requested or ("motion" if has_bounds else "cell")
    if mode not in {"motion", "cell"} or (mode == "motion" and not has_bounds):
        raise ValidationError("motion framing requires stored Cartesian bounds for every path image")
    return mode


def _path_camera(board, manifest, mode, frame):
    if mode == "cell":
        return _shared_camera([_plan(_input(board, manifest, i)[0]) for i in range(len(manifest["inputs"]))])
    import numpy as np
    from ..config import atom_radius
    from ..render.contracts import LinePrimitive, RenderSpec
    from ..render.isosurface_framing import fit_primitives
    from ..render.radius import rendered_atom_radius

    # Atom identity is pinned across path images. Both coordination choices
    # bound the renderer's atom envelopes even along a reactive path.
    symbols = {site.symbol for site in frame.get_site_records()}
    bond_radius = RenderSpec().bond_radius
    padding = max(rendered_atom_radius(element=s, stored_radius=atom_radius(s), representation="ball_stick",
                                       bond_radius=bond_radius, coordination=coordinated)
                  for s in symbols for coordinated in (True, False))
    bounds = np.asarray([row["bounds_A"] for row in manifest["data"]["frames"]], dtype=float)
    if bounds.ndim != 3 or bounds.shape[1:] != (2, 3) or not np.all(np.isfinite(bounds)):
        raise ValidationError("invalid Cartesian path bounds")
    lo, hi = bounds[:, 0].min(axis=0) - padding, bounds[:, 1].max(axis=0) + padding
    envelope = LinePrimitive("path-envelope", [[lo, hi]])
    return fit_primitives([envelope], width=TILE_PIXELS, height=TILE_PIXELS)


def _shared_camera(plans):
    from itertools import chain
    from ..render.isosurface_framing import fit_primitives

    return fit_primitives(tuple(chain.from_iterable(plan.primitives for plan in plans)),
                          width=TILE_PIXELS, height=TILE_PIXELS)


def _panel(plan, label):
    from ..render.preview import encode_preview_raster
    from ..render.preview_request import camera_payload

    png = encode_preview_raster(plan, backend="cpu", image_format="png")
    return {"label": label, "camera": camera_payload(plan), "png_sha256": digest(png), "plan_sha256": plan.fingerprint(),
            "viewport_pixels": [plan.width, plan.height], "options": plan.metadata.get("view_recipe", {}),
            "src": "data:image/png;base64," + b64encode(png).decode("ascii")}


def _vector_download(manifest, plans, labels, options, fmt, cancel):
    from ..render.cpu import render_vector

    files, panels = {}, []
    for index, (plan, label) in enumerate(zip(plans, labels)):
        if cancel():
            raise OperationRejected("vector export cancelled")
        name = f"panel-{index + 1}.{fmt}"
        output = render_vector(plan, format=fmt)
        files[name] = output.data
        panels.append({"member": name, "label": label, "camera": asdict(plan.camera),
                       "viewport_pixels": [plan.width, plan.height], "options": plan.metadata.get("view_recipe", {}),
                       "plan_sha256": plan.fingerprint()})
    recipe = {**options, "renderer": "cpu-vector", "format": fmt, "panels": panels}
    package = figure_package(manifest, recipe, files)
    return {"artifact_id": manifest["artifact_id"], "filename": "scientific-vector.zip",
            "download": b64encode(package).decode("ascii")}


def artifact_views(board, artifact_id, *, index=0, reference="source", contact_id=None,
                   fmt="png", view_mode=None, cancel):
    manifest = board.artifacts.read(artifact_id)
    if manifest["kind"] in {"PeriodicBundle", "StatisticalDisorderModel"}:
        raise ValidationError("use this artifact's own preview_image_member and native companions")
    if fmt not in {"png", "svg", "pdf"}:
        raise ValidationError("a scientific panel supports PNG, SVG or PDF")
    if type(index) is not int or index < 0:
        raise ValidationError("select a nonnegative output or frame index")
    if contact_id is not None:
        from .scientific_contact_view import contact_plan
        crystal, _ = _input(board, manifest, 0)
        plan, details = contact_plan(crystal, manifest, contact_id, CONTACT_WIDTH, CONTACT_HEIGHT)
        label = f"{details['kind'].replace('_', ' ')} · {details['distance_A']:.3g} Å"
        if fmt != "png":
            return _vector_download(manifest, [plan], [label], {"contact": details}, fmt, cancel)
        return {"artifact_id": artifact_id, "index": index, "reference": reference,
                "contact": details, "panels": [_panel(plan, label)]}
    if manifest["kind"] == "Path":
        crystal, label = _frame(board, manifest, index)
        view_mode = _path_mode(manifest, view_mode)
        choices = [(crystal, label)]
        camera = _path_camera(board, manifest, view_mode, crystal)
    else:
        if view_mode is not None:
            raise ValidationError("view_mode applies to path frames")
        members = manifest["structures"]
        if reference == "source":
            left = _input(board, manifest, 0)
        elif type(reference) is int and 0 <= reference < len(members):
            left = _member(board, manifest, members[reference])
        else:
            raise ValidationError("select an explicit comparison reference")
        if members and index < len(members):
            right = _member(board, manifest, members[index])
        elif not members and index == 0 and len(manifest["inputs"]) == 2:
            right = _input(board, manifest, 1)
        else:
            raise ValidationError("this artifact has no such comparison output")
        choices = [left, right]
        camera = None
    if cancel():
        raise OperationRejected("artifact view cancelled")
    plans = [_plan(crystal, motion=view_mode == "motion") for crystal, _ in choices]
    camera = camera or _shared_camera(plans)
    plans = [replace(plan, viewports=(replace(plan.viewports[0], camera=camera),)) for plan in plans]
    if fmt != "png":
        return _vector_download(manifest, plans, [label for _, label in choices],
                                {"index": index, "reference": reference, "view_mode": view_mode}, fmt, cancel)
    panels = []
    for plan, (_, label) in zip(plans, choices):
        if cancel():
            raise OperationRejected("artifact view cancelled")
        panels.append(_panel(plan, label))
    return {"artifact_id": artifact_id, "index": index, "reference": reference, "view_mode": view_mode, "panels": panels}


def path_movie(board, artifact_id, *, view_mode=None, cancel):
    from PIL import Image
    from ..render.animation import encode_frame_paths
    from ..render.animation_time import draw_time_label
    from ..render.preview import encode_preview_raster

    manifest = board.artifacts.read(artifact_id)
    frames = manifest["data"].get("frames", [])
    if manifest["kind"] != "Path" or not 1 <= len(frames) <= MAX_ANIMATION_FRAMES:
        raise ValidationError(f"GIF export requires a path with 1 to {MAX_ANIMATION_FRAMES} frames")
    view_mode = _path_mode(manifest, view_mode)
    trajectory = _trajectory(board, manifest, ":")
    first = _frame(board, manifest, 0, trajectory)[0]
    camera = _path_camera(board, manifest, view_mode, first)
    image_evidence = []
    with TemporaryDirectory() as directory:
        paths = []
        for i in range(len(frames)):
            if cancel():
                raise OperationRejected("animation export cancelled")
            crystal, frame_label = _frame(board, manifest, i, trajectory)
            plan = _plan(crystal, motion=view_mode == "motion")
            plan = replace(plan, viewports=(replace(plan.viewports[0], camera=camera),))
            file = Path(directory) / f"{i}.png"
            raw = encode_preview_raster(plan, backend="cpu", image_format="png")
            with Image.open(BytesIO(raw)) as image:
                draw_time_label(image, frame_label).save(file)
            image_evidence.append({"index": i, "lambda": frames[i]["lambda"], "plan_sha256": plan.fingerprint(),
                                   "options": plan.metadata["view_recipe"]})
            paths.append(file)
        movie = Path(directory) / "path.gif"
        encode_frame_paths(paths, movie, fps=6)
        content = movie.read_bytes()
    package = figure_package(manifest, {"camera": asdict(camera), "display_fps": 6, "view_mode": view_mode,
                                        "viewport_pixels": [TILE_PIXELS, TILE_PIXELS], "rendered_frames": image_evidence,
                                        "frames": frames, "renderer": "cpu"}, {"path.gif": content})
    return {"artifact_id": artifact_id, "filename": "path-animation.zip", "download": b64encode(package).decode("ascii")}


def figure_package(manifest, recipe, files):
    from .. import __version__ as viewer_version
    from .build_info import build_sha
    evidence = {"schema": "atomaestro.scientific-figure/v1", "artifact_id": manifest["artifact_id"],
                "atomaestro_version": viewer_version, "viewer_build": build_sha(), **recipe,
                "sha256": {k: digest(v) for k,v in files.items()}}
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", encoded(manifest))
        archive.writestr("view.json", encoded(evidence))
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()
