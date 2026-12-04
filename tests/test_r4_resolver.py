import json
import sys
import unittest
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "engine"))

language_index = import_module("lib.language_index")
UNKNOWN = language_index.UNKNOWN
load_index = language_index.load_index
resolve = language_index.resolve


class LanguageResolverTests(unittest.TestCase):
    workspace: TemporaryDirectory[str]
    cached_index: Path
    damaged_index: Path
    empty_index: Path
    missing_index: Path

    @classmethod
    def setUpClass(cls):
        cls.workspace = TemporaryDirectory()
        cls.cached_index = Path(cls.workspace.name) / "cached.json"
        cls.cached_index.write_text(
            json.dumps(
                {
                    "header": {
                        "linguist_commit": "fixture-commit",
                        "inputs": {
                            "languages.yml": "fixture-languages-hash",
                            "heuristics.yml": "fixture-heuristics-hash",
                        },
                    },
                    "extensions": {".md": [{"language": "Markdown", "type": "prose"}]},
                    "filenames": {},
                    "interpreters": {},
                    "defaults": {".md": "Markdown"},
                    "grammars": {"Markdown": "markdown"},
                }
            ),
            encoding="utf-8",
        )
        cls.damaged_index = Path(cls.workspace.name) / "damaged.json"
        cls.damaged_index.write_text("{", encoding="utf-8")
        cls.empty_index = Path(cls.workspace.name) / "empty.json"
        cls.empty_index.write_text("", encoding="utf-8")
        cls.missing_index = Path(cls.workspace.name) / "missing.json"

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def test_resolver_checks_override_filename_shebang_then_longest_extension(self):
        """Feed input, check the return value."""
        interpreter = str(Path("/", "usr", "bin", "python3"))
        first_line = "#!" + interpreter

        overridden = resolve(
            "README.md",
            first_line=first_line,
            overrides={"README.md": "code"},
        )
        glob_overridden = resolve(
            "page.tmpl",
            first_line=first_line,
            overrides={"*.tmpl": "code"},
        )
        filename = resolve("LICENSE", first_line=first_line)
        shebang = resolve("script.md", first_line=first_line)
        extension = resolve("guide.rst.txt")

        self.assertEqual(
            (
                (overridden.kind, overridden.certain),
                (glob_overridden.kind, glob_overridden.certain),
                (filename.language, filename.kind, filename.certain),
                (shebang.language, shebang.kind, shebang.certain),
                (extension.language, extension.kind, extension.certain),
            ),
            (
                ("code", True),
                ("code", True),
                ("Text", "prose", True),
                ("Python", "code", True),
                ("reStructuredText", "prose", True),
            ),
        )

    def test_shebang_drops_the_version_suffix_and_skips_env_options(self):
        """Feed input, check the return value."""
        direct = "#!" + str(Path("/", "usr", "bin", "python3.11"))
        through_env = "#!" + str(Path("/", "usr", "bin", "env")) + " -S python3 -u"

        direct_resolution = resolve("tool", first_line=direct)
        env_resolution = resolve("tool", first_line=through_env)

        self.assertEqual(
            (
                (direct_resolution.language, direct_resolution.kind),
                (env_resolution.language, env_resolution.kind),
            ),
            (("Python", "code"), ("Python", "code")),
        )

    def test_env_option_operand_is_not_mistaken_for_the_interpreter(self):
        """A test must verify what the code does for its client, never how it does it."""
        first_line = "#!" + str(Path("/", "usr", "bin", "env")) + " -u PYTHONPATH python3"

        resolution = resolve("tool", first_line=first_line)

        self.assertEqual(
            (resolution.language, resolution.kind, resolution.certain),
            ("Python", "code", True),
        )

    def test_table_of_names_gives_the_linguist_language_and_kind(self):
        """Prefer output based tests."""
        with self.subTest(name="README.md"):
            resolution = resolve("README.md")
            self.assertEqual(
                (resolution.language, resolution.kind, resolution.certain),
                ("Markdown", "prose", True),
            )
        with self.subTest(name="notes.txt"):
            resolution = resolve("notes.txt")
            self.assertEqual(
                (resolution.language, resolution.kind, resolution.certain),
                ("Text", "prose", True),
            )
        with self.subTest(name="a.rst.txt"):
            resolution = resolve("a.rst.txt")
            self.assertEqual(
                (resolution.language, resolution.kind, resolution.certain),
                ("reStructuredText", "prose", True),
            )
        with self.subTest(name="x.jq"):
            resolution = resolve("x.jq")
            self.assertEqual(
                (resolution.language, resolution.kind, resolution.certain),
                ("jq", "code", True),
            )
        with self.subTest(name="LICENSE"):
            resolution = resolve("LICENSE")
            self.assertEqual(
                (resolution.language, resolution.kind, resolution.certain),
                ("Text", "prose", True),
            )

    def test_conflicting_extensions_without_a_default_are_unknown(self):
        """Feed input, check the return value."""
        resolutions = tuple(
            resolve("x" + suffix) for suffix in (".asc", ".ncl", ".scd", ".nb")
        )

        self.assertEqual(
            tuple((resolution.kind, resolution.certain) for resolution in resolutions),
            ((UNKNOWN, False),) * len(resolutions),
        )

    def test_code_and_mixed_candidates_without_a_default_resolve_as_code(self):
        """Feed input, check the return value."""
        resolution = resolve("x.rs")

        self.assertEqual((resolution.kind, resolution.certain), ("code", True))

    def test_index_file_is_read_at_most_once_per_process(self):
        """A test must verify what the code does for its client, never how it does it."""
        first = load_index(self.cached_index)
        self.cached_index.write_text("{", encoding="utf-8")

        second = load_index(self.cached_index)

        self.assertEqual((first.available, second.available), (True, True))

    def test_missing_empty_or_damaged_index_gives_one_note_and_no_crash(self):
        """A test must verify what the code does for its client, never how it does it."""
        missing = load_index(self.missing_index)
        empty = load_index(self.empty_index)
        damaged = load_index(self.damaged_index)
        unavailable_resolution = resolve("guide.md", index=empty)

        self.assertEqual(
            (
                (missing.available, len(missing.notes)),
                (empty.available, len(empty.notes)),
                (damaged.available, len(damaged.notes)),
                (unavailable_resolution.kind, unavailable_resolution.certain),
            ),
            ((False, 1), (False, 1), (False, 1), (UNKNOWN, False)),
        )

    def test_policy_table_makes_the_eight_markup_languages_mixed_and_notebooks_observe_only(
        self,
    ):
        """Use a parameterized test for several inputs."""
        paths = (
            "page.html",
            "page.vue",
            "page.svelte",
            "page.xml",
            "page.svg",
            "page.tex",
            "page.mdx",
            "page.typ",
            "notebook.ipynb",
        )

        observed = tuple(
            (resolution.language, resolution.kind, resolution.certain)
            for resolution in (resolve(path) for path in paths)
        )

        self.assertEqual(
            observed,
            (
                ("HTML", "mixed", True),
                ("Vue", "mixed", True),
                ("Svelte", "mixed", True),
                ("XML", "mixed", True),
                ("SVG", "mixed", True),
                ("TeX", "mixed", True),
                ("MDX", "mixed", True),
                ("Typst", "mixed", True),
                ("Jupyter Notebook", "observe", True),
            ),
        )

    def test_suffixes_linguist_lacks_resolve_through_the_policy_table(self):
        """Prefer output based tests."""
        paths = tuple(
            "document" + suffix
            for suffix in (".mdc", ".text", ".log", ".out", ".conf", ".lock", ".map")
        )

        observed = tuple(
            (resolution.kind, resolution.certain)
            for resolution in (resolve(path) for path in paths)
        )

        self.assertEqual(
            observed,
            (
                ("prose", True),
                ("prose", True),
                ("observe", True),
                ("observe", True),
                ("code", True),
                ("code", True),
                ("code", True),
            ),
        )


if __name__ == "__main__":
    unittest.main()
