import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from mat_viewer.agent import load_structure
from mat_viewer.cli import main
from mat_viewer.effects import EffectSession
from mat_viewer.structure.inspect import file_sha256


@pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")
@pytest.mark.filterwarnings("ignore:Setting the shape on a NumPy array has been deprecated:DeprecationWarning")
def test_cli_selection_replays_the_same_scientific_output(tmp_path, capsys):
    source = Path(__file__).parents[1] / "fixtures" / "synthetic_disordered_cation.cif"
    original = source.read_bytes()
    args = ["operate", "disorder-candidates", str(source), "--method", "enumerate", "--count", "2", "--json"]
    main(args)
    choices = json.loads(capsys.readouterr().out)
    assert len({candidate["realization_id"] for candidate in choices["candidates"]}) == 2
    selected = choices["candidates"][1]["realization_id"]
    destination = tmp_path / "selected.zip"
    main([*args, "--select-realization", selected, "-o", str(destination)])
    committed = json.loads(capsys.readouterr().out)
    assert committed["output"]["revision"] == 2
    with ZipFile(destination) as archive:
        cif = archive.read("structure.cif")
        evidence = json.loads(archive.read("provenance.json"))
    assert hashlib.sha256(cif).hexdigest() == evidence["cif_sha256"]
    assert evidence["source_sha256"] == hashlib.sha256(original).hexdigest()
    session = EffectSession()
    copy = tmp_path / "an-uploaded-file.cif"
    copy.write_bytes(original)
    ref = session.register(load_structure(copy).frames[0].bundle.crystal, structure_id="uploaded",
                           provenance={"source_sha256": file_sha256(copy)})
    candidates = session.preview_disorder_candidates(ref, method="enumerate", count=2)
    same = next(row for row in candidates["candidates"] if row["realization_id"] == selected)
    outcome = session.commit_candidate(same["candidate_id"], expected_revision=ref.revision)
    assert outcome.fingerprint == committed["fingerprint"] == evidence["fingerprint"]
    assert session.export_scientific_revision(outcome.output_ref)["cif"].encode() == cif
    assert source.read_bytes() == original
    with pytest.raises(SystemExit):
        main([*args, "--select-realization", "unrelated", "-o", str(destination)])
    with ZipFile(destination) as archive:
        assert archive.read("structure.cif") == cif


@pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")
def test_cli_returns_the_seed_needed_to_replay_a_random_preview(capsys):
    source = Path(__file__).parents[1] / "fixtures" / "synthetic_disordered_cation.cif"
    args = ["operate", "disorder-candidates", str(source), "--method", "random", "--count", "2", "--coupled",
            "--independent-assemblies", "--json"]
    main(args)
    preview = json.loads(capsys.readouterr().out)
    assert preview["coupled"] and preview["independent_assemblies"]
    chosen = preview["candidates"][0]
    main([*args, "--seed", str(preview["seed"]), "--select-realization", chosen["realization_id"]])
    assert json.loads(capsys.readouterr().out)["fingerprint"] == chosen["fingerprint"]
