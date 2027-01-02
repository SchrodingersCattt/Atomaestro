"""Scientific truth and portability of chemistry, interactions and periodic networks."""

from pathlib import Path
from types import SimpleNamespace
import json

import numpy as np
import pytest
from ase import Atoms
from ase.build import molecule
from molcrys_kit.analysis import check_cell_integrity, molecular_polyhedron_network
from molcrys_kit.analysis.interactions import interaction_profile
from molcrys_kit.analysis.sanity_check import sanity_check
from molcrys_kit.structures.crystal import MolecularCrystal

from mat_viewer.effects import EffectSession
from mat_viewer.cli import main
from mat_viewer.structure.molcrys_bridge import chemistry_records
from mat_viewer.workbench.analysis import ValidationOptions, validate
from mat_viewer.workbench.artifact_projection import artifact_views
from mat_viewer.workbench.service import ScientificWorkbench, import_file


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def contacts(tmp_path):
    session = EffectSession()
    ref = import_file(session, FIXTURES / "scientific_contacts.cif")
    return ScientificWorkbench(session, tmp_path / "artifacts"), ref


def test_source_chemistry_matches_the_terminal_bridge(contacts):
    board, ref = contacts
    canonical = chemistry_records(board.session.checkout(ref))
    site = board.session.snapshot(ref).sites[0]
    report = board.run("chemistry", ref, {"site_ids": [site.site_id]})["data"]
    atom = next(a for a in canonical.atoms if a.source_index == site.global_index)
    row = report["chemistry"]["atoms"][0]
    assert (row["atom_id"], row["formal_charge"], row["stereo_descriptor"]) == (
        atom.atom_id,
        atom.formal_charge,
        atom.stereo_descriptor,
    )
    assert report["chemistry"]["status"] == canonical.status
    assert report["sites"][0]["site_id"] == site.site_id
    full = board.run("chemistry", ref)["data"]
    assert [e["entity_id"] for e in full["chemistry"]["entities"]] == [
        e.entity_id for e in canonical.entities
    ]
    assert len(full["rings"]) == 2
    assert all(len(r["cycle_site_ids"]) == 6 for r in full["rings"])
    with pytest.raises(ValueError, match="unknown source site"):
        board.run("chemistry", ref, {"site_ids": ["absent"]})
    assert board.session.revisions(ref.id) == [ref]


def test_periodic_hbond_and_pi_contacts_retain_mck_images_and_source_ids(
    contacts, monkeypatch
):
    board, ref = contacts
    direct = interaction_profile(board.session.checkout(ref))
    report = board.run("interactions", ref)
    data = report["data"]
    assert data["source_profile"] == direct.to_dict()
    assert len(data["contacts"]) == len(direct.interactions)
    segments = {s["id"]: s for s in data["segments"]}
    snap = board.session.snapshot(ref)
    for row, interaction in zip(data["contacts"], direct.interactions):
        assert row["image"] == list(interaction.image)
        assert row["metrics"]["distance_A"] == pytest.approx(interaction.distance_A)
        assert row["score"] == pytest.approx(interaction.score)
        assert row["evidence"] == interaction.metadata
        segment = segments[row["id"]]
        assert np.linalg.norm(
            np.subtract(segment["end_A"], segment["start_A"])
        ) == pytest.approx(interaction.distance_A)
        for role, participant in interaction.participants.items():
            ids = row["participants"][role]["site_ids"]
            indices = getattr(participant, "atom_indices", None)
            if indices is None:
                indices = [participant.atom_index]
            local = {
                s.local_index: s.site_id
                for s in snap.sites
                if s.molecule_index == participant.molecule_index
            }
            assert ids == [local[i] for i in indices]
    hb = next(r for r in data["contacts"] if r["kind"] == "hydrogen_bond")
    assert hb["image"] == [1, 0, 0]
    assert hb["metrics"]["distance_A"] == pytest.approx(1.84)
    pi = next(r for r in data["contacts"] if r["kind"] == "pi_stacking")
    assert pi["subtype"] == "face_centered_parallel"
    assert pi["metrics"]["distance_A"] == pytest.approx(3.4)
    selected = hb["participants"]["acceptor"]["site_ids"]
    subset = board.run(
        "interactions", ref, {"molecule_site_ids": selected, "image": [1, 0, 0]}
    )
    assert [r["id"] for r in subset["data"]["contacts"]] == [hb["id"]]
    assert subset["data"]["source_profile"] == data["source_profile"]
    changed = board.run(
        "interactions", ref, {"hydrogen_bond": {"max_h_acceptor_distance_A": 1.0}}
    )
    assert changed["artifact_id"] != report["artifact_id"]
    assert all(r["kind"] != "hydrogen_bond" for r in changed["data"]["contacts"])

    def recomputed(*args, **kwargs):
        pytest.fail("an unchanged scientific query re-ran its detector")

    monkeypatch.setattr(
        "molcrys_kit.analysis.interactions.interaction_profile", recomputed
    )
    assert board.run("interactions", ref) == report


def test_archived_hydrogen_bond_replays_in_an_empty_session(contacts):
    board, ref = contacts
    report = board.run("interactions", ref)
    bond = next(c for c in report["data"]["contacts"] if c["kind"] == "hydrogen_bond")

    def detail(client):
        return artifact_views(
            client, report["artifact_id"], contact_id=bond["id"], cancel=lambda: False
        )

    original = detail(board)
    fresh = ScientificWorkbench(EffectSession(), board.artifacts.directory)
    replay = detail(fresh)
    assert replay["contact"] == original["contact"]
    assert replay["contact"]["input_fingerprint"] == board.session.fingerprint(ref)
    assert replay["contact"]["endpoints"][1]["image"] == [1, 0, 0]
    for field in ("camera", "plan_sha256", "png_sha256"):
        assert replay["panels"][0][field] == original["panels"][0][field]


def test_explicit_validation_profiles_and_reference_checks(contacts):
    board, ref = contacts
    source = board.session.checkout(ref)
    complete = board.run("validate", ref)["data"]
    expected = sanity_check(source)
    assert [(c["name"], c["upstream_status"]) for c in complete["checks"]] == [
        (c.name, c.status) for c in expected.results
    ]
    assert complete["cell_integrity"]["checks"] == check_cell_integrity(source).checks
    fragment = board.run("validate", ref, {"profile": "fragment"})["data"]
    assert any(c["status"] == "skipped" for c in fragment["checks"])
    paired = board.run("validate_against", ref, target_ref=ref)["data"]
    assert paired["checks"][-1]["name"] == "topology_preservation"
    assert paired["checks"][-1]["status"] == "passed"
    assert paired["validated_input"] == "target"
    failing = board.run("validate", ref, {"reference_formula": "NaCl"})["data"]
    assert failing["status"] == "failed"
    assert (
        next(c for c in failing["checks"] if c["name"] == "formula_consistency")[
            "status"
        ]
        == "failed"
    )


def test_a_source_molecule_outside_the_home_cell_is_the_same_crystal():
    atoms = molecule("H2O", cell=[10.0, 10.0, 10.0], pbc=True)
    atoms.positions += (-0.5, 5.0, 5.0) - atoms.positions.mean(axis=0)
    crystal = MolecularCrystal(atoms.cell.array, [atoms], (True, True, True))
    assert not check_cell_integrity(crystal).checks["molecule_centroids_in_cell"]
    inputs = SimpleNamespace(
        crystal=crystal,
        target=None,
        snapshot=SimpleNamespace(
            sites=[SimpleNamespace(global_index=i, site_id=f"s{i}") for i in range(3)]
        ),
    )

    product = validate(inputs, ValidationOptions())

    assert product.data["status"] == "passed", product.data["checks"]
    assert product.warnings
    assert not product.data["cell_integrity"]["checks"]["molecule_centroids_in_cell"]


def test_cli_returns_the_same_contact_geometry(contacts, capsys):
    board, ref = contacts
    expected = board.run("interactions", ref)["data"]
    main(
        ["science", "interactions", str(FIXTURES / "scientific_contacts.cif"), "--json"]
    )
    assert json.loads(capsys.readouterr().out)["data"] == expected


def test_unbounded_periodic_radius_is_refused_without_enumerating_images(contacts):
    board, ref = contacts
    result = board.run(
        "interactions", ref, {"hydrogen_bond": {"max_h_acceptor_distance_A": 1e100}}
    )
    assert result["status"] == "rejected"
    assert "pair-image limit" in result["data"]["reason"]
    assert board.session.revisions(ref.id) == [ref]


def test_t_shaped_pi_and_directional_halogen_use_distinct_participant_roles(tmp_path):
    lattice = np.eye(3) * 30
    face, stem = molecule("C6H6"), molecule("C6H6")
    for ring in (face, stem):
        ring.translate(-ring.get_center_of_mass())
    stem.rotate(90, "x")
    face.translate([10, 10, 10])
    stem.translate([10, 10, 14.2])
    # A separate chloromethane/water pair has a collinear C-Cl...O geometry.
    chloromethane = Atoms(
        "CClHHH",
        positions=[
            [4, 22, 10],
            [5.78, 22, 10],
            [3.38, 22.63, 10.64],
            [3.38, 21.37, 10.64],
            [3.38, 22, 9.08],
        ],
    )
    water = Atoms("OHH", positions=[[8.78, 22, 10], [9.74, 22, 10], [8.54, 22.93, 10]])
    crystal = MolecularCrystal(
        lattice, [face, stem, chloromethane, water], pbc=(True, True, True)
    )
    session = EffectSession()
    ref = session.register(crystal, structure_id="contacts")
    data = ScientificWorkbench(session, tmp_path / "reports").run("interactions", ref)[
        "data"
    ]
    assert data["source_profile"] == interaction_profile(crystal).to_dict()
    pi = next(r for r in data["contacts"] if r["subtype"] == "T_shape")
    halogen = next(r for r in data["contacts"] if r["kind"] == "halogen_bond")
    assert pi["metrics"]["distance_A"] == pytest.approx(4.2)
    assert halogen["metrics"]["distance_A"] == pytest.approx(3)
    assert pi["participants"].keys() == {"ring1", "ring2"}
    assert halogen["participants"].keys() == {"donor", "halogen", "acceptor"}


def _network(cell, centers, ligands):
    return MolecularCrystal(
        cell,
        [
            Atoms(symbol, positions=[p], cell=cell, pbc=True)
            for symbol, points in (("Na", centers), ("Cl", ligands))
            for p in points
        ],
        pbc=(True, True, True),
    )


def _corner_network(rank, skew):
    lattice = np.diag([6.0] * rank + [18.0] * (3 - rank))
    if skew:
        # The 6 Å periodic neighbour is at image (1,1,0), along Cartesian +b.
        lattice = np.array([[12.0, 0, 0], [-12.0, 6.0, 0], [0, 0, 18.0]])
    center = np.array([0.22, 0.22, 0.35]) @ lattice
    sites = set()
    for direction in np.eye(3):
        for sign in (-1, 1):
            fractional = (center + sign * 3 * direction) @ np.linalg.inv(lattice)
            sites.add(tuple(np.round(fractional % 1, 10)))
    return _network(lattice, [center], sorted(sites) @ lattice)


@pytest.mark.parametrize(
    ("rank", "skew"), [(0, False), (1, False), (2, False), (3, False), (1, True)]
)
def test_network_keeps_mck_periodic_contacts_boundary_and_rank(tmp_path, rank, skew):
    crystal = _corner_network(rank, skew)
    session = EffectSession()
    ref = session.register(crystal, structure_id="network")
    board = ScientificWorkbench(session, tmp_path / "reports")
    params = {
        "central": "Na",
        "ligand": "Cl",
        "hard_cutoff": 3.1,
        "include_cycle_translations": True,
    }
    direct = molecular_polyhedron_network(crystal, **params).to_dict()
    data = board.run("polyhedron_network", ref, params)["data"]
    assert data["networks"] == direct["networks"]
    assert {c["rank"] for c in data["networks"][0]["components"]} == {rank}
    assert data["networks"][0]["boundary"] is not None
    assert {s["kind"] for s in data["segments"]} == ({"corner"} if rank else set())
    for segment in data["segments"]:
        assert segment["network_index"] == 0
        assert np.subtract(segment["end_A"], segment["start_A"]) == pytest.approx(
            np.array(segment["image"]) @ crystal.lattice
        )
    if skew:
        assert any(
            abs(s["image"][0]) == abs(s["image"][1]) == 1 for s in data["segments"]
        )


def test_network_centers_use_one_unwrapped_molecule_and_selected_species(tmp_path):
    session = EffectSession()
    ref = import_file(session, FIXTURES / "scientific_construction.cif")
    board = ScientificWorkbench(session, tmp_path / "reports")
    snapshot = session.snapshot(ref)
    sites = {site.label: site for site in snapshot.sites}
    # H11 is across the a face from O1. A site selector must pick their
    # whole water molecule, leaving the other water out of this network.
    center, ligand = sites["H11"], sites["N1"]
    assert center.image_shift == (1, 0, 0)
    crystal = session.checkout(ref)
    water = crystal.molecules[center.molecule_index]
    expected = {
        "centroid": water.positions.mean(axis=0),
        "com": water.get_center_of_mass(),
        "heavy_centroid": sites["O1"].cartesian,
    }
    identities = set()
    for kind, position in expected.items():
        options = {
            "central": "H2O",
            "ligand": "N2",
            "central_species": "H2O_1",
            "ligand_species": "N2_1",
            "center_kind": kind,
            # Include enough nitrogen images to enclose all three centers.
            "hard_cutoff": 21.0,
        }
        result = board.run(
            "polyhedron_network",
            ref,
            {
                **options,
                "central_site_ids": [center.site_id],
                "ligand_site_ids": [ligand.site_id],
            },
        )
        direct = molecular_polyhedron_network(
            crystal,
            **options,
            central_indices=[center.molecule_index],
            ligand_indices=[ligand.molecule_index],
        )
        assert result["data"]["networks"] == direct.to_dict()["networks"]
        (network,) = result["data"]["networks"]
        (shell,) = network["shells"]
        assert shell["rejection_reason"] is None
        assert shell["center_position_A"] == pytest.approx(position)
        assert {v["species_id"] for v in shell["vertices"]} == {"N2_1"}
        identities.add(result["artifact_id"])
    assert len(identities) == len(expected)
    assert session.revisions(ref.id) == [ref]
    assert session.fingerprint(ref) == snapshot.fingerprint


@pytest.mark.parametrize("kind", ["edge", "face"])
def test_network_distinguishes_an_edge_from_a_verified_face(tmp_path, kind):
    lattice = np.eye(3) * 24
    if kind == "edge":
        centers = [[7, 10, 10], [11, 10, 10]]
        ligands = [
            [9, 9, 10],
            [9, 11, 10],
            [6, 10, 9],
            [6, 10, 11],
            [12, 10, 9],
            [12, 10, 11],
        ]
    else:
        centers = [[8, 10, 10], [10, 10, 10]]
        ligands = [
            [9, 11.5, 10],
            [9, 9.25, 11.3],
            [9, 9.25, 8.7],
            [6, 10, 10],
            [12, 10, 10],
        ]
    crystal = _network(lattice, centers, ligands)
    session = EffectSession()
    ref = session.register(crystal, structure_id="network")
    board = ScientificWorkbench(session, tmp_path / "reports")
    options = {"central": "Na", "ligand": "Cl", "hard_cutoff": 2.3}
    data = board.run("polyhedron_network", ref, options)["data"]
    assert (
        data["networks"]
        == molecular_polyhedron_network(crystal, **options).to_dict()["networks"]
    )
    assert [row["kind"] for row in data["contacts"]] == [kind]
    assert data["contacts"][0]["id"] == data["segments"][0]["id"]


@pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")
def test_alternative_networks_and_real_cif_remain_qualified(tmp_path):
    session = EffectSession()
    board = ScientificWorkbench(session, tmp_path / "reports")
    ref = import_file(session, FIXTURES / "synthetic_disordered_cation.cif")
    options = {
        "central": "NC4",
        "ligand": "Cl",
        "cutoff": 5.5,
        "disorder_policy": "exclusive",
    }
    output = board.run("polyhedron_network", ref, options)
    expected = molecular_polyhedron_network(session.checkout(ref), **options).to_dict()
    assert output["data"]["networks"] == expected["networks"]
    assert output["data"]["configuration_status"] == "conditional_local"
    assert len(expected["networks"]) == 2
    assert output["warnings"] == expected["warnings"]
    corner = import_file(session, FIXTURES / "scientific_polyhedron_network.cif")
    net = board.run(
        "polyhedron_network",
        corner,
        {"central": "Na", "ligand": "Cl", "hard_cutoff": 5.1},
    )
    assert {contact["kind"] for contact in net["data"]["contacts"]} == {"corner"}
    assert net["data"]["networks"][0]["components"][0]["rank"] == 3
    cod = import_file(session, FIXTURES / "cod_1000043.cif")
    data = board.run("interactions", cod)["data"]
    assert (
        data["source_profile"] == interaction_profile(session.checkout(cod)).to_dict()
    )
    assert not data["contacts"]
