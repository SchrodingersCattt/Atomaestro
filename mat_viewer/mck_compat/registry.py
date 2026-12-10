"""Pin, defect, and removal condition for each MolCrysKit workaround."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version


# CI installs 0.9.0. PKG owns pyproject.toml. The declared project range is
# >=0.9.0,<0.10.0. SUPPORTED_RELEASES is the subset the adapter tests verified.
# A release inside the declared range still runs; only an outside release is refused.
PIN = "0.9.0"
DECLARED_RANGE = ">=0.9.0,<0.10.0"
_RANGE_FLOOR = (0, 9, 0)
_RANGE_CEILING = (0, 10, 0)
SUPPORTED_RELEASES = ("0.9.0", "0.9.1")


class MolCrysKitCompatibilityError(RuntimeError):
    """The installed MolCrysKit is outside the declared 0.9 range."""


def installed_molcryskit_version() -> str:
    """Return the installed distribution version of ``molcrys-kit``."""

    try:
        return version("molcrys-kit")
    except PackageNotFoundError as exc:
        raise MolCrysKitCompatibilityError(
            "molcrys-kit is not installed; the declared range is "
            f"molcrys-kit{DECLARED_RANGE}"
        ) from exc


def _numeric_release(text: str) -> tuple[int, int, int] | None:
    core = str(text).strip().split("+", 1)[0].split("-", 1)[0]
    numbers: list[int] = []
    for piece in core.split("."):
        if not piece.isdigit():
            return None
        numbers.append(int(piece))
    if len(numbers) < 2:
        return None
    while len(numbers) < 3:
        numbers.append(0)
    return (numbers[0], numbers[1], numbers[2])


def release_in_declared_range(found: str) -> bool:
    """Return whether ``found`` is inside ``>=0.9.0,<0.10.0``."""

    parsed = _numeric_release(found)
    return parsed is not None and _RANGE_FLOOR <= parsed < _RANGE_CEILING


def unverified_release_warning(found: str | None = None) -> dict[str, str] | None:
    """A structured notice for an in-range release the adapter tests have not verified.

    Verified releases and versions outside the declared range produce no notice.
    Outside versions are refused by :func:`require_supported_molcryskit`.
    """

    if found is None:
        found = installed_molcryskit_version()
    if found in SUPPORTED_RELEASES or not release_in_declared_range(found):
        return None
    verified = ", ".join(SUPPORTED_RELEASES)
    return {
        "source": "atomaestro",
        "category": "UnverifiedMolCrysKit",
        "message": (
            f"MolCrysKit {found} is inside {DECLARED_RANGE}. The resolver ran. "
            f"Adapter tests have verified {verified}."
        ),
    }


def with_unverified_release(resolution):
    """Attach the in-range notice without changing the resolution status."""

    from ..structure.disorder_status import DisorderResolution

    if not isinstance(resolution, DisorderResolution):
        return resolution
    try:
        notice = unverified_release_warning()
    except MolCrysKitCompatibilityError:
        return resolution
    if notice is None:
        return resolution
    if any(
        isinstance(item, dict) and item.get("category") == "UnverifiedMolCrysKit"
        for item in resolution.warnings
    ):
        return resolution
    return DisorderResolution(
        status=resolution.status,
        detail=resolution.detail,
        path=resolution.path,
        error_type=resolution.error_type,
        error_message=resolution.error_message,
        warnings=resolution.warnings + (notice,),
    )


def require_supported_molcryskit() -> str:
    """Refuse MolCrysKit outside ``>=0.9.0,<0.10.0``.

    A release inside that range returns. When it is not in
    ``SUPPORTED_RELEASES``, callers record :func:`unverified_release_warning`
    and still run the resolver. The check does not edit package metadata.
    """

    found = installed_molcryskit_version()
    if not release_in_declared_range(found):
        raise MolCrysKitCompatibilityError(
            f"MolCrysKit {found} is outside the declared range {DECLARED_RANGE}. "
            "Disorder resolution and the 0.9 workarounds are refused."
        )
    return found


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
