"""Small real structures for viewpoint and camera tests."""

from __future__ import annotations

from pathlib import Path

_CIF = """data_{name}
_cell_length_a {a}
_cell_length_b {b}
_cell_length_c {c}
_cell_angle_alpha {alpha}
_cell_angle_beta {beta}
_cell_angle_gamma {gamma}
_space_group_name_H-M_alt 'P 1'
loop_
_space_group_symop_operation_xyz
'x, y, z'
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
_atom_site_occupancy
{rows}"""

DEFAULT_ATOMS = (
    ("C1", "C", (0.20, 0.30, 0.40)),
    ("C2", "C", (0.35, 0.34, 0.45)),
    ("O1", "O", (0.55, 0.42, 0.61)),
)


def write_cif(
    path: Path,
    *,
    abc=(7.0, 8.2, 9.4),
    angles=(90.0, 90.0, 90.0),
    atoms=DEFAULT_ATOMS,
) -> Path:
    rows = "".join(
        f"{label} {element} {x} {y} {z} 1\n" for label, element, (x, y, z) in atoms
    )
    path.write_text(
        _CIF.format(
            name=path.stem,
            a=abc[0],
            b=abc[1],
            c=abc[2],
            alpha=angles[0],
            beta=angles[1],
            gamma=angles[2],
            rows=rows,
        ),
        encoding="utf-8",
    )
    return path


def load(path: Path):
    from mat_viewer.agent import load_structure

    return load_structure(str(path))
