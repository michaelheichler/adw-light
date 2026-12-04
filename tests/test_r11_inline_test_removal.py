import json
import shlex
import time
import unittest
from pathlib import Path

from in_memory_hook import (
    DENY,
    LIBRARY_NEEDED,
    LIBRARY_READY,
    TEST_WRITER,
    InMemoryHookCase,
)
from lib import language_layer
from lib.tests_policy import PendingChange, is_unread_removal

GATE = "test_write_gate"
WRITE_UNPROVEN = "write_unproven"
WOULD_BLOCK = "would_block"
RUST_PATH = "src/lib.rs"
PYTHON_PATH = "src/calc.py"
GO_PATH = "src/calc.go"
ZIG_PATH = "src/calc.zig"
BROKEN_GO_PATH = "src/broken.go"
RUST_BEFORE = """pub fn add(left: i32, right: i32) -> i32 {
    left + right
}

#[test]
fn adds_values() {
    assert_eq!(add(1, 2), 3);
}
"""
RUST_AFTER = """pub fn add(left: i32, right: i32) -> i32 {
    left + right
}
"""
PYTHON_BEFORE = """def add(left, right):
    return left + right


def test_adds_values():
    assert add(1, 2) == 3
"""
PYTHON_AFTER = """def add(left, right):
    return left + right
"""
GO_BEFORE = """package calc

import "testing"

func Add(left, right int) int {
    return left + right
}

func TestAdd(t *testing.T) {
    if Add(1, 2) != 3 {
        t.Fail()
    }
}
"""
GO_AFTER = """package calc

func Add(left, right int) int {
    return left + right
}
"""
ZIG_BEFORE = """const std = @import("std");

test "adds values" {
    try std.testing.expectEqual(@as(i32, 3), 1 + 2);
}
"""
ZIG_AFTER = 'const std = @import("std");\n'
BROKEN_GO_BEFORE = """package calc

import "testing"

func broken(

func TestAdd(t *testing.T) {
    t.Fail()
}
"""
BROKEN_GO_AFTER = """package calc

func broken(
"""
FILES = {
    "Cargo.toml": "",
    RUST_PATH: RUST_BEFORE,
    PYTHON_PATH: PYTHON_BEFORE,
    GO_PATH: GO_BEFORE,
    ZIG_PATH: ZIG_BEFORE,
    BROKEN_GO_PATH: BROKEN_GO_BEFORE,
}


class InlineTestRemovalTests(InMemoryHookCase):
    state: Path
    work: Path
    language = True
    files = FILES

    def edit(self, relative, old, new, agent_type=None):
        payload = {
            "cwd": str(self.work),
            "tool_name": "Edit",
            "tool_input": {
                "file_path": str(self.work / relative),
                "old_string": old,
                "new_string": new,
            },
        }
        if agent_type is not None:
            payload["agent_type"] = agent_type
        return self.hook("PreToolUse", payload)

    def ledger_rows(self, rules):
        ledger = self.state / "ledger" / "ledger.jsonl"
        lines = (
            ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
        )
        return tuple(
            (row["rule"], row["outcome"])
            for line in lines
            if line.strip()
            for row in (json.loads(line),)
            if row.get("session_id") == self.session() and row.get("rule") in rules
        )

    @unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
    def test_non_writer_removing_a_rust_inline_test_gets_the_gate(self):
        """The test fails when a real bug enters the code it exercises."""
        verdicts = (
            self.edit(RUST_PATH, RUST_BEFORE, RUST_AFTER),
            self.write(self.work / RUST_PATH, RUST_AFTER),
        )
        self.assertEqual(verdicts, ((DENY, [GATE]), (DENY, [GATE])))

    @unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
    def test_python_and_go_inline_test_removals_get_the_gate(self):
        """Use a parameterized test for several inputs."""
        cases = (
            (PYTHON_PATH, PYTHON_BEFORE, PYTHON_AFTER),
            (GO_PATH, GO_BEFORE, GO_AFTER),
        )
        verdicts = [self.edit(path, before, after) for path, before, after in cases]
        self.assertEqual(verdicts, [(DENY, [GATE])] * len(cases))

    @unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
    def test_parsed_shell_write_removing_an_inline_test_gets_the_gate(self):
        """Feed input, check the return value."""
        command = "printf %s " + shlex.quote(RUST_AFTER) + " > " + RUST_PATH
        self.assertEqual(self.bash(command), (DENY, [GATE]))

    @unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
    def test_removal_by_the_test_writer_is_allowed(self):
        """A test must verify what the code does for its client, never how it does it."""
        self.assertEqual(
            self.edit(RUST_PATH, RUST_BEFORE, RUST_AFTER, TEST_WRITER), (None, [])
        )

    @unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
    def test_non_writer_edit_that_keeps_every_inline_test_is_allowed(self):
        """A test must verify what the code does for its client, never how it does it."""
        old = "    left + right\n"
        new = "    right + left\n"
        self.assertEqual(self.edit(RUST_PATH, old, new), (None, []))

    @unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
    def test_ordinary_rust_and_go_edits_do_not_spend_the_grammar_budget(self):
        """The real trade-off sits between protection and speed."""
        changes = (
            PendingChange(RUST_PATH, "pub fn value() -> i32 { 1 }\n", "pub fn value() -> i32 { 2 }\n"),
            PendingChange(GO_PATH, "package calc\n\nfunc Value() int { return 1 }\n", "package calc\n\nfunc Value() int { return 2 }\n"),
        )
        with language_layer.own_budget(0, time.monotonic() + 60):
            with language_layer.run_out_watch() as exhausted:
                decisions = (
                    is_unread_removal(changes[0], str(self.work)),
                    is_unread_removal(changes[1], str(self.work)),
                )
        self.assertEqual((decisions, exhausted), ((False, False), set()))

    @unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
    def test_removal_without_a_grammar_or_after_a_parse_failure_is_report_only(self):
        """The test fails when a real bug enters the code it exercises."""
        decisions = (
            self.write(self.work / ZIG_PATH, ZIG_AFTER)[0],
            self.write(self.work / BROKEN_GO_PATH, BROKEN_GO_AFTER)[0],
        )
        self.assertEqual(
            (decisions, self.ledger_rows({GATE})),
            ((None, None), ((GATE, WOULD_BLOCK), (GATE, WOULD_BLOCK))),
        )

    def test_unparsed_shell_write_takes_the_report_only_path(self):
        """Feed input, check the return value."""
        decision, _ = self.bash("perl -e 'eval $ARGV[0]'")
        self.assertEqual(
            (decision, self.ledger_rows({GATE, WRITE_UNPROVEN})),
            (None, ((WRITE_UNPROVEN, WOULD_BLOCK),)),
        )


if __name__ == "__main__":
    unittest.main()
