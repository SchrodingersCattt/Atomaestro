"""Known gaps between the backends and the physical-scale contract.

This is the only place the conformance suite may expect a failure. Each
entry turns its combinations into ``xfail(strict=True)``: while the
backend is wrong the test xfails; once it is fixed the test XPASSes,
strict mode turns that into a failure, and the entry must be deleted.
``test_ledger.py`` rejects entries that name an unknown backend, check or
case, and entries that no generated test uses.

``check="*"`` covers every check of the backend (used for "no adapter
yet"). ``cases=None`` covers every case the backend runs.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

ANY_CHECK = "*"
NO_ADAPTER = "no adapter yet"


@dataclass(frozen=True)
class LedgerEntry:
    backend: str
    check: str
    reason: str
    cases: frozenset[str] | None = None

    def covers(self, backend: str, case_id: str, check: str) -> bool:
        return (
            self.backend == backend
            and self.check in (ANY_CHECK, check)
            and (self.cases is None or case_id in self.cases)
        )


def _cases(*names: str) -> frozenset[str]:
    return frozenset(names)


LEDGER: tuple[LedgerEntry, ...] = ()


def entry_for(backend: str, case_id: str, check: str) -> LedgerEntry | None:
    matches = [entry for entry in LEDGER if entry.covers(backend, case_id, check)]
    if len(matches) > 1:
        raise AssertionError(f"overlapping ledger entries for {backend}/{case_id}/{check}")
    return matches[0] if matches else None


def marks_for(backend: str, case_id: str, check: str) -> list:
    entry = entry_for(backend, case_id, check)
    if entry is None:
        return []
    return [pytest.mark.xfail(strict=True, reason=f"ledger: {entry.reason}")]
