"""Tight contracts for bundled skills, published-install wording, and CLI coverage."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from mat_viewer.capabilities import ATOMAESTRO_PUBLISHED_MINIMUM, DIST_NAME
from mat_viewer.cli import _parser_builders
from mat_viewer.effects.operations import IMPLEMENTED_COMMANDS
from mat_viewer.skill_viewer import (
    _BUNDLED_SKILL_NAMES,
    get_skill,
    list_skills,
    tree,
)
from mat_viewer.structure.inspect import inspect_payload, inspect_properties_payload

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"

EXPECTED_SKILLS = (
    "compose-scientific-figures",
    "inspect-structure",
    "inspect-structure-tui",
    "operate-structure",
    "serve-viewer",
    "visualize-materials",
)

CURRENT_INSTALL_DOCS = (
    ROOT / "README.md",
    ROOT / "docs/cli.md",
    ROOT / "docs/architecture.md",
    ROOT / "docs/agents/README.md",
    ROOT / "docs/agents/gpu_backend.md",
    ROOT / "docs/agents/cube_api.md",
)

STALE_FUTURE_PYPI = (
    "only after atomaestro is on PyPI",
    "only after `atomaestro` is on PyPI",
    "only after that project is on PyPI",
    "only after that project is published",
    "which is not on PyPI yet",
    "is not on PyPI yet",
    "use the unpublished `atomaestro`",
    "Future, only after atomaestro is on PyPI",
)

STALE_PUBLISHED_EXTRAS = (
    'python -m pip install "matter-vis[gpu]==0.0.6"',
    'python -m pip install "matter-vis[web]==0.0.6"',
    'python -m pip install "matter-vis[tui]==0.0.6"',
    'python -m pip install "matter-vis[cube,tui]==0.0.6"',
    'python -m pip install "matter-vis[vtk]==0.0.6"',
    'python -m pip install "matter-vis[gpu,animation]==0.0.6"',
)

INSPECT_LEAF_KEYS = {
    "schema",
    "ok",
    "warnings",
    "source.path",
    "source.sha256",
    "source.input_format",
    "source.frame",
    "source.total_frames",
    "structure.site_records",
    "structure.bond_records",
    "structure.parsed_atoms",
    "structure.displayed_atoms",
    "structure.fragments",
    "structure.has_disorder",
    "structure.has_lattice",
    "structure.pbc",
    "structure.synthetic_cell",
    "structure.periodic",
}

_FENCE = re.compile(r"```(?:bash|console|sh)?\n(.*?)```", re.DOTALL)
_FLAG = re.compile(r"(?<![\w-])(--[a-zA-Z][a-zA-Z0-9-]*)")
def _markdown_files() -> list[Path]:
    return sorted(path for path in SKILLS.rglob("*.md") if path.is_file())


def _cli_flags() -> set[str]:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    for builder in _parser_builders().values():
        builder(subparsers)
    flags: set[str] = {"--help", "-h", "-o", "--json"}
    for action in parser._actions:
        flags.update(action.option_strings)
    for sub in subparsers.choices.values():
        for action in sub._actions:
            flags.update(action.option_strings)
        for group in getattr(sub, "_mutually_exclusive_groups", ()):
            for action in group._actions:
                flags.update(action.option_strings)
    # skills is registered outside _parser_builders().
    flags.update({"--json", "--file", "--all", "--help", "-h"})
    return {flag for flag in flags if flag.startswith("-")}


def test_bundled_skills_are_the_expected_forest() -> None:
    assert _BUNDLED_SKILL_NAMES == set(EXPECTED_SKILLS)
    assert tuple(item.name for item in list_skills()) == EXPECTED_SKILLS
    for name in EXPECTED_SKILLS:
        rows = tree(get_skill(name))
        assert rows and rows[0]["path"] == "SKILL.md"


def test_skill_markdown_links_resolve() -> None:
    for skill in list_skills():
        tree(skill)


def test_current_install_docs_do_not_treat_atomaestro_as_unpublished() -> None:
    documents = list(CURRENT_INSTALL_DOCS) + _markdown_files()
    for path in documents:
        text = path.read_text(encoding="utf-8")
        lowered = text
        for phrase in STALE_FUTURE_PYPI:
            assert phrase not in lowered, f"{path} still contains {phrase!r}"
        for command in STALE_PUBLISHED_EXTRAS:
            assert command not in text, f"{path} still advertises {command}"


def test_published_minimum_is_the_recovery_lower_bound() -> None:
    assert DIST_NAME == "atomaestro"
    assert ATOMAESTRO_PUBLISHED_MINIMUM == "0.0.7"
    installation = (
        SKILLS / "visualize-materials" / "references" / "installation.md"
    ).read_text(encoding="utf-8")
    bound = f'"atomaestro>={ATOMAESTRO_PUBLISHED_MINIMUM}"'
    assert bound in installation
    assert "pip install --upgrade" in installation
    assert "against a satisfying install" in installation
    assert "pip install -U matter-vis" in installation
    # Recovery must not recommend upgrading a working atomaestro install.
    assert "pip install --upgrade atomaestro" not in installation
    assert "pip install -U atomaestro" not in installation
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"`atomaestro` {ATOMAESTRO_PUBLISHED_MINIMUM} on PyPI" in readme


def test_inspect_skill_matches_inspect_payload_keys() -> None:
    # Keep the helpers imported so a signature change fails collection loudly.
    assert inspect_payload.__name__ == "inspect_payload"
    assert inspect_properties_payload.__name__ == "inspect_properties_payload"

    inspect_skill = (SKILLS / "inspect-structure" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    diagnose = (
        SKILLS / "visualize-materials" / "references" / "diagnose-and-select.md"
    ).read_text(encoding="utf-8")
    for document in (inspect_skill, diagnose):
        assert "mattervis.inspect/v1" in document
        assert "structure.displayed_atoms" in document
        assert "structure.parsed_atoms" in document
        collapsed = " ".join(document.split())
        assert "major or minor occupancy" in collapsed
        assert "major and minor occupancy counts and fraction" not in collapsed
        assert "formulas or species" in collapsed
        names = set(re.findall(r"`(source\.[a-z_]+|structure\.[a-z_]+)`", document))
        assert names
        assert names <= INSPECT_LEAF_KEYS


def test_operate_skill_lists_implemented_commands() -> None:
    document = (SKILLS / "operate-structure" / "SKILL.md").read_text(encoding="utf-8")
    hyphenated = [name.replace("_", "-") for name in IMPLEMENTED_COMMANDS]
    for name in hyphenated:
        assert name in document, name
    assert "operate supercell" in document
    assert "The input is a CIF" in document
    # The implemented-command sentence must not grow an invented name.
    block = document.split("Implemented commands", 1)[1].split("```", 1)[0]
    named = re.findall(r"`([a-z]+(?:-[a-z]+)*)`", block)
    assert named == hyphenated


def test_skill_fenced_cli_flags_exist() -> None:
    known = _cli_flags()
    # pip / git flags that may appear in install fences, plus operate shorts.
    allowed_non_cli = {
        "--upgrade",
        "-U",
        "-y",
        "-e",
        "-o",
    }
    missing: list[str] = []
    for path in _markdown_files():
        text = path.read_text(encoding="utf-8")
        for fence in _FENCE.findall(text):
            if "mat-vis " not in fence and "pip install" not in fence:
                continue
            for flag in _FLAG.findall(fence):
                if flag in known or flag in allowed_non_cli:
                    continue
                missing.append(f"{path.relative_to(ROOT)}: {flag}")
    assert missing == []


def test_mentioned_skill_names_exist() -> None:
    known = set(EXPECTED_SKILLS)
    # Prefix fragments that are not skill names.
    ignored = {
        "compose-scientific-figures",
        "inspect-structure-tui",
        "operate-structure",
        "serve-viewer",
        "visualize-materials",
        "inspect-structure",
    }
    dangling: list[str] = []
    for path in list(_markdown_files()) + list(CURRENT_INSTALL_DOCS):
        body = path.read_text(encoding="utf-8")
        for match in re.finditer(r"skills/([a-z0-9-]+)", body):
            name = match.group(1)
            if name not in known:
                dangling.append(f"{path.relative_to(ROOT)}: skills/{name}")
        for match in re.finditer(r"(?:the|Use the) `([a-z0-9-]+)` skill", body):
            name = match.group(1)
            if name not in known:
                dangling.append(f"{path.relative_to(ROOT)}: `{name}` skill")
    assert dangling == []
    assert ignored == known
