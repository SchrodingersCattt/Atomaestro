"""Discover the same executable descriptors for Python, CLI, TUI and Dash."""

from __future__ import annotations

from functools import lru_cache
from importlib.metadata import version

from .contracts import ArtifactRecord, Capability, Inputs, Parameters, Product


class Composition(Parameters):
    species_counts: dict[str, int]
    n_sites: int
    lattice: dict[str, float]


def composition(inputs: Inputs, _params: Parameters) -> Product:
    return Product({"species_counts": inputs.snapshot.species_counts,
                    "n_sites": inputs.snapshot.n_sites,
                    "lattice": inputs.snapshot.lattice_parameters()})


@lru_cache(maxsize=1)
def capabilities() -> dict[str, Capability]:
    from .analysis import SPECS as analysis_specs
    from .comparison import COMPARE
    from .construction import construction_specs
    from .counterfactual import SPECS as counterfactual_specs
    from .paths import specs as path_specs
    from .forward_crystals import SPECS as forward_crystals
    from .periodic_bundles import SPECS as periodic_bundles
    from .structural_edits import SPECS as structural_edits

    specs = [Capability("composition", "Composition and cell", "AnalysisReport", Parameters,
                        composition, data_model=Composition)]
    specs.extend(structural_edits)
    specs.extend(analysis_specs)
    specs.extend(construction_specs())
    specs.extend(counterfactual_specs)
    specs.append(COMPARE)
    specs.extend(path_specs())
    specs.extend(periodic_bundles)
    specs.extend(forward_crystals)
    return {spec.name: spec for spec in specs}


def describe() -> dict:
    return {"schema": "atomaestro.scientific-capabilities/v1",
            "molcryskit_version": version("molcrys-kit"),
            "artifact_schema": ArtifactRecord.model_json_schema(),
            "capabilities": [spec.describe() for spec in capabilities().values()]}
