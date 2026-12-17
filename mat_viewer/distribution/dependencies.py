"""Install ranges and the CI lock of versions this package has exercised.

Ranges with upper bounds live in ``pyproject.toml``. Exact versions live
only in ``requirements/ci-constraints.txt``. That file is the merge-gate
lock. ``TESTED_PINS`` records the same lock. It is not the install
metadata.

MolCrysKit stays ``>=0.9.0,<0.11.0``. The runtime gate accepts that
range, including verified 0.9.0, 0.9.1 and 0.10.0. Do not narrow it to
``==0.9.0``.

``networkx`` and ``pymatgen`` stay transitive through MolCrysKit. They
are exact-pinned only in the CI lock. Plotly is optional.

NumPy 2.5 is inside the NumPy range. ``pytest.ini`` already ignores the
``ndarray.shape`` deprecation that ASE 3.29 and scikit-image raise under
it, so it does not fail the warnings-as-errors suite.

Plotly.js ``4.1.1`` is the browser private-field gate in
``frontend/assets/mattervis.js``. It is not a Python distribution.
Other published ``Plotly.version`` values skip those fields.
"""

from __future__ import annotations


TESTED_PINS: dict[str, str] = {
    "numpy": "2.2.6",
    "ase": "3.29.0",
    "molcrys-kit": "0.10.0",
    "networkx": "3.4.2",
    "pymatgen": "2025.10.7",
    "dash": "4.5.0",
    "plotly": "7.1.0",
}

# platformdirs 4.12.4 is the lock-file resolution. The range admits that
# release and refuses an untested 5.x API break.
PLATFORMDIRS_SPEC = "platformdirs>=4.2,<5"
NUMPY_SPEC = "numpy>=2.2,<2.6"
ASE_SPEC = "ase>=3.29,<3.30"
MOLCRYSKIT_SPEC = "molcrys-kit[desktop]>=0.9.0,<0.11.0"
PLOTLY_SPEC = "plotly>=5,<8"
DASH_SPEC = "dash>=2.18.2,<4.6"

PLOTLY_JS_PRIVATE_FIELDS = "4.1.1"

_INSTALL_SPECS: dict[str, str] = {
    "numpy": NUMPY_SPEC,
    "ase": ASE_SPEC,
    "molcrys-kit": MOLCRYSKIT_SPEC,
    "platformdirs": PLATFORMDIRS_SPEC,
    "plotly": PLOTLY_SPEC,
    "dash": DASH_SPEC,
}

UNSUPPORTED_COMBINATIONS: tuple[str, ...] = (
    (
        "numpy outside >=2.2,<2.6; the tested pin is 2.2.6. NumPy 2.3, 2.4, "
        "and 2.5 stay installable"
    ),
    "ase outside >=3.29,<3.30; the tested pin is 3.29.0",
    (
        "molcrys-kit outside >=0.9.0,<0.11.0. 0.9.0, 0.9.1 and 0.10.0 are verified "
        "and remain installable. The runtime gate accepts that range; do not "
        "narrow the install requirement to ==0.9.0"
    ),
    (
        "dash outside >=2.18.2,<4.6, outside the declared web and all extra "
        "range. The tested pin 4.5.0 is inside that range"
    ),
    (
        "plotly outside >=5,<8, outside the declared extra range. The tested "
        "pin 7.1.0 is inside that range"
    ),
    (
        "Plotly.js other than 4.1.1 for private gl3d fields; a different "
        "published Plotly.version skips those fields"
    ),
)


def requirement(name: str) -> str:
    """Return the declared install range for ``name``.

    This is the ``pyproject.toml`` specifier, not ``name==version`` from
    the CI lock.
    """

    try:
        return _INSTALL_SPECS[name]
    except KeyError as exc:
        raise KeyError(
            f"{name} has no install range; its exact pin lives only in "
            "requirements/ci-constraints.txt"
        ) from exc


__all__ = [
    "ASE_SPEC",
    "DASH_SPEC",
    "MOLCRYSKIT_SPEC",
    "NUMPY_SPEC",
    "PLATFORMDIRS_SPEC",
    "PLOTLY_JS_PRIVATE_FIELDS",
    "PLOTLY_SPEC",
    "TESTED_PINS",
    "UNSUPPORTED_COMBINATIONS",
    "requirement",
]
