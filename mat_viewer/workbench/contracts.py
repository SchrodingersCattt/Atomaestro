"""Versioned capability descriptors and the in-process MolCrysKit adapter boundary.

An adapter reads private crystal copies. Only EffectSession can publish a
scientific revision. Binary companions are explicit members of the export.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import import_module
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict

from ..effects.operations import Outcome
from ..effects.snapshot import ScientificSnapshot


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


ArtifactKind = Literal["AnalysisReport", "Structure", "StructureSet", "Path", "PeriodicBundle"]


@dataclass(frozen=True)
class Inputs:
    crystal: Any
    snapshot: ScientificSnapshot
    target: Any = None
    target_snapshot: ScientificSnapshot | None = None


@dataclass
class Product:
    """Report data, explicitly selectable outputs, and named companion files.

    Only supply structures for selectable scientific outputs. Paths and
    bundles keep their ordered frames, mappings and graph sidecars in files.
    An adapter may return a qualified scientific refusal with its evidence.
    """

    data: dict[str, Any]
    structures: list[tuple[str, Outcome]] = field(default_factory=list)
    files: dict[str, bytes] = field(default_factory=dict)
    warnings: list[Any] = field(default_factory=list)
    status: Literal["reported", "constructed", "rejected", "indeterminate"] = "reported"


@dataclass(frozen=True)
class Capability:
    name: str
    title: str
    kind: ArtifactKind
    parameters: type[Parameters]
    run: Callable[[Inputs, Any], Product]
    requires: tuple[str, ...] = ()
    target_required: bool = False

    def missing(self) -> list[str]:
        missing = []
        for path in self.requires:
            module, name = path.rsplit(".", 1)
            try:
                getattr(import_module(module), name)
            except (AttributeError, ImportError):
                missing.append(path)
        return missing

    def describe(self) -> dict:
        missing = self.missing()
        return {
            "name": self.name, "title": self.title, "version": 1,
            "input_kind": "Structure", "target_required": self.target_required,
            "output_kind": self.kind, "parameters": self.parameters.model_json_schema(),
            "available": not missing, "missing": missing, "requires": list(self.requires),
        }
