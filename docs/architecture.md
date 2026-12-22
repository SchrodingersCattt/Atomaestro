# Atomaestro Architecture

Atomaestro has one chemistry source and several explicitly selected output
frontends. The base installation owns the complete browser-independent static
path; an optional frontend may consume the same `RenderPlan`, but it may not
recompute chemical identity or silently replace another backend.

```mermaid
flowchart TB
    input["CIF / ASE-supported structure / trajectory"]
    mck["MolCrysKit\nchemical structure source"]
    records["SiteRecord · BondRecord\nFormulaUnitSelection · RingGeometry"]
    select["Atomaestro selection and display copies\nformula unit · unit cell · ASU · cluster"]
    specs["ViewSpec · CameraSpec · RenderSpec"]
    plan["RenderPlan\ntriangles · lines/arcs · text"]

    input --> mck --> records --> select
    select --> plan
    specs --> plan

    plan --> cpu["CPU backend (base)\nZ-buffer + per-pixel fragments\nBSP + geometric splitting"]
    plan --> plotly["Plotly adapter [plotly]"]
    plan --> gpu["Native GPU adapter [gpu]\nopaque offscreen PNG"]
    cpu --> png["PNG"]
    cpu --> vector["true-vector PDF / SVG"]
    cpu --> frames["CPU frames"]
    frames --> animation["GIF / MP4 encoder [animation]"]
    plotly --> html["HTML / WebGL"]
    plotly --> kaleido["Plotly static export [plotly-export]"]
    gpu --> gpu_png["PNG (explicit, optional)"]

    cube["Cube grid [cube]\noptional marching cubes"] --> select
    web["Dash · REST · WebSocket [web]"] --> specs
    tui["Textual UI [tui]"] --> select
```

## Scientific effects

Display, Analysis, and Operate are separate effects. Display changes a
view. Analysis reads one immutable snapshot. Operate commits a new
structure revision through `EffectSession`. The commit checks
`expected_revision` and saves `.local/effect-session.json` under one
file lock, so two processes cannot both publish the same revision. The
legacy `supercell` shorthand remains a display repeat. Details and the
structural commands are in
[display-operate-analysis.md](architecture/display-operate-analysis.md).

## Ownership

| Layer | Owns | Must not own |
|---|---|---|
| MolCrysKit | symmetry-expanded sites, molecule and ASU identity, PBC bonds, ADPs, rings, formula-unit selection | cameras, colors, output formats |
| Atomaestro selection | which public records and periodic images are displayed | re-perceived bonds or private MolCrysKit `.info` fields |
| representation | ball-and-stick, ball, space filling, wireframe, ORTEP, vdw, flat illustration, aromatic circle/disk | renderer selection |
| shading | smooth, flat, ORTEP axes/hatch | chemical topology or output format |
| camera | one homogeneous orthographic/perspective transform and clipping contract | chemistry or backend fallback |
| backend | CPU, Plotly, or optional GPU conversion of an existing `RenderPlan` | changing representation or chemistry |
| encoder/frontend | HTML, Web service, TUI, GIF/MP4, Cube mesh extraction | implicit installation or backend switching |

ORTEP, `vdw`, and `flat_illustration` are representations. `shading="flat"`
is per-face triangle shading. `material="flat"` is the billboard technique
(and, with ORTEP, the 2D publication path). Neither flag is
`flat_illustration`. `cpu`/`plotly`/`gpu` are backends. Those choices remain
independent in both the Python contracts and the CLI. Every sphere
representation draws a fixed multiple of MolCrysKit's van der Waals radius
(`ball_stick` 0.20×, `ball` 0.35×, `space_filling`/`vdw` 1.0×) with the bond
radius as the only floor; see the
[atom radius policy](agents/scene_api.md#atom-radius-policy).

## Static rendering

Every visible object is compiled from the bottom up into backend-neutral
primitives. Atoms and ellipsoids become triangle meshes; bonds and polyhedron
surfaces become meshes and edge segments; aromatic circles and ORTEP hatches
become depth-tested line segments; labels remain text.

The PNG renderer keeps one global opaque Z-buffer and a per-pixel list of
transparent fragments. The PDF/SVG renderer clips and triangulates surfaces,
splits intersecting polygons with a BSP, and splits strokes at projected
occlusion boundaries before writing vector paths. An embedded full-page PNG
is not a vector backend.

Structural sizes follow the physical-scale contract in
[rendering-contract.md](architecture/rendering-contract.md): radii, bond
radii and cell edges are in Å and scale with the camera, and sampling
(DPR, export scale) never changes px/Å. The conformance suite in
`tests/conformance/` measures every backend against it. Its ledger lists
the backends that do not meet the contract yet.

## Embedded previews

`POST /api/v2/preview` prepares the same `RenderPlan` as a static render
and returns a cached CPU PNG or WebP, or an explicit GPU PNG. Matplotlib
is not used. The image is a static raster. Activating the preview ticket
returns one complete Plotly document for that plan. The cache is
process-local and partitioned by caller namespace; the cache key does
not include the namespace, and tickets are the only retrieval handle.
Details are in [preview_api.md](agents/preview_api.md).

## Dependency direction

The base path may import only base dependencies. Optional modules are loaded
at the operation that needs them. The extra names below are the published `atomaestro` distribution on PyPI
and this checkout. The predecessor `matter-vis` 0.0.6 used the same extra
names. Install extras as `python -m pip install "atomaestro[web]"` or, in
a checkout, `python -m pip install -e ".[web]"`:

- Plotly HTML: `atomaestro[plotly]`;
- Plotly static export: `atomaestro[plotly-export]`;
- Dash, REST, and WebSocket: `atomaestro[web]`;
- Web/API screenshots and the Web UI's Plotly static export:
  `atomaestro[plotly-export,web]` (requirements `web-screenshot` and
  `static-web-export`);
- terminal UI: `atomaestro[tui]`;
- Cube isosurfaces: `atomaestro[cube]`;
- GIF/MP4 encoding: `atomaestro[animation]`.
- native offscreen PNG/GIF/MP4: `atomaestro[gpu]` (wgpu; runtime device probe required; GIF/MP4 also need `atomaestro[animation]`).

The GPU backend is explicit. It lowers the same immutable `RenderPlan`,
draws opaque meshes and instanced spheres, cylinders, and solid ellipsoids,
and composites depth-disabled lines together with lines that are not one
pixel wide, using each viewport's own camera and pixel crop. That composite
is an intended line pass. A depth-disabled stroke stays in front of a
depth-tested one, and a depth-tested stroke is hidden where the GPU depth
is nearer. The backend does not apply CPU supersampling or the CPU sphere
and cylinder tessellation controls. It does not evaluate surface-material
coefficients or lighting rigs other than the historical matte `studio_soft`
shade; any other preset or rig raises `GPUUnsupportedError` instead of
being drawn as that shade. Transparent primitives, dashed lines, and text
are rejected. It never substitutes the CPU renderer when the optional
dependency, the device, or a primitive is unavailable. CPU PNG and
true-vector PDF/SVG remain the reference paths.

Cube isosurface meshes carry one shading record copied from the
surface-material library: ambient, diffuse, specular, shininess, specular
tint, and Fresnel when it is not neutral. Opacity is the object alpha and
is not part of that record. Light strength stays on the lighting rig; a
light scale on this record is rejected and is not folded into the
coefficients. This adapter does not keep a private preset table. The CPU
surface shader evaluates the copied record, including Fresnel and a base
specular tint. `shade_albedo`, Matplotlib, and Plotly reject a non-neutral
Fresnel record or a non-white specular tint instead of rewriting it.
Plotly mesh and volume traces receive in-range coefficients unchanged.
Plotly's shader clamps the Lambert sum and uses Cook-Torrance highlights,
so those pixels are not identical to the CPU where the sum exceeds 1. A
coefficient outside the interval Plotly can store is rejected rather than
clamped. The GPU backend rejects the mesh instead of drawing a flat color.
The material does not add a scalar field or a colormap; a second color cube
remains the albedo.

`mat-vis capabilities` and `mat-vis render --check` are the authoritative
dependency resolver. No skill or installer maintains a second dependency
table.

`tests/architecture` resolves internal module imports, follows transitive
dependencies and checks strongly connected components. Workbench modules and
native structure codecs must remain acyclic across package boundaries.
The loader owns in-memory crystal-to-bundle projection in
`loader.bundle_builder`. Rendering can read a native structure through the
loader. State changes belong to the effect session. The fast CI job checks
these boundaries before running the rest of the suite.

## Development web server

`mat-vis serve` and `python -m mat_viewer.app.factory` start Flask's
single-process development server. That process is the local viewer, not
a production deployment boundary, and it does not trust forwarded client
addresses. The default bind address is `127.0.0.1`. A non-loopback bind is
refused at startup unless the operator set `ATOMAESTRO_API_TOKEN` in the
environment, and a token shorter than 32 characters is refused for any
bind. The token is not a command-line flag and is not written into
responses, the page, or the perf log.

REST and WebSocket share one request decision. With no token configured,
a loopback TCP peer whose `Host` is `localhost` or a loopback address
needs no token, so the local Dash page and a local client keep working
without setup. That exemption is dropped when the request carries
`Forwarded`, `X-Forwarded-*`, or `Via`: a same-host reverse proxy that
rewrites `Host` would otherwise make every outside caller look local.
A loopback peer that presents any other `Host` is rejected, as is every
non-loopback peer. Once a token is configured, every client must present
it, the local browser included (it prompts for the token as the HTTP
Basic password and then holds an HttpOnly session cookie). Other local
users on a shared machine are therefore also outside the boundary.
When `Origin` or `Referer` is present it must match `Host`; `Origin: null`
is rejected. A missing browser source is a non-browser client and is
allowed only under the host and token rules. `POST /api/` accepts
`application/json`, `multipart/form-data`, and a request with no content
type and no body; the check reads headers only and never consumes the
body. `text/plain` and form-urlencoded bodies are rejected.
Other methods stay available to a local client that sends no body. Preset
save and load ignore any client
`allow_external` field. Paths stay inside the process-local directory
unless the process was started with `mat-vis serve --allow-external-presets`
or `ATOMAESTRO_ALLOW_EXTERNAL_PRESETS`. The operator's startup preset path
remains readable and writable, and a later save rechecks the same path. A
relative startup path is resolved against the launch directory when the
backend starts, so it names the same file for the whole process.
Request bodies are capped in the boundary: upload routes at 32 MiB plus
multipart framing, every other request (JSON APIs, other multipart posts,
Dash callbacks) at 128 MiB. A declared length over the cap is rejected
with `413` before the body is read; a chunked body is read through a
bounded input that stops one byte past the cap. The cap does not use
Flask's per-request `max_content_length` setter, which only Flask 3.1
provides. Layout failures return a fixed summary. A background upload
failure returns one sanitized line of the parser message. The traceback
stays in the server log.

## Live API session

An already-open Dash page and an external script share one `SceneStore`
in one process. `WEB_CONCURRENCY`, `MATTERVIS_WORKERS`, and
`GUNICORN_WORKERS` greater than 1 are refused, as is a gunicorn
`-w`/`--workers` count greater than 1 in `GUNICORN_CMD_ARGS` or on its
command line: the journal, poll fence, and scene snapshots are not
shared across worker processes. Per-page tables (intent locks, watched
scenes, comparison slots, projection tickets) keep a bounded number of
entries and drop the oldest idle ones.
An intent that names `client_id` or `client_seq` takes that client's
intent lock before the backend lock, and no code path takes them in the
other order: an intent type added by a backend mixin (for example
`set_source_frame`) overrides the intent body that runs inside the client
lock instead of calling `apply_intent` while it holds the backend lock.
Work done outside the backend lock, such as parsing a source frame, is
committed only after a compare-and-set against the scene identity it was
started for (structure, bundle, source and scene generation).
`POST /api/v2/state`, `POST /api/v2/intent`, scene CRUD, and the figure
WebSocket all commit through `ViewerBackend`. That commit schedules a
complete frame on `AsyncRenderWorker` when the change needs one, and
publishes a lightweight `view_update` when it does not. The page applies
those journal envelopes over the existing WebSocket, falling back to
`GET /api/v2/view-updates`. Both transports read one journal. The `cursor`
on that response is the sequence counter from the same snapshot as
`updates`, not a later counter read after the copy. Scene-list changes
travel in the same snapshot and journal as `scene_catalog`. A broadcast
write queues a poll snapshot for the scene it changed. Another scene keeps
its own queued snapshot. A WebSocket `subscribe_figure` may name
`scene_id` and `client_id`; the snapshot for that connection is that
scene, and its `version` is the version stamped on that state. The page rebuilds the existing tab strip
and keeps the selected tab unless the caller explicitly focuses a scene,
the selected scene has been removed, this page clicked Duplicate, or this
page committed a structural supercell. Duplicate and Commit each select
the new scene on this page only. Other pages keep their tab because the
catalog is published with `focus: false`. Commit names the shared-history
operand revision. When the visible scene is an older revision of that
same structure, Commit does not run and the status names both revisions.
Control widgets follow the existing
agent-state poll, which re-reads the selected scene when its version clocks
move. That poll runs when the idle state-sync probe finds work for the page
(see [Idle synchronization](reliability-scene-delivery.md#idle-synchronization)),
not on every clock tick. In-process GUI edits that already own the gesture
do not echo that gesture back through the poll.

Publication is scene-scoped. A figure, camera, or sidebar capture for
scene A does not apply to scene B. `layout.scene.uirevision` includes the
scene id, so two scenes that share a structure and viewport do not keep
one WebGL camera. A queued camera relayout checks the scene id, generation,
server session and camera revision when it runs. Wheel and acknowledged
camera writes check those clocks again when Plotly resolves the relayout,
before touching the controller that is now on the graph. Duplicating a
scene schedules a complete frame for the copy. A build that is already
running is published only when its
generation, render revision, and camera revision are still current; a
newer complete-frame identity is requeued, and an older one is dropped.
`update_view` supplies that frame from the requesting browser's mounted
figure: a process-wide camera or display classification does not skip the
frame when the mounted figure still belongs to another scene. The delivery
contract is `docs/reliability-scene-delivery.md`.

## CIF upload and native extension files

Uploaded CIFs are named from a content hash plus the sanitized filename.
`POST /api/v1/upload` and `POST /api/v2/upload` stop reading at 32 MiB and
reject a larger body, declared or chunked, before the filename is
registered. The stored name
still passes through the existing filename sanitizer. Artifact ids are
still the 64-character lowercase hex digest checked before any path is used.
Each request writes a private temporary file. The backend lock covers
concurrent requests in one process and publishes that file only when the
destination is absent. A later retry does not replace the published path.
It checks the full digest when the file can be read, and that read does
not hold the backend lock. A Windows sharing violation retries that digest
read a few times. If the bytes still cannot be read, the retry fails and
leaves the published file in place. Equal size is not treated as a
verified digest. A readable file whose digest differs is left unchanged
and the retry fails.

Native structure writes mark candidate CIFs read-only until host shutdown.
Failed and cancelled candidates, and retained files at shutdown, are made
owner-writable before deletion. A deletion error does not replace the
original write failure. Windows can then remove the same files POSIX would
remove.

The read-only deletion case and the Win32 `CreateFileW` share-mode cases
run in CI on `windows-latest`. A result that skips those cases does not
meet this contract.

The upload manifest and a saved preset are replaced with `os.replace`
after `fsync`, keeping the file's permission bits, retrying a Windows
sharing violation a few times, and syncing the directory where the
platform allows it. A failed write leaves the previous file. Each
manifest copy carries a sequence; a copy older than the one already
written is skipped, so a slow writer cannot put back an older upload
record. Loading a preset
builds the replacement scene store and its generation clocks first, then
publishes that store, the preset, and a cleared journal together, and
drops every queued poll snapshot of the replaced store.
Scientific blobs are leased in the catalog from staging until
publication. Orphan cleanup decides and deletes inside one catalog write
transaction, skips leased and young blobs, and leaves a file it cannot
delete for a later pass; a cleanup failure never fails a publication.
Reloading bond policy rebuilds bundles outside the bundle lock, then
advances each open scene's render revision and queues a new figure.

## Documentation of the render interface

Atomaestro is a pure render interface. Stable docs describe geometry, bond
graphs, and display modes: which public records and periodic images are
shown, and how a backend lowers an existing `RenderPlan`. Chemistry
semantics — molecule grouping, PBC unwrapping, packing shells, shape
classification, disorder resolution, slabs, and related provenance — are
documented in MolCrysKit, the chemistry source in the diagram above.

Do not document chemistry heuristics (ionic or halide whitelists,
`is_ionic_solid` gates) as renderer behavior.

In-scope render, CLI, WebGL session/upload, architecture, and user-visible
display-policy changes update these docs in the same pull request. Missing
docs on an in-scope change is review P1. Paths, the out-of-scope list, and
the pull request template are in
[CONTRIBUTING.md](../CONTRIBUTING.md#documentation-policy).

## Scene-store shutdown

`ViewerBackend.close()` signals the persistence thread, stops scientific
jobs and the extension writer, stops render executors with a fixed wait,
joins that thread, and flushes the scene store in a `finally` block. Workers still running after that wait are
detached from interpreter shutdown and `workers_quiescent` is false.
The detach drops CPython's private shutdown registries because a running
thread cannot be marked daemon through the public setter. A registry
that is not present is skipped, and the pool stays non-quiescent.
The backend lock is not held across the scene-file replace. `save` and
`flush_durable` share one flush lock from snapshot through conditional
clean. A mutation that arrives during the replace stays dirty. A final
flush that leaves the store dirty raises `SceneStorePersistError`.
The lock order, the bounds, and the root cause of the shutdown hang
are in `docs/reliability-worker-shutdown.md`.


### Mercury import ownership

`loader/mryx_adapter.py` consumes MolCrysKit `read_mryx_atoms` output and feeds
the existing ASE/canonical bundle pipeline. The dependency is the `desktop`
extra of the commit named in `pyproject.toml`, because `read_mryx` imports
defusedxml from that extra. Container/XML parsing and structural
semantics live only upstream. Native MRYX uploads use the existing asynchronous
job and filename-safety path, selecting the first stored structure; frame-aware
loaders expose the ordered document. The adapter still asks upstream for every
stored structure up front, so MRYX iteration is not a bounded-memory stream.
See [input limitations](mryx.md).
