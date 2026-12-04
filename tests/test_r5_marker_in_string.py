import fcntl
import json
import shutil
import time
import unittest
from pathlib import Path
from typing import ClassVar, TextIO

from in_memory_hook import InMemoryHookCase
from lib import language_layer
from t19_language_home import BUNDLE, GRAMMARS, LIBRARY_NEEDED, LIBRARY_READY, VENV

GRAMMAR_WAIT_SECONDS = 30

STRING_CASES = (
    ("python", "sample.py", 'value = "x # Now we loop over items"\n'),
    ("javascript", "sample.js", 'const value = "x // Now we loop over items";\n'),
    ("rust", "sample.rs", 'const VALUE: &str = "x // Now we loop over items";\n'),
    ("go", "sample.go", 'package main\nvar value = "x // Now we loop over items"\n'),
    ("bash", "sample.sh", 'value="x # Now we loop over items"\n'),
    ("jq", "sample.jq", '.value = "x # Now we loop over items"\n'),
    ("sql", "sample.sql", "SELECT 'x -- Now we loop over items';\n"),
    ("xml", "sample.xml", '<value text="x <!-- Now we loop over items --> y"/>\n'),
)


def ledger_rows(case, path):
    ledger = case.state / "ledger" / "ledger.jsonl"
    lines = ledger.read_text(encoding="utf-8").splitlines() if ledger.exists() else []
    return tuple(
        row
        for line in lines
        if (row := json.loads(line)).get("session_id") == case.session()
        and row.get("path") == str(path)
    )


def comment_rows(rows):
    return tuple(row for row in rows if row.get("family") == "comment")


def rule_rows(rows, rule):
    return tuple(row for row in rows if row.get("rule") == rule)


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class MarkerInStringTests(InMemoryHookCase):
    language = True
    root: ClassVar[Path]
    home: ClassVar[Path]
    state: ClassVar[Path]
    work: ClassVar[Path]

    def test_comment_marker_inside_a_string_gives_no_comment_finding_in_eight_grammars(
        self,
    ):
        """A test must verify what the code does for its client, never how it does it."""
        results = []

        for language, relative, content in STRING_CASES:
            with self.subTest(language=language):
                path = self.work / relative
                decision, _ = self.write(path, content)
                results.append((decision, comment_rows(ledger_rows(self, path))))

        self.assertEqual([(None, ())] * len(STRING_CASES), results)

    def test_jq_string_with_a_hash_gives_no_comment_finding(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "filter.jq"

        decision, _ = self.write(path, '"x # y"\n')

        self.assertEqual((None, ()), (decision, comment_rows(ledger_rows(self, path))))

    def test_language_without_a_grammar_gets_exactly_one_observe_note(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "unknown.jinja"
        content = "{# Now we loop over items #}\n"

        first_decision, _ = self.write(path, content)
        second_decision, _ = self.write(path, content)
        rows = ledger_rows(self, path)
        observe_rows = rule_rows(rows, "comments_unchecked")
        guessed_rows = tuple(
            row for row in comment_rows(rows) if row.get("rule") != "comments_unchecked"
        )

        self.assertEqual(
            (None, None, 1, ("would_block",), ()),
            (
                first_decision,
                second_decision,
                len(observe_rows),
                tuple(row.get("outcome") for row in observe_rows),
                guessed_rows,
            ),
        )

    def test_no_comment_rule_blocks_without_a_grammar(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "unchecked.jinja"

        decision, _ = self.write(path, "{# Now we loop over items #}\n")
        blocking_rows = tuple(
            row
            for row in comment_rows(ledger_rows(self, path))
            if row.get("outcome") == "block"
        )

        self.assertEqual((None, ()), (decision, blocking_rows))


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class PendingGrammarMarkerTests(InMemoryHookCase):
    language = True
    root: ClassVar[Path]
    home: ClassVar[Path]
    state: ClassVar[Path]
    work: ClassVar[Path]
    version_cache: ClassVar[Path]
    download_lock: ClassVar[TextIO]
    started_downloads: ClassVar[set[str]]

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.started_downloads = set()
        cls.home = cls.root / "pending-home"
        adw = cls.home / ".adw-lite"
        (adw / "install").mkdir(parents=True)
        (adw / "install" / "venv").symlink_to(VENV, target_is_directory=True)
        source = next((GRAMMARS / BUNDLE).glob("v*/bundles")).parent
        cls.version_cache = adw / "cache" / "grammars" / BUNDLE / source.name
        cls.version_cache.mkdir(parents=True)
        shutil.copy(source / "manifest.json", cls.version_cache)
        (cls.version_cache / "bundles").symlink_to(
            source / "bundles", target_is_directory=True
        )
        cls.download_lock = (cls.version_cache / ".download.lock").open("a")
        fcntl.flock(cls.download_lock, fcntl.LOCK_EX)
        cls.addClassCleanup(cls.wait_for_download)

    @classmethod
    def wait_for_download(cls):
        fcntl.flock(cls.download_lock, fcntl.LOCK_UN)
        deadline = time.monotonic() + GRAMMAR_WAIT_SECONDS
        while not cls.downloads_finished() and time.monotonic() < deadline:
            time.sleep(0.1)
        fcntl.flock(cls.download_lock, fcntl.LOCK_EX)
        fcntl.flock(cls.download_lock, fcntl.LOCK_UN)
        cls.download_lock.close()

    @classmethod
    def downloads_finished(cls):
        libs = cls.version_cache / "libs"
        return all(any(libs.glob(f"libtree_sitter_{name}*")) for name in cls.started_downloads)

    def test_pending_or_late_grammar_download_gives_the_same_note_and_no_block(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "pending.rs"
        content = "fn main() {\n    // Now we loop over all items here\n}\n"
        self.started_downloads.add("rust")

        with language_layer.own_budget(len(content), time.monotonic() - 1):
            decision, _ = self.write(path, content)
        rows = rule_rows(ledger_rows(self, path), "comments_unchecked")

        self.assertEqual(
            (None, 1, ("would_block",)),
            (decision, len(rows), tuple(row.get("outcome") for row in rows)),
        )

    def test_pending_embedded_script_grammar_gives_one_note_and_no_block(self):
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "pending.html"
        content = "<script>\n// Now we loop over all items here\n</script>\n"
        self.started_downloads.update(("html", "javascript"))

        with language_layer.own_budget(len(content), time.monotonic() - 1):
            decision, _ = self.write(path, content)
        rows = ledger_rows(self, path)
        notes = rule_rows(rows, "comments_unchecked")
        blocks = tuple(row for row in rows if row.get("outcome") == "block")

        self.assertEqual(
            (None, (("comments_unchecked", "would_block"),), ()),
            (
                decision,
                tuple((row.get("rule"), row.get("outcome")) for row in notes),
                blocks,
            ),
        )


if __name__ == "__main__":
    unittest.main()
