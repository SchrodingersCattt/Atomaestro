"""Per-atom disorder record and the three rules built on it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

#: Key under which :func:`mat_viewer.disorder.resolve` stores a resolved record.
RECORD_KEY = "_disorder"
_BLANK = ("", ".", "?")
_MISSING = object()


@dataclass(frozen=True)
class DisorderRecord:
    """What the model knows about one atom.

    ``alternative`` is ``None`` for an atom without competing alternatives.
    ``provenance`` is ``cif_part``, ``inferred`` or ``symmetry`` for an atom
    that has one, else ``None``.
    """

    assembly: str
    alternative: str | None
    occupancy: float
    provenance: str | None


def _field(atom: Any, name: str, default: Any = None) -> Any:
    if isinstance(atom, Mapping):
        return atom.get(name, default)
    return getattr(atom, name, default)


def _has(atom: Any, name: str) -> bool:
    if isinstance(atom, Mapping):
        return name in atom
    return hasattr(atom, name)


def _unit(value: Any, default: float = 1.0) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return default


def occupancy(atom: Any) -> float:
    """Crystallographic occupancy of a site record (1.0 when not recorded)."""
    value = _field(atom, "occ", _MISSING)
    if value is _MISSING or value is None:
        value = _field(atom, "occupancy", 1.0)
    try:
        return float(value)
    except (TypeError, ValueError):
        return 1.0


def site_tags(atom: Any) -> tuple[str, str]:
    """The CIF ``(assembly, group)`` tokens as written, ``"."`` when blank."""
    da = str(_field(atom, "da", _field(atom, "disorder_assembly")) or ".").strip()
    dg = str(_field(atom, "dg", _field(atom, "disorder_group")) or ".").strip()
    return da or ".", dg or "."


def tag_values(atom: Any) -> tuple[Any, Any]:
    """``(assembly, group)`` exactly as a record carries them, for metadata."""
    return (
        _field(atom, "disorder_assembly", _field(atom, "da")),
        _field(atom, "disorder_group", _field(atom, "dg")),
    )


def part_token(atom: Any) -> Any:
    """The PART naming this atom: its CIF group, else an inferred alternative."""
    group = tag_values(atom)[1]
    if part_number(group) == 0 and group in (None, "", ".", "?", 0, "0"):
        stored = _field(atom, RECORD_KEY)
        if stored:
            return stored["alternative"]
    return group


def part_number(token: Any) -> int:
    """A CIF disorder group as an integer; 0 means "no group"."""
    text = str(token if token is not None else "").strip()
    if text in _BLANK:
        return 0
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return 0


def tag_record(atom: Any) -> tuple[str, str | None, str | None]:
    """``(assembly, alternative, provenance)`` from the CIF tags alone."""
    assembly, token = site_tags(atom)
    assembly = "" if assembly in _BLANK else assembly
    group = token if token not in _BLANK and token != "0" else None
    if group is None:
        return assembly, None, None
    if group.startswith("-") and len(group) > 1:
        # SHELX negative PART: no bonds to the symmetry equivalents.
        image = _field(atom, "_symop_index", 0) or 0
        return assembly, f"{group}@{image}", "symmetry"
    return assembly, group, "cif_part"


def record(atom: Any) -> DisorderRecord:
    """The resolved record, or the CIF tags for an atom never resolved."""
    stored = _field(atom, RECORD_KEY)
    if stored:
        assembly, alternative, provenance = (
            stored["assembly"], stored["alternative"], stored["provenance"]
        )
    else:
        assembly, alternative, provenance = tag_record(atom)
    return DisorderRecord(assembly, alternative, occupancy(atom), provenance)


def inference_state(atoms) -> str | None:
    """How the grouping of ``atoms`` was obtained.

    ``None`` when nothing was inferred, ``"ambiguous"`` when any inferred
    group is a compromise, else ``"inferred"``.
    """
    flags = [
        entry["ambiguous"]
        for entry in (_field(atom, RECORD_KEY) for atom in atoms)
        if entry and "ambiguous" in entry
    ]
    if not flags:
        return None
    return "ambiguous" if any(flags) else "inferred"


def is_classified(atom: Any) -> bool:
    """Whether the loader decided major/minor for this site."""
    return _has(atom, "_is_minor")


def is_resolved(atom: Any) -> bool:
    """Whether :func:`mat_viewer.disorder.resolve` gave the atom an alternative."""
    stored = _field(atom, RECORD_KEY)
    return bool(stored) and stored["alternative"] is not None


def may_bond(a: Any, b: Any) -> bool:
    """False only for two different alternatives of one assembly."""
    left, right = record(a), record(b)
    return (
        left.alternative is None
        or right.alternative is None
        or left.assembly != right.assembly
        or left.alternative == right.alternative
    )


def is_minor(atom: Any) -> bool:
    """Whether the loader put this atom in a non-major alternative.

    Raw PART strings and occupancy are never read here: ordered
    special-position atoms can look the same as disorder in those fields.
    """
    if _has(atom, "_is_minor"):
        return bool(_field(atom, "_is_minor"))
    return bool(_field(atom, "is_minor", False))


def is_disordered(atom: Any) -> bool:
    """Whether the atom was recognised as one of competing alternatives."""
    stated = _field(atom, "is_disordered")
    if stated is not None:
        return bool(stated)
    if _has(atom, "_is_minor"):
        return True
    if bool(_field(atom, "is_minor", False)):
        return True
    if isinstance(atom, Mapping):
        return False
    # ``AtomIR`` keeps the lossless source token and the numeric group.
    group = _field(atom, "disorder_group")
    if group is not None and part_number(group) != 0:
        return True
    return str(_field(atom, "disorder", ".")).strip() not in _BLANK


def explicit_opacity(item: Any) -> float | None:
    """An atom-group or bond-group opacity override, if one applies."""
    value = _unit(_field(item, "_render_opacity_scale", 1.0))
    if value < 0.999 or _field(item, "_render_opacity_group_id") is not None:
        return value
    return None


def _fades(policy: Mapping[str, Any]) -> bool:
    return policy.get("disorder", "opacity") == "opacity" or bool(
        policy.get("force_minor_fade", False)
    )


def _policy_opacity(
    disordered: bool, minor: bool, weight: float | None, policy: Mapping[str, Any]
) -> float:
    if disordered and weight is not None and policy.get("disorder", "opacity") != "none":
        return max(0.0, min(1.0, weight))
    if not minor:
        return _unit(policy.get("major_opacity", 1.0))
    # ``minor_opacity`` only reaches a minor record that carries no occupancy.
    if _fades(policy):
        return max(0.05, _unit(policy.get("minor_opacity", 0.35), 0.35))
    return 1.0


def atom_opacity(atom: Any, policy: Mapping[str, Any]) -> float:
    """Occupancy for a disordered atom, opaque for an ordered one."""
    explicit = explicit_opacity(atom)
    if explicit is not None:
        return explicit
    has_weight = (
        _field(atom, "occ") is not None or _field(atom, "occupancy") is not None
    )
    return _policy_opacity(
        is_disordered(atom), is_minor(atom),
        occupancy(atom) if has_weight else None, policy,
    )


def bond_state(
    bond: Any, a: Any = None, b: Any = None
) -> tuple[bool, bool, float]:
    """``(is_minor, is_disordered, weight)`` for a bond.

    The weight is the lower occupancy of the disordered endpoints. A public
    bond record without endpoints supplies its own fields.
    """
    ends = [atom for atom in (a, b) if atom is not None]
    minor = _field(bond, "is_minor", _MISSING)
    minor = any(map(is_minor, ends)) if minor is _MISSING else bool(minor)
    disordered = _field(bond, "is_disordered", None)
    if disordered is None:
        disordered = any(map(is_disordered, ends)) if ends else minor
    weights = [occupancy(atom) for atom in ends if is_disordered(atom)]
    if weights:
        return minor, bool(disordered), min(weights)
    value = _field(bond, "occ", _field(bond, "occupancy"))
    weight = 1.0 if value is None else _unit(value)
    return minor, bool(disordered), weight


def bond_opacity(
    a: Any, b: Any, policy: Mapping[str, Any], *, bond: Any = None
) -> float:
    """Final opacity of the bond between ``a`` and ``b``.

    A bond-group override wins. An atom-group opacity on an endpoint limits the
    bond, so an opaque stick never hides a translucent atom group.
    """
    bond = {} if bond is None else bond
    explicit = explicit_opacity(bond)
    if explicit is not None:
        return explicit
    limit = min(
        [1.0]
        + [
            value
            for value in (explicit_opacity(atom) for atom in (a, b) if atom is not None)
            if value is not None
        ]
    )
    minor, disordered, weight = bond_state(bond, a, b)
    return min(limit, _policy_opacity(disordered, minor, weight, policy))
