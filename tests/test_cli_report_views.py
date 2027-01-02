"""Bounded reports, readable refusals and skill installation for agents."""

import json
from pathlib import Path
import subprocess
import sys

import pytest

from mat_viewer.cli import main
from mat_viewer.skill_viewer import list_skills
from mat_viewer.workbench.cli_view import BRIEF_CHARACTERS, brief, select
from mat_viewer.workbench.registry import capabilities

CONTACTS = str(Path(__file__).parent / "fixtures" / "scientific_contacts.cif")
ROOT = Path(__file__).resolve().parents[1]


def _run(capsys, *argv):
    main(list(argv))
    return capsys.readouterr().out


def _fail(capsys, *argv):
    with pytest.raises(SystemExit) as stopped:
        main(list(argv))
    assert stopped.value.code == 2
    return capsys.readouterr().err


def _pointers(view):
    if isinstance(view, dict):
        if "select" in view and ("count" in view or "omitted" in view):
            yield view
        for item in view.values():
            yield from _pointers(item)
    elif isinstance(view, list):
        for item in view:
            yield from _pointers(item)


@pytest.mark.parametrize("capability", ["chemistry", "interactions", "validate"])
def test_brief_is_bounded_and_every_omission_can_be_selected(capsys, capability):
    full = json.loads(_run(capsys, "science", capability, CONTACTS, "--json"))
    view = json.loads(_run(capsys, "science", capability, CONTACTS, "--brief"))

    assert view["status"] == full["status"]
    assert len(json.dumps(view["data"])) <= BRIEF_CHARACTERS
    for pointer in _pointers(view["data"]):
        part = select(full, pointer["select"])
        if "count" in pointer:
            assert len(part) == pointer["count"]


def test_brief_stays_bounded_for_a_large_report():
    record = {
        "status": "reported",
        "warnings": [f"molecule {index} has no assignment" for index in range(500)],
        "data": {
            "rank": 3,
            "table": {str(index): {"sites": list(range(50))} for index in range(500)},
            "sites": [{"id": index, "position": [0.1, 0.2, 0.3]} for index in range(5000)],
            "text": "x" * 20000,
        },
    }
    view = brief(record)
    assert len(json.dumps(view)) < 2 * BRIEF_CHARACTERS
    assert view["data"]["rank"] == 3
    assert view["data"]["sites"]["count"] == 5000
    assert view["data"]["sites"]["first"] == {"id": 0, "position": [0.1, 0.2, 0.3]}
    assert view["warnings"]["count"] == 500


def test_select_reads_one_part_and_maps_over_lists(capsys):
    kinds = json.loads(
        _run(capsys, "science", "interactions", CONTACTS, "--select", "data.contacts.*.kind")
    )
    assert "hydrogen_bond" in kinds
    record = {"data": {"rows": [{"id": "a"}, {"id": "b"}]}}
    assert select(record, "data.rows.1.id") == "b"
    with pytest.raises(ValueError, match="data has no 'row'; it has rows"):
        select(record, "data.row")
    with pytest.raises(ValueError, match="list of 2; use 0 to 1"):
        select(record, "data.rows.2")


def test_report_file_keeps_the_complete_record(capsys, tmp_path):
    path = tmp_path / "report.json"
    view = json.loads(
        _run(capsys, "science", "composition", CONTACTS, "--report", str(path), "--brief")
    )
    report = json.loads(path.read_text(encoding="utf-8"))
    assert report["inputs"][0]["source_sha256"] == view["source_sha256"][0]
    assert report["data"]["n_sites"] == view["data"]["n_sites"]


def test_list_is_one_line_each_and_describe_returns_one_schema(capsys):
    lines = _run(capsys, "science", "list").splitlines()
    assert [line.split(":")[0] for line in lines] == list(capabilities())
    assert any(
        line.startswith("polyhedron_network:") and "needs central, ligand" in line for line in lines
    )
    described = json.loads(_run(capsys, "science", "describe", "polyhedron-network"))
    assert described["name"] == "polyhedron_network"
    assert {"central", "ligand"} <= set(described["parameters"]["properties"])


def test_wrong_requests_name_the_correction(capsys):
    error = _fail(capsys, "science", "validat", CONTACTS)
    assert "did you mean validate" in error
    error = _fail(
        capsys, "science", "polyhedron_network", CONTACTS, "--params-json", '{"centre":"N"}'
    )
    assert "central is required" in error
    assert "centre is not a parameter" in error
    assert "errors.pydantic.dev" not in error
    error = _fail(capsys, "operate", "rotate-molecul", CONTACTS)
    assert "Did you mean rotate-molecule" in error


def test_operate_report_can_be_shortened(capsys):
    supercell = ("operate", "build-supercell", CONTACTS, "--a", "2", "--b", "1", "--c", "1")
    view = json.loads(_run(capsys, *supercell, "--brief"))
    assert view["status"] == "committed"
    assert view["mappings"]["count"] == view["n_sites"] == 2 * view["source_n_sites"]
    assert json.loads(_run(capsys, *supercell, "--select", "n_sites")) == view["n_sites"]


def test_a_closed_pipe_is_not_an_error():
    command = [sys.executable, "-m", "mat_viewer.cli", "science", "chemistry", CONTACTS, "--json"]
    process = subprocess.Popen(
        command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    process.stdout.readline()
    process.stdout.close()
    error = process.stderr.read()
    process.stderr.close()
    assert process.wait() == 0, error
    assert "Traceback" not in error


def test_skills_install_copies_every_skill_and_keeps_existing_files(capsys, tmp_path):
    target = tmp_path / "skills"
    _run(capsys, "skills", "install", str(target))
    for skill in list_skills():
        source = ROOT / "skills" / skill.name
        names = {p.relative_to(source) for p in source.rglob("*") if p.is_file()}
        names = {name for name in names if "__pycache__" not in name.parts}
        copied = target / skill.name
        assert {p.relative_to(copied) for p in copied.rglob("*") if p.is_file()} == names
        for name in names:
            assert (copied / name).read_bytes() == (source / name).read_bytes()

    edited = target / "analyze-structure" / "SKILL.md"
    edited.write_text("mine", encoding="utf-8")
    assert "already has analyze-structure" in _fail(capsys, "skills", "install", str(target))
    assert edited.read_text(encoding="utf-8") == "mine"
    _run(capsys, "skills", "install", str(target), "--force")
    assert edited.read_text(encoding="utf-8") != "mine"
