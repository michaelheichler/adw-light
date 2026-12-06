import os
import unittest
from pathlib import Path
from unittest import mock

from in_memory_hook import InMemoryHookCase
from lib.scanner import scan_all
from t19_language_home import LIBRARY_NEEDED, LIBRARY_READY

COMMENT_FAMILY = "comment"
APT_LISTS_GLOB = "/" + "/".join(("var", "lib", "apt", "lists", "*"))
DOCKERFILE_HEAD = (
    "FROM debian:trixie",
    "RUN apt-get update && rm -rf " + APT_LISTS_GLOB,
    "WORKDIR /app",
    "RUN apt-get install -y tpm2-tools",
)
RESTATING_COMMENT = "# copy the app files"
COPY_LINE = "COPY . ."
MAKEFILE_LINES = ("clean:", "\trm -rf build/*", "\techo done", "\tcp a b")
C_BLOCK_LINES = (
    "int main(void) {",
    "    /*",
    "     * Now we loop over all of the items here and then",
    "     * we add each one of them to the running total value.",
    "     */",
    "    int total = 0;",
    "    return total;",
    "}",
)
LINKED_COPY_HEAD = (
    "FROM debian:bookworm",
    "RUN rm -rf " + APT_LISTS_GLOB,
    "COPY --link . /app",
    "RUN echo done",
)
HTML_COMMENT = "<!-- This renders the heading -->"
PHP_PAGE_LINES = (HTML_COMMENT, "<?php echo 1; ?>")
PHP_SCRIPT_BLOCK_OPENER = "/* this loops over"
PHP_SCRIPT_LINES = (
    "<?php echo 1; ?>",
    "<script>",
    PHP_SCRIPT_BLOCK_OPENER,
    "   the items now */",
    "let a = 1;",
    "</script>",
)
UNCLOSED_HTML_COMMENT = "<!-- This renders the heading"
PHP_UNCLOSED_LINES = ("<?php echo 1; ?>", UNCLOSED_HTML_COMMENT)
BLOCK_OPENER_LINE = "/* this function returns"
RUST_CLOSED_BLOCK_LINES = (
    "fn main() {}",
    BLOCK_OPENER_LINE,
    "   the value now */",
    "fn helper() {}",
)
RUST_UNCLOSED_BLOCK_LINES = ("fn main() {}", BLOCK_OPENER_LINE, "   the value now")
SWIFT_UNCLOSED_BLOCK_LINES = ("let a = 1", BLOCK_OPENER_LINE, "   the value now")
MAKEFILE_LAST_LINE_GLOB_LINES = ("clean:", "\trm -rf build/* dist")
DOCKERFILE_LAST_LINE_GLOB_LINES = ("FROM x", "RUN rm -rf cache/* && echo done")
MAKEFILE_GLOB_IN_COMMENT_LINES = (
    "# Cleanup uses build/* because generated names vary.",
    "clean:",
    "\trm -rf build",
)


def source(lines: tuple[str, ...]) -> str:
    return "\n".join(lines) + "\n"


def comment_rule_lines(path: str, text: str) -> tuple[tuple[str, int], ...]:
    return tuple(
        (row["rule"], row["line"])
        for row in scan_all(path, text)
        if row["family"] == COMMENT_FAMILY
    )


def comment_rules(path: str, text: str) -> set[str]:
    return {rule for rule, _ in comment_rule_lines(path, text)}


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class BlockOpenerInPlainCodeTests(InMemoryHookCase):
    home: Path
    language = True

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        environment = mock.patch.dict(os.environ, {"HOME": str(cls.home)})
        environment.start()
        cls.addClassCleanup(environment.stop)

    def test_glob_star_in_dockerfile_and_makefile_code_gives_no_comment_finding(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        dockerfile = source(DOCKERFILE_HEAD + (COPY_LINE,))
        makefile = source(MAKEFILE_LINES)

        findings = (
            comment_rule_lines("Dockerfile", dockerfile),
            comment_rule_lines("Makefile", makefile),
        )

        self.assertEqual(((), ()), findings)

    def test_restating_comment_after_a_glob_line_still_gives_what_comment(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        lines = DOCKERFILE_HEAD + (RESTATING_COMMENT, COPY_LINE)
        comment_line = lines.index(RESTATING_COMMENT) + 1

        findings = comment_rule_lines("Dockerfile", source(lines))

        self.assertIn(("what_comment", comment_line), findings)

    def test_real_multi_line_c_block_comment_still_gives_prose_comment_block(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        rules = comment_rules("src/main.c", source(C_BLOCK_LINES))

        self.assertIn("prose_comment_block", rules)

    def test_unclosed_glob_inside_a_makefile_comment_leaves_later_code_alone(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        findings = comment_rule_lines("Makefile", source(MAKEFILE_GLOB_IN_COMMENT_LINES))

        self.assertEqual((), findings)

    def test_glob_before_a_dockerfile_parse_error_gives_no_comment_finding(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        findings = comment_rule_lines("Dockerfile", source(LINKED_COPY_HEAD))

        self.assertEqual((), findings)

    def test_restating_comment_in_a_dockerfile_with_a_parse_error_still_gives_what_comment(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        lines = LINKED_COPY_HEAD + (RESTATING_COMMENT, COPY_LINE)
        comment_line = lines.index(RESTATING_COMMENT) + 1

        findings = comment_rule_lines("Dockerfile", source(lines))

        self.assertIn(("what_comment", comment_line), findings)

    def test_html_comment_outside_php_tags_still_gives_what_comment(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        comment_line = PHP_PAGE_LINES.index(HTML_COMMENT) + 1

        findings = comment_rule_lines("page.php", source(PHP_PAGE_LINES))

        self.assertIn(("what_comment", comment_line), findings)

    def test_block_comment_in_a_php_template_script_still_gives_prose_comment_block(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        block_line = PHP_SCRIPT_LINES.index(PHP_SCRIPT_BLOCK_OPENER) + 1

        findings = comment_rule_lines("tpl.php", source(PHP_SCRIPT_LINES))

        self.assertIn(("prose_comment_block", block_line), findings)

    def test_unclosed_html_comment_at_the_end_of_a_php_page_still_gives_both_findings(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        comment_line = PHP_UNCLOSED_LINES.index(UNCLOSED_HTML_COMMENT) + 1

        findings = set(comment_rule_lines("page.php", source(PHP_UNCLOSED_LINES)))

        self.assertLessEqual(
            {("prose_comment_block", comment_line), ("what_comment", comment_line)},
            findings,
        )

    def test_closed_rust_block_comment_still_gives_prose_comment_block(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        block_line = RUST_CLOSED_BLOCK_LINES.index(BLOCK_OPENER_LINE) + 1

        findings = comment_rule_lines("a.rs", source(RUST_CLOSED_BLOCK_LINES))

        self.assertIn(("prose_comment_block", block_line), findings)

    def test_block_comment_left_open_at_the_end_of_rust_and_swift_still_gives_prose_comment_block(self) -> None:
        """The test fails when a real bug enters the code it exercises."""
        expected = ("prose_comment_block", RUST_UNCLOSED_BLOCK_LINES.index(BLOCK_OPENER_LINE) + 1)

        findings = (
            expected in comment_rule_lines("a.rs", source(RUST_UNCLOSED_BLOCK_LINES)),
            expected in comment_rule_lines("a.swift", source(SWIFT_UNCLOSED_BLOCK_LINES)),
        )

        self.assertEqual((True, True), findings)

    def test_glob_on_the_last_line_gives_no_comment_finding(self) -> None:
        """A test must verify what the code does for its client, never how it does it."""
        findings = (
            comment_rule_lines("Makefile", source(MAKEFILE_LAST_LINE_GLOB_LINES)),
            comment_rule_lines("Dockerfile", source(DOCKERFILE_LAST_LINE_GLOB_LINES)),
        )

        self.assertEqual(((), ()), findings)


if __name__ == "__main__":
    unittest.main()
