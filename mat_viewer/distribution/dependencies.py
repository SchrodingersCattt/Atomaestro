"""Tested dependency pins and the combinations this package does not support.

``requirements/ci-constraints.txt`` is the merge-gate lock. CI pull
request 392 (head ``6feb8d8c``) reported that lock as the combination it
exercised, and asked this package to publish the bounds. No wider
NumPy/ASE or Dash/Plotly matrix was delivered.

MolCrysKit stays on ``mck_compat.registry.PIN`` (0.9.0). The science
package had not published a runtime compatibility gate when these pins
were written. A later gate that accepts more than 0.9.0 has to land in
that registry and in ``pyproject.toml`` together.

``networkx`` and ``pymatgen`` are imported by this package
(``structure/ring_geometry.py``, ``mck_compat/isomorphism.py``,
``workbench/forward_crystals.py``). They used to arrive only as
transitive MolCrysKit dependencies. The pins below are the versions the
merge gate resolved next to MolCrysKit 0.9.0.

Plotly.js ``4.1.1`` is the browser private-field gate in
``frontend/assets/mattervis.js``. It is not a Python distribution.
Other published ``Plotly.version`` values skip those fields.
"""

from __future__ import annotations


TESTED_PINS: dict[str, str] = {
    "numpy": "2.2.6",
    "ase": "3.29.0",
    "molcrys-kit": "0.9.0",
    "networkx": "3.4.2",
    "pymatgen": "2025.10.7",
    "dash": "4.5.0",
    "plotly": "7.1.0",
}

# platformdirs 4.12.4 is the lock-file resolution. The range admits that
# release and refuses an untested 5.x API break.
PLATFORMDIRS_SPEC = "platformdirs>=4.2,<5"

PLOTLY_JS_PRIVATE_FIELDS = "4.1.1"

UNSUPPORTED_COMBINATIONS: tuple[str, ...] = (
    "numpy other than 2.2.6, including NumPy 2.5, whose ndarray.shape "
    "deprecation inside ASE fails the warnings-as-errors suite",
    "ase other than 3.29.0",
    "numpy 2.2.6 combined with any ASE other than 3.29.0",
    "molcrys-kit other than 0.9.0; mck_compat.registry.PIN declares 0.9.0 "
    "and no wider science-package runtime gate has landed",
    "dash other than 4.5.0, including the historical floor dash>=2.18.2",
    "plotly other than 7.1.0",
    "dash 4.5.0 combined with any plotly other than 7.1.0",
    "Plotly.js other than 4.1.1 for private gl3d fields; a different "
    "published Plotly.version skips those fields",
    "networkx other than 3.4.2",
    "pymatgen other than 2025.10.7",
)


def requirement(name: str) -> str:
    """Return the exact install requirement for a tested distribution."""

    if name == "molcrys-kit":
        return f"molcrys-kit[desktop]=={TESTED_PINS[name]}"
    version = TESTED_PINS[name]
    return f"{name}=={version}"


__all__ = [
    "PLATFORMDIRS_SPEC",
    "PLOTLY_JS_PRIVATE_FIELDS",
    "TESTED_PINS",
    "UNSUPPORTED_COMBINATIONS",
    "requirement",
]
