from __future__ import annotations

import json
import time
import unittest
from pathlib import Path

from in_memory_hook import InMemoryHookCase
from lib import language_layer

TIME_BUDGET = "time_budget"
SIZE_BUDGET = "size_budget"
NOT_CHECKED = "not_checked"
GO_SOURCE = """package main

func resetCounter() int {
    // Reset counter to zero value
    return 0
}
"""


def budget_rows(
    case: ParseBudgetRunOut, path: Path, reason: str
) -> list[dict[str, object]]:
    ledger = case.state / "ledger" / "ledger.jsonl"
    rows = (
        json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()
    )
    return [
        row
        for row in rows
        if row.get("path") == str(path) and row.get("reason") == reason
    ]


class ParseBudgetRunOut(InMemoryHookCase):
    root: Path
    home: Path
    state: Path
    work: Path
    language = True

    def test_run_out_time_budget_writes_one_not_checked_row_with_path_and_reason(
        self,
    ) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "time-ledger.go"
        with language_layer.own_budget(len(GO_SOURCE), time.monotonic() - 1):
            decision, _ = self.write(path, GO_SOURCE)
        rows = budget_rows(self, path, TIME_BUDGET)
        row: dict[str, object] = next(iter(rows), {})

        self.assertEqual(
            (
                decision,
                len(rows),
                row.get("outcome"),
                row.get("path"),
                row.get("reason"),
                row.get("session_id"),
                bool(row.get("hook")),
                bool(row.get("event")),
                bool(row.get("ts")),
            ),
            (
                None,
                1,
                NOT_CHECKED,
                str(path),
                TIME_BUDGET,
                self.session(),
                True,
                True,
                True,
            ),
        )

    def test_mixed_script_languages_over_budget_write_one_not_checked_row(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "mixed-budget.html"
        content = (
            '<script>const count = 1;</script>\n'
            '<script lang="ts">const total: number = 2;</script>\n'
        )

        with language_layer.own_budget(0, time.monotonic() + 60):
            decision, _ = self.write(path, content)
        rows = budget_rows(self, path, SIZE_BUDGET)

        self.assertEqual(
            (decision, [(row.get("path"), row.get("outcome")) for row in rows]),
            (None, [(str(path), NOT_CHECKED)]),
        )

    def test_run_out_time_budget_allows_the_write(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "time-decision.go"
        content = GO_SOURCE.replace("resetCounter", "clearCounter")

        with language_layer.own_budget(len(content), time.monotonic() - 1):
            decision, _ = self.write(path, content)

        self.assertIsNone(decision)

    def test_run_out_size_budget_writes_the_row_and_allows(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "size-ledger.go"
        content = GO_SOURCE.replace("resetCounter", "zeroCounter")
        with language_layer.own_budget(len(content) - 1, time.monotonic() + 60):
            decision, _ = self.write(path, content)
        rows = budget_rows(self, path, SIZE_BUDGET)
        row: dict[str, object] = next(iter(rows), {})

        self.assertEqual(
            (
                decision,
                len(rows),
                row.get("outcome"),
                row.get("path"),
                row.get("reason"),
                row.get("session_id"),
                bool(row.get("hook")),
                bool(row.get("event")),
                bool(row.get("ts")),
            ),
            (
                None,
                1,
                NOT_CHECKED,
                str(path),
                SIZE_BUDGET,
                self.session(),
                True,
                True,
                True,
            ),
        )


if __name__ == "__main__":
    unittest.main()
