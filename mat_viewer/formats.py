"""Shared file-name registry. Resolving a format does not validate a structure."""

from __future__ import annotations

from pathlib import Path

_FORMAT_ALIASES = {
    "ase-traj": "traj",
    "mercury": "mryx",
    "lammps-dump": "lammps-dump-text",
    "lammps-data": "lammps-data",
    "poscar": "vasp",
    "vasp": "vasp",
}

_SUFFIX_FORMATS = {
    ".cif": "cif",
    ".cube": "cube",
    ".cub": "cube",
    ".lmp": "lammps-data",
    ".lammps": "lammps-data",
    ".lammps-data": "lammps-data",
    ".lammps-dump": "lammps-dump-text",
    ".contcar": "vasp",
    ".native.json": "native",
    ".conf": "lammps-data",
    ".data": "lammps-data",
    ".dump": "lammps-dump-text",
    ".extxyz": "extxyz",
    ".mryx": "mryx",
    ".lammpstrj": "lammps-dump-text",
    ".lammpsdump": "lammps-dump-text",
    ".poscar": "vasp",
    ".traj": "traj",
    ".xyz": "xyz",
    ".vasp": "vasp",
}


_BASENAMES = {"POSCAR": "vasp", "CONTCAR": "vasp"}


def structure_formats(*, include_ase: bool = False) -> dict[str, str]:
    """Return a new suffix/basename map, optionally including readable ASE extensions."""
    out = {**_BASENAMES, **_SUFFIX_FORMATS}
    if include_ase:
        from ase.io.formats import extension2format

        for suffix, fmt in extension2format.items():
            if fmt.can_read:
                out.setdefault("." + suffix.lower(), fmt.name)
    return out


def structure_format(
    path: str | Path, input_format: str | None = None, *, include_ase: bool = False
) -> str | None:
    """Return the canonical loader name. File parsing remains the loader's job."""
    p = Path(path)
    if input_format and input_format.strip().lower() not in {"", "auto"}:
        value = input_format.strip().lower()
        return _FORMAT_ALIASES.get(value, value)
    if p.name.upper() in _BASENAMES:
        return _BASENAMES[p.name.upper()]
    if p.name.lower().endswith(".native.json"):
        return "native"
    if p.suffix.lower() in {".lmp", ".lammps"} and p.is_file():
        with p.open("rb") as stream:
            if stream.read(80).lstrip().startswith(b"ITEM: TIMESTEP"):
                return "lammps-dump-text"
    return structure_formats(include_ase=include_ase).get(p.suffix.lower())
