"""Discover the same executable descriptors for Python, CLI, TUI and Dash."""

from __future__ import annotations

from functools import lru_cache
from importlib.metadata import version
from pathlib import Path
import subprocess

from .contracts import ArtifactRecord, Capability, Inputs, Parameters, Product


@lru_cache(maxsize=1)
def implementation() -> tuple[str, str | None]:
    """Identify the running build even in a worktree without a generated version."""
    from .. import __version__
    root = Path(__file__).resolve().parents[2]
    commit = None
    if (root / ".git").exists():
        try:
            result = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True,
                check=True, timeout=3,
            )
            commit = result.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            from .._version import __commit_id__ as commit
        except ImportError:
            pass
    return __version__, commit


class Composition(Parameters):
    species_counts: dict[str, int]
    n_sites: int
    lattice: dict[str, float | None]


def composition(inputs: Inputs, _params: Parameters) -> Product:
    return Product({"species_counts": inputs.snapshot.species_counts,
                    "n_sites": inputs.snapshot.n_sites,
                    "lattice": inputs.snapshot.lattice_parameters()})


@lru_cache(maxsize=1)
def capabilities() -> dict[str, Capability]:
    from .analysis import SPECS as analysis_specs
    from .comparison import COMPARE
    from .carving import SPECS as carving
    from .crystal_builders import SPECS as builders
    from .replica_assembly import SPECS as replicas
    from .counterfactual import SPECS as counterfactual_specs
    from .paths import specs as path_specs
    from .forward_crystals import SPECS as forward_crystals
    from .periodic_bundles import SPECS as periodic_bundles
    from .scientific_io import SCIENTIFIC_IO
    from .structural_edits import SPECS as structural_edits

    specs = [Capability("composition", "Composition and cell", "AnalysisReport", Parameters,
                        composition, data_model=Composition)]
    specs.extend(structural_edits)
    specs.extend(analysis_specs)
    specs.extend((*carving, *builders, *replicas))
    specs.extend(counterfactual_specs)
    specs.append(COMPARE)
    specs.extend(path_specs())
    specs.extend(periodic_bundles)
    specs.extend(forward_crystals)
    specs.append(SCIENTIFIC_IO)
    names = [spec.name for spec in specs]
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise ValueError("duplicate scientific capability: " + ", ".join(repeated))
    return {spec.name: spec for spec in specs}


def describe() -> dict:
    return {"schema": "atomaestro.scientific-capabilities/v1",
            "molcryskit_version": version("molcrys-kit"),
            "artifact_schema": ArtifactRecord.model_json_schema(),
            "capabilities": [spec.describe() for spec in capabilities().values()]}
