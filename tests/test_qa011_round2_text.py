import json
import unittest

from fake_repo_home import FakeRepoCase, Repo
from in_memory_hook import PASSED, PRINCIPLE, TEST_WRITER, InMemoryHookCase


TEMP = "/" + "tmp"
PASSIVE_OBSERVED = ((None, ["passive_voice"]), [("passive_voice", "would_block")])
PATH_NOTED = (None, ["hard_coded_system_path"])
CACHE_SCRIPT = "scripts/cache.sh"
CACHE_TEST = "tests/test_cache.py"


def cache_script(name):
    return "#!/bin/sh\ncache=" + TEMP + "/" + name + "$$\nmkdir -p \"$cache\"\n"


def path_test(literal):
    return ("import os\n\n\ndef test_cache_folder():\n    \"\"\"" + PRINCIPLE + "\"\"\"\n"
            "    pid = os.getpid()\n    assert os.path.basename(" + literal + ")\n")


class PassiveBeforeAFlagAndAByPhrase(InMemoryHookCase):
    def observed(self, sentence):
        verdict = self.write(self.work / "docs/notes.md", "# Notes\n\n" + sentence + "\n")
        ledger = (self.state / "ledger" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
        rows = map(json.loads, ledger)
        outcomes = sorted({(row["rule"], row["outcome"]) for row in rows
                           if row.get("session_id") == self.session() and row.get("rule") == "passive_voice"})
        return verdict, outcomes

    def test_passive_with_a_glued_flag_and_a_by_phrase_is_reported_without_a_deny(self):
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        self.assertEqual(self.observed("The budget was cut -a lot by the board."), PASSIVE_OBSERVED)

    def test_passive_with_a_short_flag_and_a_by_phrase_is_reported_without_a_deny(self):
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        self.assertEqual(self.observed("The plan was set -x by the lead."), PASSIVE_OBSERVED)


class TempLiteralsThatLeaveATrackedPrefix(FakeRepoCase):
    projects = {prefix.strip("/"): Repo({CACHE_SCRIPT: cache_script(prefix)}) for prefix in ("abcd/", "adwprobe-")}

    def writer_write(self, prefix, literal):
        return self.write(prefix.strip("/"), CACHE_TEST, path_test(literal), agent_type=TEST_WRITER)

    def test_glob_joined_to_a_second_absolute_path_by_a_colon_keeps_its_path_finding(self):
        """A test must verify what the code does for its client, never how it does it."""
        literal = '"' + TEMP + "/abcd/*:" + "/" + "opt/secret/x" + '"'
        self.assertEqual(self.writer_write("abcd/", literal), PATH_NOTED)

    def test_glob_followed_by_a_machine_root_keeps_its_path_finding(self):
        """A test must verify what the code does for its client, never how it does it."""
        literal = '"' + TEMP + "/abcd/*/" + "private/var/x" + '"'
        self.assertEqual(self.writer_write("abcd/", literal), PATH_NOTED)

    def test_placeholder_followed_by_dot_dot_keeps_its_path_finding(self):
        """A test must verify what the code does for its client, never how it does it."""
        literal = 'f"' + TEMP + '/adwprobe-{os.getpid()}/../etc"'
        self.assertEqual(self.writer_write("adwprobe-", literal), PATH_NOTED)

    def test_placeholder_followed_by_a_plain_file_name_passes(self):
        literal = 'f"' + TEMP + '/adwprobe-{pid}/run.txt"'
        self.assertEqual(self.writer_write("adwprobe-", literal), PASSED)


if __name__ == "__main__":
    unittest.main()
