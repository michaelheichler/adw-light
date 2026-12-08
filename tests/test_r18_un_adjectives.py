import gzip
import json
import subprocess
import sys
import unittest
from functools import partial
from importlib import import_module
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from urllib.parse import urlsplit

from in_memory_hook import PASSED, InMemoryHookCase

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "engine"))
slop_structure = import_module("lib.slop_structure")

PASSIVE = "passive_voice"
NOTES = "notes.md"
UNCHANGED = "The value is unchanged."
UN_ADJECTIVE_TEXT = (
    f"{UNCHANGED}\n\n"
    "The cause is unknown.\n\n"
    "The variable is unset.\n\n"
    "The file was unread.\n\n"
    "The flags were unused."
)
BE_FORMS = ("am", "is", "are", "was", "were", "be", "been", "being", "is being")
UN_ADJECTIVES = ("unchanged", "unknown", "unset", "unread", "unused")


def passive_rules(text: str) -> list[str]:
    return [
        row["rule"]
        for row in slop_structure.scan_slop_structure(NOTES, text)
        if row["rule"] == PASSIVE
    ]


class UnAdjectiveHooks(InMemoryHookCase):
    work: Path

    def test_five_un_adjectives_in_a_written_markdown_file_give_no_passive(
        self,
    ) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        verdict = self.write(self.work / NOTES, f"# Notes\n\n{UN_ADJECTIVE_TEXT}\n")

        self.assertEqual(verdict, PASSED)

    def test_five_un_adjectives_in_a_stop_reply_give_no_reply_scan_row(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        self.respond(
            "Stop", {"cwd": str(self.work), "last_assistant_message": UN_ADJECTIVE_TEXT}
        )

        self.assertNotIn(PASSIVE, self.ledger_rules("assistant-reply.md"))

    def test_is_unchanged_in_a_written_file_leaves_stop_unblocked(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        path = self.work / "recorded.md"
        content = f"# Notes\n\n{UNCHANGED}\n"
        payload = {
            "cwd": str(self.work),
            "tool_name": "Write",
            "tool_input": {"file_path": str(path), "content": content},
        }
        self.respond("PreToolUse", payload)
        path.write_text(content, encoding="utf-8")
        self.respond(
            "PostToolUse", {**payload, "tool_response": {"filePath": str(path)}}
        )

        response = self.respond("Stop", {"cwd": str(self.work)})

        self.assertEqual(response, {})

    def test_real_passives_are_still_reported_without_a_deny(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        sentences = (
            "The file was changed.",
            "The value is changed by the hook.",
            "The flag was set.",
        )
        for number, sentence in enumerate(sentences):
            with self.subTest(sentence=sentence):
                verdict = self.write(self.work / f"notes-{number}.md", sentence)

                self.assertEqual(verdict, (None, [PASSIVE]))


class UnAdjectiveScanner(unittest.TestCase):
    def test_every_be_form_before_each_un_adjective_gives_no_passive(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        for be_form, adjective in product(BE_FORMS, UN_ADJECTIVES):
            with self.subTest(be_form=be_form, adjective=adjective):
                findings = passive_rules(f"The value {be_form} {adjective}.")

                self.assertEqual(findings, [])

    def test_exemption_ignores_case(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        for sentence in ("The value Is Unchanged.", "The cause WAS UNKNOWN."):
            with self.subTest(sentence=sentence):
                findings = passive_rules(sentence)

                self.assertEqual(findings, [])

    def test_un_words_with_a_real_verb_still_fire(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        sentences = (
            "The door was unlocked.",
            "The package was uninstalled.",
            "The box was unpacked.",
            "The change was undone.",
        )
        for sentence in sentences:
            with self.subTest(sentence=sentence):
                findings = passive_rules(sentence)

                self.assertEqual(findings, [PASSIVE])

    def test_under_prefixed_participles_fire_as_today(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        for sentence in ("The plan was understood.", "The work is undertaken."):
            with self.subTest(sentence=sentence):
                findings = passive_rules(sentence)

                self.assertEqual(findings, [PASSIVE])


class UnWordData(unittest.TestCase):
    other_wordnet: Path
    output: Path
    invalid_data_paths: tuple[Path, Path, Path]

    @classmethod
    def setUpClass(cls) -> None:
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        root = Path(workspace.name)
        cls.other_wordnet = root / "different.xml.gz"
        cls.other_wordnet.write_bytes(gzip.compress(b"<LexicalResource/>"))
        cls.output = root / "output.json"
        damaged = root / "damaged.json"
        damaged.write_text("{", encoding="utf-8")
        wrong_shape = root / "wrong-shape.json"
        wrong_shape.write_text("{}", encoding="utf-8")
        cls.invalid_data_paths = (root / "missing.json", damaged, wrong_shape)

    def test_data_file_records_its_pinned_source(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        dataset = json.loads(
            (PROJECT / "engine/lib/un_words.json").read_text(encoding="utf-8")
        )

        source = dataset["source"]
        source_url = urlsplit(source["url"])
        self.assertEqual(source["name"], "Open English WordNet")
        self.assertEqual(source["edition"], "2025-edition")
        self.assertEqual(source_url.scheme, "https")
        self.assertTrue(source_url.hostname)
        self.assertEqual(
            source["sha256"],
            "9ca6d1dcb75f822fdd66617f7d9da48142ace38dd544d6ad5e2feca1674ad3fe",
        )
        self.assertLessEqual({"unchanged", "unset"}, set(dataset["adjectives"]))
        self.assertNotIn("undone", dataset["adjectives"])
        self.assertLessEqual({"undone", "unlocked"}, set(dataset["verb_forms"]))

    def test_build_tool_refuses_an_input_with_a_wrong_hash(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        build = subprocess.run(
            [
                sys.executable,
                str(PROJECT / "tools/build_un_words.py"),
                str(self.other_wordnet),
                str(self.output),
            ],
            capture_output=True,
            check=False,
        )

        self.assertEqual((build.returncode, self.output.exists()), (1, False))

    def test_invalid_data_file_keeps_the_rule_firing(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        for path in self.invalid_data_paths:
            with self.subTest(path=path.name):
                with mock.patch.object(
                    slop_structure,
                    "un_words",
                    partial(slop_structure.load_un_words, path),
                ):
                    self.assertEqual(passive_rules(UNCHANGED), [PASSIVE])

                self.assertIsNone(slop_structure.load_un_words(path))
