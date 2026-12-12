"""Third-party deprecation warnings stay ignored, and project warnings stay errors.

The merge gate resolves numpy==2.2.6 and ase==3.29.0 from
``requirements/ci-constraints.txt``. Those versions do not emit NumPy's
2.5 ``ndarray.shape`` deprecation. The pytest filter names the modules
that emit it when NumPy is newer (ASE, scikit-image, VTK). A warning
with the same text from this repository is still an error. Version
bounds belong in the dependency package, not in this file.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import textwrap

ROOT = Path(__file__).resolve().parents[1]
CONSTRAINTS = ROOT / "requirements" / "ci-constraints.txt"
PYTEST_INI = ROOT / "pytest.ini"
WARNING = "Setting the shape on a NumPy array has been deprecated in NumPy 2.5. extra text"


def _pins() -> dict[str, str]:
    pins = {}
    for line in CONSTRAINTS.read_text(encoding="utf-8").splitlines():
        if "==" not in line or line.startswith(" ") or line.startswith("#"):
            continue
        name, version = line.split("==", 1)
        pins[name.strip()] = version.strip()
    return pins


def test_ci_constraints_pin_the_verified_numpy_and_ase_combination():
    pins = _pins()
    assert pins["numpy"] == "2.2.6"
    assert pins["ase"] == "3.29.0"


def test_warning_filter_stays_an_error_and_names_only_third_party_modules():
    lines = PYTEST_INI.read_text(encoding="utf-8").splitlines()
    filters = []
    in_filters = False
    for line in lines:
        if line.startswith("filterwarnings"):
            in_filters = True
            continue
        if in_filters:
            if line.startswith("\t") or line.startswith("    "):
                stripped = line.strip()
                if stripped and not stripped.startswith("#"):
                    filters.append(stripped)
                continue
            if line.strip():
                break
    assert filters[0] == "error"
    shape = next(item for item in filters if "NumPy array has been deprecated" in item)
    assert shape.startswith("ignore:")
    assert "DeprecationWarning" in shape
    assert "ase\\.(atoms|io\\.ulm)" in shape
    assert "skimage\\.measure\\._marching_cubes_lewiner" in shape
    assert "vtkmodules\\.util\\.numpy_support" in shape
    assert "mat_viewer" not in shape


def _run(tmp_path: Path, module_path: Path, import_name: str, body: str) -> subprocess.CompletedProcess[str]:
    module_path.parent.mkdir(parents=True, exist_ok=True)
    module_path.write_text(textwrap.dedent(body), encoding="utf-8")
    if module_path.name != "__init__.py":
        (module_path.parent / "__init__.py").write_text("", encoding="utf-8")
    test_file = tmp_path / "test_warning_sample.py"
    test_file.write_text(
        f"def test_imports_the_sample():\n    import {import_name}\n",
        encoding="utf-8",
    )
    env = dict(**{key: value for key, value in __import__("os").environ.items()})
    env["PYTHONPATH"] = str(tmp_path) + __import__("os").pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-c", str(PYTEST_INI), "-p", "no:cacheprovider", "--noconftest", "-q", str(test_file)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_ase_shape_warning_is_ignored_and_a_project_warning_is_not(tmp_path: Path):
    body = f'''
        import warnings

        def emit():
            warnings.warn("{WARNING}", DeprecationWarning, stacklevel=1)
        emit()
        '''
    completed = _run(tmp_path, tmp_path / "ase" / "atoms.py", "ase.atoms", body)
    assert completed.returncode == 0, completed.stdout + completed.stderr

    rejected = tmp_path / "rejected"
    completed = _run(rejected, rejected / "mat_viewer_local.py", "mat_viewer_local", body)
    report = completed.stdout + completed.stderr
    assert completed.returncode != 0, report
    assert "DeprecationWarning" in report
