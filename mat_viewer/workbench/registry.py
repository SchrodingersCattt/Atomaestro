"""Discover the same executable descriptors for Python, CLI, TUI and Dash."""

from __future__ import annotations

from functools import lru_cache
from importlib.metadata import version

from .contracts import Capability, Inputs, Parameters, Product


def composition(inputs: Inputs, _params: Parameters) -> Product:
    return Product({"species_counts": inputs.snapshot.species_counts,
                    "n_sites": inputs.snapshot.n_sites,
                    "lattice": inputs.snapshot.lattice_parameters()})


@lru_cache(maxsize=1)
def capabilities() -> dict[str, Capability]:
    specs = [Capability("composition", "Composition and cell", "AnalysisReport", Parameters, composition)]
    return {spec.name: spec for spec in specs}


def describe() -> dict:
    return {"schema": "atomaestro.scientific-capabilities/v1",
            "molcryskit_version": version("molcrys-kit"),
            "capabilities": [spec.describe() for spec in capabilities().values()]}
