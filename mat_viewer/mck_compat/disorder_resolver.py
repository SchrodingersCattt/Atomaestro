"""Process safety and composition verdict of the MolCrysKit disorder resolver.

MolCrysKit 0.11 wraps its resolver in ``warnings.catch_warnings``, which
saves and restores the process-wide filter list. Overlapping calls from
worker threads restore each other's list and leave an ``always`` filter
behind, so every resolver call here holds ``DISORDER_RESOLVER_LOCK``. Delete
the lock when the resolver stops changing process state.
"""

from threading import RLock

# Re-entrant: a caller holding it may reach another guarded entry.
DISORDER_RESOLVER_LOCK = RLock()


def resolver_composition_fault(crystal) -> str | None:
    """First composition fault MolCrysKit blames on its resolver, if any.

    Findings with another ``cause`` describe a CIF that contradicts itself or
    omits atoms. They stay warnings because no replica could satisfy them.
    """
    provenance = getattr(crystal, "disorder_provenance", None)
    for finding in getattr(provenance, "composition_findings", ()):
        if finding.get("cause") == "resolver":
            return ", ".join(f"{key}={value}" for key, value in finding.items() if key != "cause")
    return None


def refuse_incomplete(crystal, error) -> None:
    """Raise ``error`` for a realization the resolver left incomplete."""
    fault = resolver_composition_fault(crystal)
    if fault:
        raise error(f"MolCrysKit reports an incomplete ordered structure: {fault}")


__all__ = ["DISORDER_RESOLVER_LOCK", "refuse_incomplete", "resolver_composition_fault"]
