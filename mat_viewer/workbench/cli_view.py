"""Bounded views of scientific reports for readers with a limited context.

A complete report repeats every site and can exceed a megabyte. ``brief``
keeps its shape and says where each omitted part is, and ``select`` prints
one part by that same path.
"""

from __future__ import annotations

from difflib import get_close_matches
import json
from typing import Any

BRIEF_SCHEMA = "atomaestro.scientific-brief/v1"
BRIEF_CHARACTERS = 6000
# Tried in order until the data fits: list entries kept, and levels shown.
# Entries go before levels, because a deep scalar is often the answer itself.
_BUDGETS = (
    (12, 9), (6, 9), (3, 9), (1, 9), (1, 7), (1, 6), (1, 5), (0, 5), (0, 4), (0, 3), (0, 2),
)


def brief(record: dict) -> dict:
    """The report header and its data, with long parts replaced by pointers."""
    view = {
        "schema": BRIEF_SCHEMA,
        **{
            key: record[key]
            for key in ("capability", "status", "parameters", "molcryskit_version")
            if key in record
        },
        "source_sha256": [item.get("source_sha256") for item in record.get("inputs", ())],
        "warnings": _fit(record.get("warnings", []), "warnings", BRIEF_CHARACTERS // 6),
    }
    for key in ("data", "structures", "files"):
        if record.get(key):
            view[key] = _fit(record[key], key)
    return view


def brief_fields(record: dict) -> dict:
    """Any other JSON report, each field shortened on its own."""
    return {key: _fit(value, key, BRIEF_CHARACTERS // 3) for key, value in record.items()}


def add_view_arguments(parser) -> None:
    view = parser.add_mutually_exclusive_group()
    view.add_argument(
        "--brief",
        action="store_true",
        help="Print the report with long parts replaced by their --select path.",
    )
    view.add_argument(
        "--select",
        metavar="PATH",
        help="Print one part of the report, for example data.contacts.0 or data.contacts.*.id.",
    )


def _fit(value: Any, path: str, characters: int = BRIEF_CHARACTERS) -> Any:
    for entries, levels in _BUDGETS:
        view = _shorten(value, path, entries, levels)
        if len(json.dumps(view, ensure_ascii=False)) <= characters:
            break
    return view


def _shorten(value: Any, path: str, entries: int, levels: int) -> Any:
    if not isinstance(value, (dict, list)) or not value:
        if isinstance(value, str) and len(value) > 400:
            return {"omitted": f"{len(value)} characters", "select": path}
        return value
    # A vector or a small matrix is a value, not a collection.
    if isinstance(value, list) and len(json.dumps(value)) <= 120:
        return value
    if levels <= 0:
        return {"count": len(value), "select": path}
    if isinstance(value, dict):
        # Fields are always shown. A table keyed by ID is cut like a list.
        table = len(value) > max(entries, 4) and all(
            isinstance(item, (dict, list)) for item in value.values()
        )
        if not table:
            return {
                key: _shorten(item, f"{path}.{key}", entries, levels - 1)
                for key, item in value.items()
            }
        view = {"count": len(value), "select": path, "keys": [*list(value)[:4], "..."]}
        if entries:
            key = next(iter(value))
            view["first"] = _shorten(value[key], f"{path}.{key}", entries, levels - 1)
        return view
    if len(value) <= entries:
        return [
            _shorten(item, f"{path}.{index}", entries, levels - 1)
            for index, item in enumerate(value)
        ]
    view = {"count": len(value), "select": path}
    if entries:
        view["first"] = _shorten(value[0], f"{path}.0", entries, levels - 1)
    return view


def select(record: Any, path: str) -> Any:
    """The part of a report at a dotted path; ``*`` maps over a list."""
    value = record
    steps = path.split(".")
    for position, step in enumerate(steps):
        here = ".".join(steps[:position]) or "the report"
        if step == "*" and isinstance(value, (list, dict)):
            items = value.values() if isinstance(value, dict) else value
            rest = ".".join(steps[position + 1 :])
            return [select(item, rest) if rest else item for item in items]
        if isinstance(value, dict):
            if step not in value:
                raise ValueError(f"{here} has no {step!r}; it has {_names(value)}")
            value = value[step]
        elif isinstance(value, list):
            if not step.isdigit() or int(step) >= len(value):
                raise ValueError(f"{here} is a list of {len(value)}; use 0 to {len(value) - 1} or *")
            value = value[int(step)]
        else:
            raise ValueError(f"{here} is a single value and has no {step!r}")
    return value


def _names(mapping: dict, limit: int = 20) -> str:
    names = [str(key) for key in mapping]
    return ", ".join(names[:limit]) + (", ..." if len(names) > limit else "") or "no entries"


def capability_lines() -> list[str]:
    """One line for each capability: name, second input, required parameters, title."""
    from .registry import capabilities

    lines = []
    for spec in capabilities().values():
        item = spec.describe()
        needs = list(item["parameters"].get("required", ()))
        if item["target_required"]:
            needs.insert(0, "--target")
        note = f" [needs {', '.join(needs)}]" if needs else ""
        missing = "" if item["available"] else " (unavailable: needs a newer MolCrysKit)"
        lines.append(f"{item['name']}: {item['title']}{note}{missing}")
    return lines


def resolve_name(name: str) -> str:
    """Accept hyphens as in ``operate`` and suggest the nearest real name."""
    from .registry import capabilities

    known = capabilities()
    resolved = name.strip().replace("-", "_")
    if resolved in known:
        return resolved
    near = get_close_matches(resolved, known, n=3, cutoff=0.5)
    hint = f"; did you mean {' or '.join(near)}?" if near else "."
    raise ValueError(
        f"unknown scientific capability {name!r}{hint} Run 'mat-vis science list' for all names."
    )


def describe_one(name: str) -> dict:
    """Parameters and result schema of one capability, without the revision plumbing."""
    from .registry import capabilities

    item = capabilities()[resolve_name(name)].describe()
    item.pop("operand_schema", None)
    return item


def parameter_message(name: str, error) -> str:
    """A pydantic error as one line that names the parameters to correct."""
    from .registry import capabilities

    problems = []
    for item in error.errors():
        where = ".".join(str(part) for part in item["loc"]) or "parameters"
        if item["type"] == "missing":
            problems.append(f"{where} is required")
        elif item["type"] == "extra_forbidden":
            problems.append(f"{where} is not a parameter")
        else:
            message = item["msg"]
            problems.append(f"{where}: {message[:1].lower()}{message[1:]}")
    known = capabilities()[name].describe()["parameters"].get("properties", {})
    return (
        f"{name}: {'; '.join(problems)}. Parameters are {', '.join(known) or 'none'}. "
        f"Run 'mat-vis science describe {name}' for their types."
    )


__all__ = [
    "BRIEF_SCHEMA",
    "add_view_arguments",
    "brief",
    "brief_fields",
    "capability_lines",
    "describe_one",
    "parameter_message",
    "resolve_name",
    "select",
]
