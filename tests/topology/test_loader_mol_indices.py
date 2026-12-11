"""Regression tests for the ``feat/loader-mol-indices`` refactor.

The fragment-table builder now consumes :attr:`molcrys_bridge.\
CrystalAnalysis.mol_indices` directly instead of re-deriving bonds via
the legacy ``ops.find_bonds`` path. These tests pin down the
behaviour change for the two structures the refactor was driven by:

* DAP-4 (8 NH4+ + 8 DABCO + 24 ClO4 in the unit cell). The legacy path
  produced 8 NH4 fragments with **inconsistent** ``cluster_size``
  values (2 / 3 / 5) and 18 orphan-H ``"?"`` fragments. After the fix
  every NH4 has ``cluster_size == 5`` and there are zero orphans.
* ``tests/fixtures/structures/synthetic_explicit_disorder.cif`` (public
  explicit assembly+group disorder). Overlapping exclusive groups stay
  separate, ordered hubs keep their bonds, and minor atoms stay faded.

Plus unit tests for the pieces:

* ``CrystalAnalysis.bond_pairs`` is the flattened molecule-graph edge
  list with sorted ``(i, j)`` ordering.
* ``is_minor`` only trusts explicit disorder provenance or PART markers;
  blank partial occupancy alone may be an ordered special-position site.
* ``_has_shelx_occupancy_disorder`` distinguishes the SHELX-occupancy
  pattern from PART-style or fully-resolved CIFs.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from mat_viewer.loader import (
    _has_shelx_occupancy_disorder,
    build_loaded_crystal,
)
from mat_viewer.loader.core import (
    _explicit_group_disorder_indices,
    _fragment_table_from_atoms,
    _mixed_occupancy_site_indices,
    _tag_unresolved_partial_disorder,
)
from mat_viewer.loader.periodic_unwrap import unwrap_from_bond_records
from mat_viewer.structure.bonds import bonds_conflict
from mat_viewer.style.disorder import is_minor

DISORDER_CIF = Path("tests/fixtures/structures/synthetic_explicit_disorder.cif")
# MolCrysKit warns when a CIF keeps every partial-occupancy site.
# The warning is upstream. The mark stays on the tests that load it.
_DISORDER_WARNING = pytest.mark.filterwarnings(
    "ignore:Structure contains disorder:UserWarning:molcrys_kit.io.cif"
)


def test_unwrap_uses_signed_bond_records_not_traversal_images():
    matrix = np.eye(3) * 10.0
    atoms = [
        {"label": "C1", "elem": "C", "frac": np.array([0.98, 0.5, 0.5])},
        {"label": "C2", "elem": "C", "frac": np.array([0.02, 0.5, 0.5])},
    ]
    analysis = SimpleNamespace(
        mol_indices=[[0, 1]],
        mol_cart_positions=[np.array([[9.8, 5.0, 5.0], [-9.8, 5.0, 5.0]])],
        bond_records=[
            {"left": 0, "right": 1, "right_image_shift": [1, 0, 0]}
        ],
    )

    unwrapped = unwrap_from_bond_records(atoms, matrix, analysis)

    assert np.allclose(unwrapped[0]["frac"], [0.98, 0.5, 0.5])
    assert np.allclose(unwrapped[1]["frac"], [1.02, 0.5, 0.5])
    assert np.linalg.norm(unwrapped[1]["cart"] - unwrapped[0]["cart"]) == pytest.approx(0.4)


# --------------------------------------------------------------------- #
# 1) CrystalAnalysis.bond_pairs                                         #
# --------------------------------------------------------------------- #
def test_crystal_analysis_exposes_bond_pairs_in_raw_indices():
    bundle = build_loaded_crystal(
        name="DAP-4", cif_path="scripts/data/DAP-4.cif", title="DAP-4"
    )
    analysis = bundle.molcrys_analysis
    pairs = analysis.bond_pairs

    assert pairs, "DAP-4 has 336 atoms in 40 molecules; bond_pairs must be non-empty"
    # Sorted, unique, raw-index ordered (i < j)
    for i, j in pairs:
        assert isinstance(i, int) and isinstance(j, int)
        assert 0 <= i < j < len(bundle.raw_atoms)
    assert pairs == sorted(set(pairs))


# --------------------------------------------------------------------- #
# 2) DAP-4 fragment table is clean                                      #
# --------------------------------------------------------------------- #
def test_dap4_topology_fragment_table_is_clean():
    bundle = build_loaded_crystal(
        name="DAP-4", cif_path="scripts/data/DAP-4.cif", title="DAP-4"
    )
    table = bundle.topology_fragment_table

    formulas = Counter(f["formula"] for f in table)
    types = Counter(f["type"] for f in table)
    cluster_sizes = Counter(
        (f["formula"], f["cluster_size"]) for f in table
    )

    assert formulas == Counter({"ClO4": 24, "N": 8, "C6N2": 8})
    assert types == Counter({"X": 24, "B": 8, "A": 8})
    # Bug 2 regression: all 8 NH4+ used to split into cluster_size = 2/3/5.
    assert cluster_sizes[("N", 5)] == 8
    # Bug 3 regression: 18 orphan-H "?" fragments are gone.
    assert all(f["formula"] != "?" for f in table)


def test_dap4_formula_unit_table_matches_per_fu_stoichiometry():
    bundle = build_loaded_crystal(
        name="DAP-4", cif_path="scripts/data/DAP-4.cif", title="DAP-4"
    )

    # MolCrysKit's per-FU is C6H14N2 + (NH4) + 3 ClO4. fragment_table
    # therefore has 5 rows: 1 A, 1 B, 3 X.
    types = Counter(f["type"] for f in bundle.fragment_table)
    assert types == Counter({"A": 1, "B": 1, "X": 3})


# --------------------------------------------------------------------- #
# 3) public disorder fixture has no unknown or orphan-H fragments       #
# --------------------------------------------------------------------- #
@_DISORDER_WARNING
def test_public_disorder_fixture_has_no_unknown_formula():
    bundle = build_loaded_crystal(
        name="disorder", cif_path=str(DISORDER_CIF), title="disorder"
    )
    formulas = Counter(f["formula"] for f in bundle.topology_fragment_table)
    assert "?" not in formulas
    assert "H1" not in formulas


# --------------------------------------------------------------------- #
# 4) loader-authored minor disorder flag                                #
# --------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "atom, expected",
    [
        # Fully-occupied, no disorder tags -> major.
        ({"label": "C1", "elem": "C", "occ": 1.0, "dg": ".", "da": "."}, False),
        # Raw PART strings alone are not render-fade provenance.
        ({"label": "C1A", "elem": "C", "occ": 0.6, "dg": "1", "da": "A"}, False),
        ({"label": "C1B", "elem": "C", "occ": 0.4, "dg": "2", "da": "A"}, False),
        ({"label": "C1B", "elem": "C", "occ": 0.4, "dg": "-1", "da": "."}, False),
        # Loader-resolved disorder is mirrored onto _is_minor.
        ({"label": "C1B", "elem": "C", "occ": 0.4, "dg": "2", "da": "A", "_is_minor": True}, True),
        ({"label": "C1B", "elem": "C", "occ": 0.4, "dg": "-1", "da": ".", "_is_minor": True}, True),
        # Partial occupancy alone can be an ordered special-position atom.
        # The loader must tag occupancy-only disorder explicitly via
        # _is_minor before it is rendered or analysed as minor.
        ({"label": "H3X", "elem": "H", "occ": 0.3, "dg": ".", "da": "."}, False),
        ({"label": "H3X", "elem": "H", "occ": 0.3, "dg": ".", "da": ".", "_is_minor": True}, True),
        # Edge case: occ exactly 0.5 with dg='.' -> ambiguous, currently
        # treated as major (one of a 0.5/0.5 pair). The auto-disorder
        # resolver in ``build_loaded_crystal`` is what tags one of the
        # pair via _is_minor=True for those CIFs.
        ({"label": "H3A", "elem": "H", "occ": 0.5, "dg": ".", "da": "."}, False),
    ],
)
def test_is_minor_reads_loader_flag_only(atom, expected):
    assert is_minor(atom) is expected


def test_recognised_partial_sites_are_tagged_as_unresolved_disorder():
    atoms = [
        {"label": "O2W", "elem": "O", "occ": 0.06},
        {"label": "H2WA", "elem": "H", "occ": 0.06},
        {"label": "H3A", "elem": "H", "occ": 0.5, "dg": "0", "da": "."},
        {"label": "H3B", "elem": "H", "occ": 0.5, "dg": "0", "da": "."},
        {"label": "C1", "elem": "C", "occ": 0.5, "dg": "0", "da": "."},
    ]

    tagged = _tag_unresolved_partial_disorder(atoms)

    assert tagged[0]["is_disordered"] is True
    assert tagged[1]["is_disordered"] is True
    assert tagged[2]["is_disordered"] is True
    assert tagged[3]["is_disordered"] is True
    assert all(atom["disorder_resolved"] is False for atom in tagged[:4])
    assert "is_disordered" not in tagged[4]


def test_group_only_partial_sites_are_detected_without_assembly_tag():
    atoms = [
        {"label": "C1A", "_asym_label": "C1A", "occ": 0.65, "dg": "1", "da": "."},
        {"label": "C1B", "_asym_label": "C1B", "occ": 0.35, "dg": "2", "da": "."},
        # A blank-tag partial special-position site remains ambiguous.
        {"label": "O1", "_asym_label": "O1", "occ": 0.5, "dg": "0", "da": "."},
    ]

    assert _explicit_group_disorder_indices(atoms) == {0, 1}
    tagged = _tag_unresolved_partial_disorder(atoms)
    assert all(tagged[index]["is_disordered"] for index in (0, 1))
    assert tagged[2].get("is_disordered") is not True

    # A partner may be represented by symmetry rather than repeated in the
    # CIF loop; the explicit group token still carries disorder provenance.
    lone_group = [{"occ": 0.5, "dg": "1", "da": "."}]
    assert _explicit_group_disorder_indices(lone_group) == {0}


def test_unresolved_partial_solvent_h_is_not_a_topology_species():
    atom = {
        "label": "H3WA",
        "elem": "H",
        "occ": 0.04,
        "frac": np.array([0.1, 0.2, 0.3]),
        "cart": np.array([1.0, 2.0, 3.0]),
        "dg": ".",
        "da": ".",
        "is_disordered": True,
        "disorder_resolved": False,
    }
    analysis = SimpleNamespace(mol_indices=[[0]])

    table, labels = _fragment_table_from_atoms(
        "water",
        [atom],
        None,
        np.eye(3),
        molcrys_analysis=analysis,
    )

    assert table == []
    assert labels == ["?"]


def test_is_minor_explicit_flag_is_the_single_source_of_truth():
    minor = {"label": "X", "elem": "C", "occ": 1.0, "_is_minor": True}
    major = {"label": "X", "elem": "C", "occ": 0.2, "dg": "2", "da": "A", "_is_minor": False}
    assert is_minor(minor) is True
    assert is_minor(major) is False


# --------------------------------------------------------------------- #
# 5) _has_shelx_occupancy_disorder detection                            #
# --------------------------------------------------------------------- #
def test_has_shelx_occupancy_disorder_distinguishes_patterns():
    # SHELX occupancy-only pattern: sibling labels, occ<1, blank disorder tags.
    shelx = [
        {"label": "H3A", "elem": "H", "occ": 0.5, "dg": ".", "da": "."},
        {"label": "H3B", "elem": "H", "occ": 0.5, "dg": ".", "da": "."},
    ]
    # Some parsers represent the same omitted group as string zero.
    shelx_zero = [
        {"label": "H3A", "elem": "H", "occ": 0.5, "dg": "0", "da": "."},
        {"label": "H3B", "elem": "H", "occ": 0.5, "dg": "0", "da": "."},
    ]
    # Ordered special-position pattern: one partial site, blank disorder tags.
    ordered_special_position = [
        {"label": "Cu1", "elem": "Cu", "occ": 0.25, "dg": ".", "da": "."},
        {"label": "N1", "elem": "N", "occ": 1.0, "dg": ".", "da": "."},
    ]
    # Olex2 / SHELX explicit assembly+group disorder (HPEP shape):
    # occ<1 with non-blank ``_atom_site_disorder_assembly`` AND
    # ``_atom_site_disorder_group``, where the same assembly carries
    # multiple competing groups. Earlier the detector ignored this
    # shape, so HPEP-style CIFs rendered every disorder twin at full
    # opacity ("无序的透明度没了" bug).
    explicit_assembly = [
        {"elem": "C", "occ": 0.6, "dg": "1", "da": "A"},
        {"elem": "C", "occ": 0.4, "dg": "2", "da": "A"},
    ]
    # A single half-occupied site sitting alone inside an assembly is
    # ambiguous: it might be an ordered special-position atom, not a
    # vanished partner. Don't flag those.
    single_assembly_partner = [
        {"elem": "C", "occ": 0.5, "dg": "1", "da": "A"},
        {"elem": "N", "occ": 1.0, "dg": ".", "da": "."},
    ]
    # SHELX -PART convention (negative dg).
    part_negative = [
        {"elem": "C", "occ": 0.6, "dg": "-1", "da": "."},
    ]
    # Fully ordered.
    ordered = [
        {"elem": "C", "occ": 1.0, "dg": ".", "da": "."},
        {"elem": "N", "occ": 1.0, "dg": ".", "da": "."},
    ]

    assert _has_shelx_occupancy_disorder(shelx) is True
    assert _has_shelx_occupancy_disorder(shelx_zero) is True
    assert _has_shelx_occupancy_disorder(ordered_special_position) is False
    assert _has_shelx_occupancy_disorder(explicit_assembly) is True
    assert _has_shelx_occupancy_disorder(single_assembly_partner) is False
    assert _has_shelx_occupancy_disorder(part_negative) is True
    assert _has_shelx_occupancy_disorder(ordered) is False


def test_mixed_element_occupancy_at_one_site_is_disorder():
    """Spinel-style Mg/Fe split sites carry no SHELX group labels."""
    mixed = [
        {
            "label": "A1",
            "elem": "Mg",
            "frac": np.array([0.125, 0.125, 0.125]),
            "occ": 0.5,
            "dg": ".",
            "da": ".",
            "_asym_index": 3,
        },
        {
            "label": "A2",
            "elem": "Fe",
            "frac": np.array([0.125, 0.125, 0.125]),
            "occ": 0.5,
            "dg": ".",
            "da": ".",
            "_asym_index": 3,
        },
    ]
    assert _mixed_occupancy_site_indices(mixed) == {0, 1}
    assert _has_shelx_occupancy_disorder(mixed) is True
    tagged = _tag_unresolved_partial_disorder(mixed)
    assert all(atom["is_disordered"] for atom in tagged)


# --------------------------------------------------------------------- #
# 6) bridge analysis matches the bond-pair list                         #
# --------------------------------------------------------------------- #
def test_analysis_bond_pairs_match_mol_indices_membership():
    """Every edge in ``bond_pairs`` must connect two atoms inside the
    same ``mol_indices`` group; we never want a bond crossing molecule
    boundaries (that's the whole point of using MolCrysKit's
    connected-component split)."""
    bundle = build_loaded_crystal(
        name="DAP-4", cif_path="scripts/data/DAP-4.cif", title="DAP-4"
    )
    analysis = bundle.molcrys_analysis
    membership = {}
    for k, indices in enumerate(analysis.mol_indices):
        for raw in indices:
            membership[int(raw)] = k

    cross = [
        (i, j) for i, j in analysis.bond_pairs
        if membership.get(i) != membership.get(j)
    ]
    assert cross == [], f"bond_pairs crossed molecule boundaries: {cross[:5]}"


# --------------------------------------------------------------------- #
# 7) overlapping exclusive groups stay separate molecules               #
# --------------------------------------------------------------------- #
def _disorder_bundle():
    return build_loaded_crystal(
        name="disorder", cif_path=str(DISORDER_CIF), title="disorder"
    )


def _groups_by_label(bundle):
    raw = bundle.raw_atoms
    groups = []
    for indices in bundle.molcrys_analysis.mol_indices:
        groups.append(frozenset(raw[int(index)].get("label") for index in indices))
    return groups


@_DISORDER_WARNING
def test_overlapping_exclusive_groups_are_not_fused():
    """Two orientations that occupy the same site must not become one molecule.

    C2/O2 (assembly B, group 1) and C3/O3 (assembly B, group 2) sit on
    top of each other. Bonding across that pair would fuse them.
    """
    groups = _groups_by_label(_disorder_bundle())
    assert frozenset({"C2", "O2"}) in groups
    assert frozenset({"C3", "O3"}) in groups
    assert not any({"C2", "C3"} <= group or {"O2", "O3"} <= group for group in groups)


@_DISORDER_WARNING
def test_minor_orientation_stays_one_fragment():
    """Minor atoms of one orientation share a molecule instead of being orphaned."""
    bundle = _disorder_bundle()
    raw_to_mol: dict[int, int] = {}
    for mol_idx, raw_indices in enumerate(bundle.molcrys_analysis.mol_indices):
        for raw_idx in raw_indices:
            raw_to_mol[int(raw_idx)] = int(mol_idx)

    minor_indices = [
        idx for idx, atom in enumerate(bundle.raw_atoms)
        if atom.get("_is_minor")
    ]
    assert {bundle.raw_atoms[idx]["label"] for idx in minor_indices} == {"O1B", "C3", "O3"}
    assert all(idx in raw_to_mol for idx in minor_indices)
    minor_groups = {
        frozenset(
            bundle.raw_atoms[int(raw)].get("label")
            for raw in bundle.molcrys_analysis.mol_indices[raw_to_mol[idx]]
        )
        for idx in minor_indices
        if bundle.raw_atoms[idx]["label"] in {"C3", "O3"}
    }
    assert minor_groups == {frozenset({"C3", "O3"})}


# --------------------------------------------------------------------- #
# 8) DAP-4 NH4+ rotamer paired-group fix                                #
# --------------------------------------------------------------------- #
def test_dap4_nh4_count_correct():
    """Regression for the H3A/H3B paired-alternative bug. Even with no
    ``_atom_site_disorder_group`` tags (Pa-3 CIF where SHELX writes
    NH4+ rotamers as occ=0.5 + disorder_group='.') the loader must
    recover one major NH4 per crystallographic site, not split the
    8 sym-images into 8 independent occ=0.5 alternatives.
    """
    bundle = build_loaded_crystal(
        name="DAP-4", cif_path="scripts/data/DAP-4.cif", title="DAP-4"
    )
    table = bundle.topology_fragment_table
    formulas = Counter(f["formula"] for f in table)
    # Unit-cell counts: 8 NH4+ + 8 DABCO + 24 ClO4. Per-FU
    # stoichiometry would be 1 NH4 + 1 DABCO + 3 ClO4.
    assert formulas.get("ClO4") == 24
    assert formulas.get("N") == 8, (
        f"expected 8 NH4+ cations (formula 'N' since heavy-atom), got {formulas}"
    )
    assert formulas.get("C6N2") == 8, (
        f"expected 8 DABCO cations, got {formulas}"
    )


# --------------------------------------------------------------------- #
# 9) "Black cage" -- cross-orientation ghost bonds are filtered          #
# --------------------------------------------------------------------- #
@_DISORDER_WARNING
def test_no_cross_orientation_ghost_bonds_in_unit_cell_scene():
    """Bonds stay inside one disorder group, including a major/minor hub bond.

    ``find_bonds`` does not know ``_is_minor`` and would connect O1A to
    O1B, or C2 to C3, across the exclusive orientations. The scene
    builder drops those pairs and keeps Cl1 bonded to both oxygens.
    """
    from mat_viewer.loader import build_bundle_scene

    bundle = _disorder_bundle()
    scene = build_bundle_scene(bundle, display_mode="unit_cell", show_hydrogen=True)
    bonds = scene.get("bonds") or []
    draw_atoms = scene.get("draw_atoms") or []
    pairs = set()
    for bond in bonds:
        left = draw_atoms[bond["i"]]
        right = draw_atoms[bond["j"]]
        assert not bonds_conflict(left, right), (
            f"cross-orientation bond between {left.get('label')} and {right.get('label')}"
        )
        pairs.add(frozenset((left.get("label"), right.get("label"))))
    assert frozenset(("Cl1", "O1A")) in pairs
    assert frozenset(("Cl1", "O1B")) in pairs
    assert frozenset(("O1A", "O1B")) not in pairs
    assert frozenset(("C2", "C3")) not in pairs


@_DISORDER_WARNING
def test_explicit_assembly_disorder_atoms_get_minor_flag():
    """The lower-occupancy orientation of each assembly is the minor one.

    Occupancy is the scene alpha for a loader-confirmed disordered atom.
    A fully occupied ordered hub stays at 1.
    """
    bundle = _disorder_bundle()
    raw_minor = {atom.get("label") for atom in bundle.raw_atoms if atom.get("_is_minor")}
    assert raw_minor == {"O1B", "C3", "O3"}

    scene = bundle.scene
    draw = scene.get("draw_atoms") or []
    assert scene.get("has_minor") is True
    minor_alpha = {
        atom.get("label"): round(float(atom.get("disorder_alpha", 1.0)), 3)
        for atom in draw
        if atom.get("is_minor")
    }
    assert minor_alpha == {"O1B": 0.35, "C3": 0.4, "O3": 0.4}
    ordered = next(atom for atom in draw if atom.get("label") == "Cl1")
    assert ordered.get("is_minor") is False
    assert float(ordered.get("disorder_alpha", 0.0)) == 1.0


@_DISORDER_WARNING
def test_minor_atoms_use_occupancy_weight_and_stay_out_of_the_opaque_bucket():
    """Disordered atoms render at their occupancy, and minors are not opaque.

    The occupancy weight is the render contract for loader-confirmed
    disorder. Routing a minor atom into the opaque major bucket would
    put 1.0 in the minor opacity set.
    """
    from mat_viewer.render.style import style_from_controls
    from mat_viewer.renderer import build_figure

    bundle = _disorder_bundle()
    style = style_from_controls(
        atom_scale=1.0,
        bond_radius=0.2,
        minor_opacity=0.35,
        axis_scale=0.15,
        options=["unit_cell_box"],
        material="mesh",
        render_style="ball_stick",
        disorder="opacity",
    )
    fig = build_figure(bundle.scene, style)
    minor_opacities: set[float] = set()
    major_opacities: set[float] = set()
    for trace in fig.data:
        meta = getattr(trace, "meta", None) or {}
        if meta.get("mv_role") != "atom":
            continue
        opacity = float(getattr(trace, "opacity", 1.0))
        if bool(meta.get("mv_minor", False)):
            minor_opacities.add(opacity)
        else:
            major_opacities.add(opacity)

    assert minor_opacities == {0.35, 0.4}
    assert 1.0 in major_opacities
    assert 1.0 not in minor_opacities
