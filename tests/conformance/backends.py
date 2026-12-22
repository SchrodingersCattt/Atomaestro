"""Every rendering backend and path named in issue #427.

Each entry records where its structural sizes come from today (the
inventory in docs/architecture/rendering-contract.md mirrors this) and
the adapter that measures it. A backend without an adapter stays listed
with ``adapter=None``; the ledger then carries a "no adapter yet" entry
so the gap fails loudly once someone adds one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from . import adapters
from .measure import Measurement


@dataclass(frozen=True)
class Backend:
    backend_id: str
    path: str
    sizes_from: str
    adapter: Callable[..., Measurement] | None
    # What the adapter measures: pixels, vector geometry, projected
    # primitives (geometry handed to a client renderer), draw packets,
    # terminal cells, or a browser framebuffer.
    level: str
    perspective: bool = True
    export_scale: bool = True
    # Test module that runs this backend's matrix (None: test_scale_unadapted.py).
    module: str | None = None
    # Case ids the backend runs, when it cannot run all of them.
    cases: tuple[str, ...] | None = None


BACKENDS: tuple[Backend, ...] = (
    Backend(
        "cpu_raster", "render/cpu/raster.py (RenderPlan -> PNG)",
        "analytic spheres/cylinders from _raster_radius in A; LinePrimitive width_px with a 0.5 px half-width floor (cell edges)",
        adapters.cpu_raster, "pixels", module="test_scale_cpu_raster.py",
    ),
    Backend(
        "cpu_vector_svg", "render/cpu/vector.py (RenderPlan -> SVG)",
        "projected mesh polygons in A; strokes width_px*72/dpi pt",
        adapters.cpu_vector_svg, "vector geometry", module="test_scale_cpu_vector.py",
    ),
    Backend(
        "cpu_vector_pdf", "render/cpu/vector.py (RenderPlan -> PDF)",
        "same vector_scene as SVG; written as compressed PDF content streams",
        None, "none",
    ),
    Backend(
        "matplotlib", "render/matplotlib.py (RenderPlan -> PNG/PDF/SVG)",
        "Circle patches with radius from the camera; cylinders as Line2D width 2*r*s; max(0.35 pt) line floor; 0.8 px sphere outline",
        adapters.matplotlib_png, "pixels", module="test_scale_matplotlib.py",
    ),
    Backend(
        "cpu_batch", "render/cpu/batch.py (trajectory / large-frame kernel, fast_cli, fast_animation)",
        "element radius table x atom_scale in A; bond half-width max(0.5 px, ...); cell_width_px",
        adapters.cpu_batch, "pixels", module="test_scale_cpu_batch.py",
    ),
    Backend(
        "gpu_packets", "render/gpu_packets.py (RenderPlan -> WebGPU draw packets)",
        "sphere/cylinder packets carry radii in A; lines _GPU_LINE_WIDTH_PX = 1, wider lines composited on the CPU",
        adapters.gpu_packets, "draw packets", module="test_scale_gpu.py",
    ),
    Backend(
        "gpu_raster", "render/gpu.py (WebGPU PNG; needs a graphics adapter)",
        "instanced analytic shapes from the packets",
        adapters.gpu_png, "pixels", module="test_scale_gpu.py",
    ),
    Backend(
        "plotly_plan", "render/plotly.py (RenderPlan -> Plotly figure)",
        "meshes -> Mesh3d in A; LinePrimitive -> Scatter3d line.width = width_px",
        adapters.plotly_plan, "projected primitives", module="test_scale_plotly.py",
    ),
    Backend(
        "plotly_legacy_mesh", "render/figures.py::build_figure, material mesh (Dash viewer, interactive HTML)",
        "Mesh3d spheres and bonds in A; unit cell as a mesh tube in A",
        adapters.plotly_legacy("plotly_legacy_mesh"), "projected primitives", module="test_scale_plotly.py",
    ),
    Backend(
        "plotly_legacy_flat", "render/figures.py::build_figure, material flat",
        "atoms: Scatter3d markers sized by flat_visual_pixel_scale (30 px/A, 3 px floor); bonds: Mesh3d in A",
        adapters.plotly_legacy("plotly_legacy_flat"), "projected primitives", module="test_scale_plotly.py",
    ),
    Backend(
        "plotly_legacy_fast", "render/figures.py::build_figure, fast_rendering",
        "atoms: Scatter3d markers from flat_projected_pixel_scale of the fitted viewport and figure size; bonds: Scatter3d lines (1.5 px floor)",
        adapters.plotly_legacy("plotly_legacy_fast"), "projected primitives", module="test_scale_plotly.py",
    ),
    Backend(
        "terminal", "tui/ (Textual terminal viewer, columns_per_angstrom)",
        "centres at columns_per_angstrom (0.25..32); atoms are single glyphs; bonds one cell wide",
        adapters.terminal, "terminal cells", perspective=False, export_scale=False, module="test_scale_terminal.py",
    ),
    Backend(
        "webgl", "render/webgl.py + render/assets/crystal_gl.js (standalone/offline and embedded viewer)",
        "per-atom drawn radius and bond radius from viewport_model (render/radius.py); cell tube 0.025 A; scale 0.465*min(w,h)/scene radius",
        None, "browser framebuffer", perspective=False, module="test_scale_webgl_browser.py",
        # Scale is set through the viewer's own wheel zoom (0.08x..50x of
        # its fit); rotation and extreme scales are not driven yet.
        cases=("base_40", "zoom_in_80", "zoom_out_20", "reset_40", "export2_40"),
    ),
    Backend(
        "flat_ortep", "ortep/flat_render.py (matplotlib 2D ORTEP publication figure)",
        "ellipses from ADPs in A; bond line width max(1.0, 12*bond_radius) pt, independent of scale",
        None, "none",
    ),
    Backend(
        "ortep_orbit", "frontend/assets/ortep_orbit.js (flat ORTEP orbit in the Dash viewer)",
        "line widths with max(1, ...) px floors",
        None, "none",
    ),
    Backend(
        "preview", "render/preview*.py (cached lightweight image previews)",
        "routes RenderPlans to the CPU or GPU backends; cache keys and sizes not checked here",
        None, "none",
    ),
    Backend(
        "interactive_html", "render/html_export.py (offline/embedded Plotly HTML, mattervis-interactive.js)",
        "the legacy Plotly figure, drawn by plotly.js in the browser",
        None, "none",
    ),
    Backend(
        "vtk_cube", "render/vtk_cube.py (experimental PyVista cube figure)",
        "VTK actors; experimental, not a RenderPlan backend",
        None, "none",
    ),
)

BACKENDS_BY_ID = {backend.backend_id: backend for backend in BACKENDS}
