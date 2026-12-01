# Scientific workbench in the browser

Open **Scientific workbench** beneath the Display / Analysis / Operations tabs.
The drawer identifies the Scene, scientific revision and site count. Its task
list comes from the installed scientific capability registry. Choose a second
Scene when the task takes two inputs. The form accepts ordinary scalar values,
and arrays or nested specifications as JSON. **Parameter JSON** shows the
complete request for editing. A source-site field can use stable IDs from the
selector or the current viewport selection. Use the search field on large inputs.

**Run** returns a background job. **Cancel job** discards a pending result.
Reports show inputs, parameters, warnings and producer data. An agent can bind
a report to the same Scene through the API while the drawer is open. A report
bound to another Scene stays there until the user selects that Scene. The
drawer can be closed while a scientific job finishes.

For interaction and polyhedron-network reports, select a contact to inspect
its source identities, periodic image and geometry. Filter by interaction
kind or conditional network. A network result exposes its translation rank
and boundary classification. **Hide layer** hides those contacts in the
existing viewport. Showing the layer again uses the saved result.

Construction and counterfactual outputs can be compared against the source or
another generated member. The CPU renderer fits one camera to both panels.
When the validation capability is installed, **Validate output** checks the
selected candidate. **Commit selected output** advances the source revision
once and opens the committed Scene on the initiating page. Select a previous
result to return to its candidate set.

Path results show a slider labelled with the producer's image index and λ.
Frames share an endpoint-fitted camera. **Download path animation** writes a
GIF at six images per second, the frame table and camera evidence. The frame
rate controls playback. The source trajectory and scientific companion files
are available from **Companion files** or **Archive ZIP**.

| Download | Contents |
|---|---|
| Report JSON | The complete scientific manifest with source fingerprints and parameters |
| Archive ZIP | The manifest and every digest-checked scientific companion |
| Figure + evidence | The displayed Plotly PNG, the manifest, the Scene's view settings and camera, and the PNG digest |
| Images + evidence | The CPU-rendered comparison or selected path image, its shared camera, the manifest and PNG digests |

## Presentation API

Routes below use the `/api/v2` prefix.

| Route | Request and result |
|---|---|
| `GET /science/scenes/<scene_id>` | Scientific ref, fingerprint, current artifact ID, viewport-selected scientific site IDs/images and paged source-site options. Supply `q`, `offset` and `limit` (1–200) to search them. |
| `POST /science/artifacts/<id>/views` | `{"index":0,"reference":"source"}` draws one source/output pair. An integer reference compares two generated members. Two-input reports can compare their inputs. For paths, the index selects one archived frame. `{"mode":"gif"}` schedules a GIF for up to 128 path images. Poll the returned scientific job ID. |
| `GET /science/artifacts/<id>/views/<job_id>/export` | A ZIP for the completed view job, including the scientific manifest and view recipe |
| `POST /science/artifacts/<id>/figure` | Bind the result first. Supply its Scene ID, structure ID, expected revision, render revision, actual page camera and a base64-encoded PNG. The server checks the displayed binding and packages the evidence with the image. |

These presentation calls read the sealed artifact. Scientific commit and
analysis use the [shared workbench API](scientific_workbench.md).
