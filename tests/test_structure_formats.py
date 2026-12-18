from pathlib import Path

import pytest

from mat_viewer.formats import structure_format, structure_formats


@pytest.mark.parametrize(
    "name,fmt",
    [
        ("a.cif", "cif"),
        ("a.extxyz", "extxyz"),
        ("frame.LAMMPSTRJ", "lammps-dump-text"),
        ("POSCAR", "vasp"),
        ("CONTCAR", "vasp"),
        ("conf.lmp", "lammps-data"),
        ("a.native.json", "native"),
        ("field.cube", "cube"),
        ("unknown.md", None),
    ],
)
def test_structure_filename(name, fmt):
    assert structure_format(name) == fmt
    from mat_viewer.loader.structure_input import _normalise_format

    assert _normalise_format(Path(name), None) == fmt


def test_registry_copy_and_ase():
    formats = structure_formats()
    formats.clear()
    assert structure_formats()[".xyz"] == "xyz"
    assert structure_format("a.pdb", include_ase=True)
    assert structure_format("a.in", "lammps-dump") == "lammps-dump-text"
