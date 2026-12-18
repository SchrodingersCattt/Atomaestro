"""Pin, defect, and removal condition for each MolCrysKit workaround."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from typing import NamedTuple

from ..capabilities import MOLCRYSKIT_MINIMUM, MOLCRYSKIT_UPPER

# PIN records the original workaround baseline; the CI pin is separate.
# PKG owns pyproject.toml. The declared project range is
# built from the one copy in ``mat_viewer.capabilities``;
# tests/structure/test_mck_version_gate.py asserts it equals the
# molcrys-kit requirement in pyproject.toml. SUPPORTED_RELEASES is the subset
# the adapter tests verified. A release inside the declared range still runs;
# only an outside or unparseable release is refused.
PIN = "0.9.0"
DECLARED_RANGE = f">={MOLCRYSKIT_MINIMUM},<{MOLCRYSKIT_UPPER}"
SUPPORTED_RELEASES = ("0.9.0", "0.9.1", "0.10.0")

# ``MolCrysKitCompatibilityError.reason`` values.
NOT_INSTALLED = "not_installed"
UNPARSEABLE = "unparseable"
OUT_OF_RANGE = "out_of_range"
IN_RANGE = "in_range"

_DISTRIBUTION = "molcrys-kit"
_MODULE = "molcrys_kit"
# Cache-key marker when no installed release can be read.
_UNAVAILABLE_TOKEN = "unavailable"


class MolCrysKitCompatibilityError(RuntimeError):
    """The installed MolCrysKit is missing, unparseable, or outside the declared range."""

    def __init__(self, message: str, *, reason: str = OUT_OF_RANGE) -> None:
        super().__init__(message)
        self.reason = reason

    @property
    def detail(self) -> str:
        """Short resolution detail. Parse failures are not called out-of-range."""

        if self.reason == NOT_INSTALLED:
            return "MolCrysKit is not installed"
        if self.reason == UNPARSEABLE:
            return "the installed MolCrysKit version is not a PEP 440 version"
        return f"MolCrysKit is outside the declared range {DECLARED_RANGE}"


# PEP 440 public and local version syntax (PEP 440, Appendix B). Alternate
# spellings normalise as the PEP specifies: alpha/beta/c/pre/preview, rev/r,
# and the implicit ``-N`` post-release.
_VERSION = re.compile(
    r"""
    ^\s*v?
    (?:(?P<epoch>[0-9]+)!)?
    (?P<release>[0-9]+(?:\.[0-9]+)*)
    (?P<pre>[-_.]?(?P<pre_l>alpha|a|beta|b|preview|pre|c|rc)[-_.]?(?P<pre_n>[0-9]+)?)?
    (?P<post>(?:-(?P<post_n1>[0-9]+))|(?:[-_.]?(?P<post_l>post|rev|r)[-_.]?(?P<post_n2>[0-9]+)?))?
    (?P<dev>[-_.]?(?P<dev_l>dev)[-_.]?(?P<dev_n>[0-9]+)?)?
    (?:\+(?P<local>[a-z0-9]+(?:[-_.][a-z0-9]+)*))?
    \s*$
    """,
    re.VERBOSE | re.IGNORECASE,
)
_PRE_RANK = {
    "a": 0, "alpha": 0,
    "b": 1, "beta": 1,
    "rc": 2, "c": 2, "pre": 2, "preview": 2,
}
# Ordering sentinels inside the comparison key (PEP 440 / packaging order):
# a dev release of a final version sorts before its pre-releases, a final
# version after them; no post-release sorts first; no dev release sorts last.
_DEV_ONLY_PRE = (-1, 0)
_FINAL_PRE = (max(_PRE_RANK.values()) + 1, 0)
_NO_POST = -1
_NO_DEV = (1, 0)


class _Version(NamedTuple):
    """Comparison key of a public version. Local labels are dropped."""

    key: tuple
    base: tuple[int, tuple[int, ...]]
    prerelease: bool


@lru_cache(maxsize=32)
def _parse_version(text: str) -> _Version | None:
    match = _VERSION.match(str(text))
    if match is None:
        return None
    epoch = int(match.group("epoch") or 0)
    # Trailing zeros do not change a release: 0.9 == 0.9.0.
    parts = [int(part) for part in match.group("release").split(".")]
    while parts and parts[-1] == 0:
        parts.pop()
    release = tuple(parts)
    pre = None
    if match.group("pre"):
        pre = (_PRE_RANK[match.group("pre_l").lower()], int(match.group("pre_n") or 0))
    post = None
    if match.group("post"):
        post = int(match.group("post_n1") or match.group("post_n2") or 0)
    dev = int(match.group("dev_n") or 0) if match.group("dev") else None
    if pre is None:
        pre_key = _DEV_ONLY_PRE if post is None and dev is not None else _FINAL_PRE
    else:
        pre_key = pre
    key = (
        epoch,
        release,
        pre_key,
        _NO_POST if post is None else post,
        _NO_DEV if dev is None else (0, dev),
    )
    return _Version(key, (epoch, release), pre is not None or dev is not None)


def _required(text: str) -> _Version:
    parsed = _parse_version(text)
    if parsed is None:
        raise ValueError(f"declared MolCrysKit bound {text!r} is not a PEP 440 version")
    return parsed


_FLOOR = _required(MOLCRYSKIT_MINIMUM)
_CEILING = _required(MOLCRYSKIT_UPPER)
_VERIFIED = frozenset(_required(release).key for release in SUPPORTED_RELEASES)


def _within_declared_range(found: _Version) -> bool:
    """``>=floor,<ceiling`` with PEP 440 rules; an installed pre-release counts.

    ``<ceiling`` excludes pre-releases of the ceiling itself (``0.11.0rc1``,
    ``0.11.0.dev0``) because the ceiling is a final release.
    """

    if found.key < _FLOOR.key or not found.key < _CEILING.key:
        return False
    return not (
        found.prerelease and not _CEILING.prerelease and found.base == _CEILING.base
    )


@lru_cache(maxsize=1)
def _detected_version() -> str | None:
    """Read the installed release once per process.

    Distribution metadata comes first. An importable ``molcrys_kit`` without
    dist-info (a source checkout on ``sys.path``) falls back to its
    ``__version__``; an empty string means it is importable but unversioned.
    ``None`` means it is not installed.
    """

    try:
        return version(_DISTRIBUTION)
    except PackageNotFoundError:
        pass
    try:
        module = import_module(_MODULE)
    except ImportError:
        return None
    found = getattr(module, "__version__", None)
    return "" if found is None else str(found)


def clear_installed_version_cache() -> None:
    """Forget the cached installed release, for tests that swap installations."""

    _detected_version.cache_clear()


def installed_molcryskit_version() -> str:
    """Return the installed ``molcrys-kit`` version, read once per process."""

    found = _detected_version()
    if found is None:
        raise MolCrysKitCompatibilityError(
            "molcrys-kit is not installed; the declared range is "
            f"molcrys-kit{DECLARED_RANGE}",
            reason=NOT_INSTALLED,
        )
    return found


def installed_version_token() -> str:
    """The installed release for cache keys, or a fixed marker when unavailable."""

    try:
        return installed_molcryskit_version()
    except MolCrysKitCompatibilityError:
        return _UNAVAILABLE_TOKEN


def classify_release(found: str) -> str:
    """Return ``in_range``, ``out_of_range``, or ``unparseable`` for ``found``."""

    parsed = _parse_version(found)
    if parsed is None:
        return UNPARSEABLE
    return IN_RANGE if _within_declared_range(parsed) else OUT_OF_RANGE


def release_in_declared_range(found: str) -> bool:
    """Return whether ``found`` is inside the declared range."""

    return classify_release(found) == IN_RANGE


def release_is_verified(found: str) -> bool:
    """Whether ``found`` is a verified release. Local labels are ignored (PEP 440)."""

    parsed = _parse_version(found)
    return parsed is not None and parsed.key in _VERIFIED


def unverified_release_warning(found: str | None = None) -> dict[str, str] | None:
    """A structured notice for an in-range release the adapter tests have not verified.

    Verified releases, unparseable versions, and versions outside the declared
    range produce no notice. Those are refused by
    :func:`require_supported_molcryskit`.
    """

    if found is None:
        found = installed_molcryskit_version()
    if not release_in_declared_range(found) or release_is_verified(found):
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
    return resolution.with_warnings((notice,))


def require_supported_molcryskit() -> str:
    """Refuse MolCrysKit that is missing, unparseable, or outside the declared range.

    A release inside that range returns, including dev, pre, post, and local
    builds (an editable install reports ``0.9.2.dev0+g...``). When it is not a
    verified release, callers record :func:`unverified_release_warning` and
    still run the resolver. The check does not edit package metadata.
    """

    found = installed_molcryskit_version()
    outcome = classify_release(found)
    if outcome == UNPARSEABLE:
        shown = repr(found) if found else "no version"
        raise MolCrysKitCompatibilityError(
            f"MolCrysKit reports {shown}, which is not a PEP 440 version. "
            f"The declared range is {DECLARED_RANGE}. Disorder resolution and "
            "the 0.9 workarounds are refused.",
            reason=UNPARSEABLE,
        )
    if outcome == OUT_OF_RANGE:
        raise MolCrysKitCompatibilityError(
            f"MolCrysKit {found} is outside the declared range {DECLARED_RANGE}. "
            "Disorder resolution and the 0.9 workarounds are refused.",
            reason=OUT_OF_RANGE,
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
        id="supercell-bond-records",
        summary="Lift source bonds, periodic images and roles into the repeated crystal.",
        applies_to=f"molcrys-kit=={PIN}",
        upstream=(
            "create_supercell drops explicit periodic bond records in 0.9.0 and 0.9.1. "
            "No numbered upstream issue is recorded in Atomaestro."
        ),
        removal="Delete when create_supercell preserves signed BondRecords and periodic rank.",
    ),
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
    Workaround(
        id="cif-parallel-images",
        summary="Prefer recorded home contacts when opposite periodic images tie.",
        applies_to=f"molcrys-kit=={PIN}",
        upstream=(
            "0.9.0 picks the first parallel ASE neighbour for its simple graph "
            "and get_supercell copies that embedding without the parallel records. "
            "No numbered upstream issue is recorded in Atomaestro."
        ),
        removal=(
            "Delete when the CIF reader and supercell builder preserve the same "
            "periodic contacts regardless of neighbour enumeration order."
        ),
    ),
)
