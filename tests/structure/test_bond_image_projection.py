"""Periodic bond images are integer lattice translations, or they are rejected."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from mat_viewer.structure.connectivity import BondImageError, project_bond_records


def _sites():
    return (
        SimpleNamespace(global_index=0, image_shift=(0, 0, 0)),
        SimpleNamespace(global_index=1, image_shift=(0, 0, 0)),
    )


def _bond(**overrides):
    payload = dict(
        molecule_index=0,
        left_local_index=0,
        right_local_index=1,
        left_global_index=0,
        right_global_index=1,
        left_asym_index=0,
        right_asym_index=1,
        right_image_shift=(0, 0, 0),
        vector_A=(1.0, 0.0, 0.0),
        distance_A=1.0,
        role="covalent",
    )
    payload.update(overrides)
    return SimpleNamespace(**payload)


def test_non_integer_bond_image_residual_is_rejected():
    crystal = SimpleNamespace(lattice=np.eye(3))
    source_atoms = (
        {"frac": np.zeros(3)},
        {"frac": np.zeros(3)},
    )
    bond = _bond(vector_A=(1.4, 0.0, 0.0), distance_A=1.4)
    with pytest.raises(BondImageError, match="integer lattice translation"):
        project_bond_records(crystal, _sites(), [bond], source_atoms)


def test_near_integer_bond_image_is_kept():
    crystal = SimpleNamespace(lattice=np.eye(3))
    source_atoms = (
        {"frac": np.zeros(3)},
        {"frac": np.zeros(3)},
    )
    bond = _bond(vector_A=(1.0 + 1e-10, 0.0, 0.0))
    records = project_bond_records(crystal, _sites(), [bond], source_atoms)
    assert records[0]["right_image_shift"] == [1, 0, 0]


def test_non_integer_site_image_is_rejected_before_rounding():
    sites = (
        SimpleNamespace(global_index=0, image_shift=(0.4, 0, 0)),
        SimpleNamespace(global_index=1, image_shift=(0, 0, 0)),
    )
    with pytest.raises(BondImageError, match="site image shift"):
        project_bond_records(SimpleNamespace(lattice=np.eye(3)), sites, [_bond()], None)
