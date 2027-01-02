# Scientific workbench in the browser

Open **Scientific workbench** beneath the Display / Analysis / Operations tabs.
The drawer identifies the Scene, scientific revision and site count. Its task
list comes from the installed scientific capability registry. Choose a second
Scene when the task takes two inputs. The form accepts ordinary scalar values,
and arrays or nested specifications as JSON. **Parameter JSON** shows the
complete request for editing. A source-site field can use stable IDs from the
selector or the current viewport selection. Use the search field on large inputs.
Construction uses the active revision when a recipe borrows its cell, symmetry
or molecular templates. A fully specified recipe keeps the same artifact ID
across Scenes. Select the destination Scene when staging an independent output.

**Run** returns a background job. **Cancel job** drops a result that has not
been published. A content-addressed archive that already exists is left on
disk. View and movie jobs use a separate worker from the science calculation.
Reports show inputs, parameters, warnings and producer data. An agent can bind
a report to the same Scene through the API while the drawer is open. A report
bound to another Scene stays there until the user selects that Scene. The
drawer can be closed while a scientific job finishes.
**Saved results and jobs** lists queued and running work, failed jobs and
archived results. Open or download an older result by its capability, input
revision and fingerprint. Reopening a saved result leaves the active tab
selected. Native periodic bundles can be opened from their structure and graph
sidecar, and the paired-file controls preserve multiline CIF and JSON data.
The scientific I/O task shows each projection field as preserved, changed,
lost, absent or unverified. A strict export exposes the reason for a refusal.
The native scientific JSON companion can be uploaded into a new Scene with
the same underlying scientific fingerprint.

A chemistry report lists its rings in MolCrysKit cycle order, and a
validation report lists its checks. **Highlight N sites** on a ring or finding
selects every drawn atom of those source sites in the viewport, including
periodic copies. The status line counts sites that are not drawn. The button is
offered only while the report matches the current source; it changes the
selection, not the report or structure. Target-validation findings have no
button because their site IDs belong to the other structure.

For interaction and polyhedron-network reports, select a contact to inspect
its source identities, periodic image and geometry. Filter by interaction
kind or conditional network. A network result exposes its translation rank
and boundary classification. **Hide layer** hides those contacts in the
existing viewport. Showing the layer again uses the saved result.
Selecting a contact also opens a fitted detail beside its metrics. A
hydrogen-bond detail shows the donor and acceptor molecules at the reported
lattice images. A network detail shows both shell centres and their shared
vertices. The visible dashed segment, endpoint labels, integer images and
source IDs come from the selected contact. The detail can be exported when
the Scene is displaying a different packing view.

Construction and counterfactual outputs can be compared against the source or
another generated member. The CPU renderer fits one camera to both panels.
When the validation capability is installed, **Validate output** checks the
selected candidate. **Commit selected output** advances the source revision
once and opens the committed Scene on the initiating page. Select a previous
result to return to its candidate set.
**Undo structural commit** restores the preceding scientific revision.
**Redo structural commit** restores the same committed result and its
fingerprint. Both actions carry the displayed revision and operate on that
structure's history. Other tabs keep their selected Scene.
**Compare changes** runs the structured comparison on the source and staged
output. The disorder ensemble's **Assign realizations to supercell positions**
control lists the choices for every cell and requires an explicit realization
at each position. That assignment replays the open disorder archive. The
page controller does not project the images: job requests, revision
addresses, and the in-flight job map are separate scripts, and the CPU
panels come from the artifact projection service.

Path results show a slider labelled with the producer's image index and λ.
**Molecular motion** fits a single camera to the stored Cartesian bounds of all
images with room for their rendered atoms. Each site is shown once in its
recorded, unwrapped position. **Unit cell** retains the packing view and cell
outline. Older paths with no stored Cartesian bounds open in the cell view.
Use **Play path** or scrub to a single
image to review its warnings and mappings. **Download path animation** writes a
GIF at six images per second, the frame table and camera evidence. The frame
rate controls playback. The GIF and vector export record the selected framing
mode. A scrub reads one indexed native frame from a current path archive.
The source trajectory and scientific companion files
are available from **Companion files** or **Archive ZIP**.

| Download | Contents |
|---|---|
| Report JSON | The complete scientific manifest with source fingerprints and parameters |
| Archive ZIP | The manifest and every digest-checked scientific companion |
| Figure + evidence | The selected CPU contact detail when open, or the current Plotly PNG. The ZIP includes the manifest, resolved camera, pixel dimensions, render information and image digests. |
| Images + evidence | The CPU-rendered comparison or selected path image, its shared camera, the manifest and PNG digests |
| SVG + evidence / PDF + evidence | Native CPU vector paths, polygons, strokes and labels for the selected contact, pair, or path frame. Each panel has its own resolved view recipe and SHA-256. |

## Presentation API

Routes below use the `/api/v2` prefix.

| Route | Request and result |
|---|---|
| `GET /science/scenes/<scene_id>` | Scientific ref, fingerprint, current artifact ID, viewport-selected scientific site IDs/images and paged source-site options. Supply `q`, `offset` and `limit` (1–200) to search them. An image is the lattice translation from the source site to the drawn atom, including the translation of a compact formula unit. |
| `POST /science/scenes/<scene_id>/targets` | `{"site_ids":[...],"fingerprint":"..."}` returns `targets` (viewport atom selection targets for every drawn copy) and `missing_site_ids`. A fingerprint other than the current source is refused. Read-only; post the targets to `/selection/targets` to select them. |
| `POST /science/artifacts/<id>/views` | `{"index":0,"reference":"source"}` draws a source/output pair. An integer reference compares two generated members. A source-free construction shows its selected output. Two-input reports can compare their inputs. Use `{"view_mode":"native"}` for the signed periodic graph, symmetry groups or marginal occupancy projection. For paths, the index selects one archived frame, and `view_mode` selects `motion` or `cell`. Pass `contact_id` for a source-linked contact view and `format` of `png`, `svg` or `pdf` for its output. `{"mode":"gif"}` schedules a labelled GIF for up to 128 path images. Poll the returned scientific job ID. |
| `GET /science/artifacts/<id>/views/<job_id>/export` | A ZIP for the completed view job, including the scientific manifest and view recipe |
| `POST /science/artifacts/<id>/figure` | Bind the result first. Supply its Scene ID, structure ID, expected revision, render revision, actual page camera and a base64-encoded PNG. For a Plotly frame carrying ORTEP metadata, include the optional `captured_ortep_adp` object from its layout. The download records it in `view.json` under `captured_render_metadata.ortep_adp` alongside the browser camera and image. The server checks the source binding and frame revisions for every capture. |

These presentation calls read the sealed artifact. Scientific commit and
analysis use the [shared workbench API](scientific_workbench.md).
