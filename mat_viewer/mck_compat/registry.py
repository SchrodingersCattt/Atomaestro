"""Pin, defect, and removal condition for each MolCrysKit workaround."""

from __future__ import annotations

from dataclasses import dataclass


# CI installs this exact release. The project range is >=0.9.0,<0.10.0.
PIN = "0.9.0"


@dataclass(frozen=True)
class Workaround:
    """One temporary compensation and the condition that deletes it."""

    id: str
    summary: str
    applies_to: str
    upstream: str
    removal: str


WORKAROUNDS: tuple[Workaround, ...] = (
    Workaround(
        id="cli-periodic-chain-request",
        summary="Decode a periodic-chain JSON request through the MolCrysKit CLI module.",
        applies_to=f"molcrys-kit=={PIN}",
        upstream=(
            "0.9.0 publishes load_chain_request only on "
            "molcrys_kit.cli.periodic_chain_cmd. No public operations or io "
            "loader exists. No numbered upstream issue is recorded in Atomaestro."
        ),
        removal=(
            "Delete when a public loader outside molcrys_kit.cli accepts the "
            "same JSON request and returns templates, rules, and the chain spec."
        ),
    ),
    Workaround(
        id="reorient-bond-records",
        summary="Rewrite declared bond vectors and integer images after crystal reorientation.",
        applies_to=f"molcrys-kit=={PIN}",
        upstream=(
            "reorient_crystal in 0.9.0 leaves the legacy Cartesian bond vectors "
            "and per-molecule bond records in the input frame. No numbered "
            "upstream issue is recorded in Atomaestro."
        ),
        removal=(
            "Delete when reorient_crystal rotates those declared vectors and "
            "their integer images into the new basis and rejects a non-integer residual."
        ),
    ),
    Workaround(
        id="graph-node-symbols",
        summary="Write element symbols onto NetworkX nodes before the stoichiometry matcher.",
        applies_to=f"molcrys-kit=={PIN}",
        upstream=(
            "analysis.stoichiometry compares node attribute 'symbol', but "
            "0.9.x molecule graphs built for the forward writer can omit it. "
            "No numbered upstream issue is recorded in Atomaestro."
        ),
        removal=(
            "Delete when molecule.get_graph() nodes already carry the chemical "
            "symbol the stoichiometry matcher reads."
        ),
    ),
    Workaround(
        id="unique-symbol-isomorphism",
        summary="Require one element-labelled graph isomorphism after MolCrysKit molecule matching.",
        applies_to=f"molcrys-kit=={PIN}",
        upstream=(
            "match_molecules in 0.9.0 can return an atom map that is not the unique "
            "symbol-labelled isomorphism of the two molecule graphs. No numbered "
            "upstream issue is recorded in Atomaestro."
        ),
        removal=(
            "Delete when the public molecule matcher reports a unique "
            "element-labelled atom map, or refuses a nonunique one, without a "
            "viewer-side GraphMatcher."
        ),
    ),
)
