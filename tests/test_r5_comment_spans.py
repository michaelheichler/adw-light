import os
import sys
import unittest
from importlib import import_module
from pathlib import Path
from unittest import mock

from in_memory_hook import InMemoryHookCase
from t19_language_home import LIBRARY_NEEDED, LIBRARY_READY

SCRIPT_COMMENT = "// Now we loop over all items here"
SCRIPT_SOURCE = "<script>\n" + SCRIPT_COMMENT + "\n</script>\n"


def coordinates(spans):
    return tuple(
        (span.start_line, span.start_column, span.end_line, span.end_column)
        for span in spans
    )


def spans_for(case, language_name, text):
    with mock.patch.dict(os.environ, {"HOME": str(case.home)}, clear=False):
        return import_module("lib.grammar_spans").comment_spans(language_name, text)


def spans_for_languages(case, sources):
    return tuple(
        spans_for(case, language_name, text) for language_name, text in sources
    )


class LinguistSuffixImportRegression(unittest.TestCase):
    def test_declaration_mask_and_machine_paths_import_without_suffix_table_builds(self):
        """A test must verify what the code does for its client, never how it does it."""
        language_index = import_module("lib.language_index")
        load_calls = []

        def fake_load_index(path):
            load_calls.append(path)
            return language_index.LanguageIndex(available=True)

        with mock.patch.object(language_index, "load_index", fake_load_index), mock.patch.dict(sys.modules):
            sys.modules.pop("lib.declaration_mask", None)
            sys.modules.pop("lib.machine_paths", None)
            tuple(
                import_module(module_name)
                for module_name in ("lib.declaration_mask", "lib.machine_paths")
            )

        self.assertEqual([], load_calls)


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class GrammarCommentSpans(InMemoryHookCase):
    language = True

    def test_spans_come_from_the_highlights_query_or_the_node_name(self):
        """A test must verify what the code does for its client, never how it does it."""
        rust, jq = spans_for_languages(
            self,
            (
                ("Rust", "// first\nfn main() {}\n/* second */\n"),
                ("jq", ". # note\n"),
            ),
        )

        self.assertEqual(
            (coordinates(rust.comments), coordinates(jq.comments)),
            (
                ((0, 0, 0, 8), (2, 0, 2, 12)),
                ((0, 2, 0, 8),),
            ),
        )

    def test_spans_are_sorted_and_in_character_columns(self):
        """A test must verify what the code does for its client, never how it does it."""
        source = "let café = 1; // first\n// second\n"

        spans = spans_for(self, "Rust", source)

        self.assertEqual(
            coordinates(spans.comments),
            ((0, 14, 0, 22), (1, 0, 1, 9)),
        )

    def test_sql_block_comment_and_xml_comment_each_give_a_span(self):
        """A test must verify what the code does for its client, never how it does it."""
        sql, xml = spans_for_languages(
            self,
            (("SQL", "select 1 /* note */;\n"), ("XML", "<!-- note -->\n")),
        )

        self.assertEqual(
            (coordinates(sql.comments), coordinates(xml.comments)),
            (((0, 9, 0, 19),), ((0, 0, 0, 13),)),
        )

    def test_bash_shebang_is_a_directive(self):
        """A test must verify what the code does for its client, never how it does it."""
        interpreter = str(Path("/", "usr", "bin", "env"))
        source = "#!" + interpreter + " bash\n# note\n"

        spans = spans_for(self, "Shell", source)

        self.assertEqual(
            (coordinates(spans.comments), coordinates(spans.directives)),
            (((1, 0, 1, 6),), ((0, 0, 0, 19),)),
        )

    def test_language_layer_holds_no_suffix_keyed_grammar_map(self):
        """A test must verify what the code does for its client, never how it does it."""
        language_of = import_module("lib.language_layer").language_of

        languages = tuple(language_of(path) for path in ("main.rs", "query.jq"))

        self.assertEqual(("Rust", "jq"), languages)


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class ScriptBodyLayers(InMemoryHookCase):
    language = True

    def test_script_bodies_in_html_vue_and_svelte_get_their_own_layer(self):
        """A test must verify what the code does for its client, never how it does it."""
        html, vue, svelte = spans_for_languages(
            self,
            (
                ("HTML", SCRIPT_SOURCE),
                ("Vue", SCRIPT_SOURCE),
                ("Svelte", SCRIPT_SOURCE),
            ),
        )

        self.assertEqual(
            (
                coordinates(html.comments),
                coordinates(vue.comments),
                coordinates(svelte.comments),
            ),
            (
                ((1, 0, 1, 34),),
                ((1, 0, 1, 34),),
                ((1, 0, 1, 34),),
            ),
        )


if __name__ == "__main__":
    unittest.main()
