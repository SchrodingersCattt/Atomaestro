"""The ledger names real backends, checks and cases, and every entry is used."""

from __future__ import annotations

from tests.conformance.backends import BACKENDS, BACKENDS_BY_ID
from tests.conformance.checks import CHECKS
from tests.conformance.fixtures import CASES_BY_ID
from tests.conformance.harness import all_combinations
from tests.conformance.ledger import ANY_CHECK, LEDGER, NO_ADAPTER, entry_for


def test_entries_name_existing_backends_checks_and_cases():
    known_cases = set(CASES_BY_ID) | {case for _, case, _ in all_combinations()}
    for entry in LEDGER:
        assert entry.backend in BACKENDS_BY_ID, entry
        assert entry.check == ANY_CHECK or entry.check in (*CHECKS, "cross_panel"), entry
        assert entry.reason.strip(), entry
        assert entry.cases is None or entry.cases <= known_cases, entry


def test_every_entry_covers_a_generated_test():
    combos = all_combinations()
    for entry in LEDGER:
        assert any(entry.covers(*combo) for combo in combos), f"unused ledger entry: {entry}"


def test_entries_do_not_overlap():
    for combo in all_combinations():
        entry_for(*combo)  # raises on overlap


def test_every_backend_is_measured_or_ledgered():
    for backend in BACKENDS:
        if backend.adapter is not None or backend.module is not None:
            continue
        entries = [entry for entry in LEDGER if entry.backend == backend.backend_id]
        assert entries and all(NO_ADAPTER in entry.reason for entry in entries), backend.backend_id
