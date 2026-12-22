"""Bond images projected without loader source atoms (slab analyses).

MolCrysKit 0.10 ``BondRecord.right_image_shift`` is relative to the
reference sites ``position - image_shift``. ``project_bond_records`` turns
it into the stored-site frame from ``vector_A`` and the stored positions,
so the periodic identity ``(frac_r + shift - frac_l) @ lattice == vector_A``
holds for every record.
"""

from __future__ import annotations

import warnings
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from mat_viewer.loader.structure_input import load_structure_input
from mat_viewer.render.publication_assets import materialise_asset_scene
from mat_viewer.scene.boundary import resolve_scene_boundary
from mat_viewer.scene.periodic import DisplayBondImageWarning
from mat_viewer.structure import molcrys_bridge
from mat_viewer.structure.connectivity import BondImageError, project_bond_records

ROOT = Path(__file__).resolve().parents[2]
UREA = ROOT / "examples" / "molecule_focus" / "urea_1008775.cif"
MOF = ROOT / "examples" / "periodic_bond_fade" / "mof_pcu_framework.cif"
SLAB = {"miller": (0, 0, 1), "layers": 2, "vacuum": 8.0}

pytestmark = pytest.mark.filterwarnings(
    "ignore:Slab construction omits attached chemistry:UserWarning"
)


def _bundle(path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return load_structure_input(path).frames[0].bundle


def _records(crystal):
    return tuple(crystal.get_site_records()), tuple(crystal.get_bond_records())


def _identity_residuals(crystal, sites, bonds, shifts):
    lattice = np.asarray(crystal.lattice, dtype=float)
    inverse = np.linalg.inv(lattice)
    frac = {int(s.global_index): np.asarray(s.cartesian_position_A) @ inverse for s in sites}
    return [
        float(
            np.linalg.norm(
                (frac[b.right_global_index] + np.asarray(shift) - frac[b.left_global_index])
                @ lattice
                - np.asarray(b.vector_A)
            )
        )
        for b, shift in zip(bonds, shifts)
    ]


@pytest.mark.parametrize("path", [UREA, MOF])
def test_projection_without_source_atoms_satisfies_the_periodic_identity(path):
    crystal = _bundle(path).crystal
    sites, bonds = _records(crystal)
    # These snapshots carry non-zero site images, the case that was wrong.
    assert any(any(site.image_shift) for site in sites)
    projected = project_bond_records(crystal, sites, bonds, None)
    shifts = [record["right_image_shift"] for record in projected]
    assert max(_identity_residuals(crystal, sites, bonds, shifts)) < 1e-6
    # Negative control: the pre-fix projection added the site images to the
    # record shift and breaks the identity for these records.
    images = {int(site.global_index): np.asarray(site.image_shift) for site in sites}
    reversed_sign = [
        np.asarray(b.right_image_shift) + images[b.right_global_index] - images[b.left_global_index]
        for b in bonds
    ]
    assert max(_identity_residuals(crystal, sites, bonds, reversed_sign)) > 0.5


@pytest.mark.parametrize("path", [UREA, MOF])
def test_bulk_loader_shifts_are_unchanged(path):
    bundle = _bundle(path)
    crystal = bundle.crystal
    sites, bonds = _records(crystal)
    without_sources = project_bond_records(crystal, sites, bonds, None)
    loader = bundle.molcrys_analysis.bond_records
    assert [r["right_image_shift"] for r in without_sources] == [
        r["right_image_shift"] for r in loader
    ]


def test_inconsistent_record_is_rejected_without_source_atoms():
    sites = (
        SimpleNamespace(global_index=0, image_shift=(0, 0, 0), cartesian_position_A=(0.0, 0.0, 0.0)),
        SimpleNamespace(global_index=1, image_shift=(1, 0, 0), cartesian_position_A=(10.2, 0.0, 0.0)),
    )
    bond = SimpleNamespace(
        molecule_index=0, left_local_index=0, right_local_index=1,
        left_global_index=0, right_global_index=1, left_asym_index=0,
        right_asym_index=1, right_image_shift=(0, 0, 0), vector_A=(3.7, 0.0, 0.0),
        distance_A=3.7, role="covalent",
    )
    with pytest.raises(BondImageError, match="integer lattice translation"):
        project_bond_records(SimpleNamespace(lattice=np.eye(3) * 10.0), sites, [bond], None)


def _urea_slab():
    with warnings.catch_warnings():
        warnings.simplefilter("error", DisplayBondImageWarning)
        return materialise_asset_scene(UREA, slab=SLAB)


def test_urea_slab_draws_every_bond_of_its_whole_molecules():
    scene = _urea_slab()
    atoms = scene["draw_atoms"]
    # Two layers of the (001) slab: 4 whole urea molecules, 7 bonds each.
    assert len(atoms) == 32
    assert len(scene["_canonical_bond_records"]) == 28
    assert len(scene["bonds"]) == 28
    bonded = {int(b["i"]) for b in scene["bonds"]} | {int(b["j"]) for b in scene["bonds"]}
    assert bonded == set(range(len(atoms)))
    assert scene["_incomplete_finite_bond_count"] == 0
    assert resolve_scene_boundary(scene).diagnostics.clean


def test_corrupted_record_is_reported_by_the_resolver():
    scene = _urea_slab()
    records = [dict(r) for r in scene["_canonical_bond_records"]]
    target = 0
    records[target]["right_image_shift"] = [0, 2, 0]
    scene["_canonical_bond_records"] = records
    missing = resolve_scene_boundary(scene).diagnostics.incomplete_finite_bonds
    sites = {int(records[target]["left"]), int(records[target]["right"])}
    # One wrong record: both of its oriented ends point at undrawn images.
    assert len(missing) == 2
    assert {start[0] for start, _partner in missing} == sites


def test_slab_warns_when_projected_images_disagree(monkeypatch):
    real = molcrys_bridge.project_bond_records

    def corrupt(crystal, site_records, bonds, source_atoms):
        out = real(crystal, site_records, bonds, source_atoms)
        out[0] = {**out[0], "right_image_shift": [0, 2, 0]}
        return out

    monkeypatch.setattr(molcrys_bridge, "project_bond_records", corrupt)
    with pytest.warns(DisplayBondImageWarning, match="finite molecules in the slab"):
        scene = materialise_asset_scene(UREA, slab=SLAB)
    assert scene["_incomplete_finite_bond_count"] == 2
