from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import PurePath

try:
    from . import language_layer
    from .declaration_mask import declaration_view
    from .language_model import blanked
    from .language_policy import LanguageName
    from .language_units import grammar_test_nodes, named_test_path
    from .language_views import code_view
    from .test_units import SYNTAX_ERROR, parsed_python, rust_cfg_test_spans, table_language
except ImportError:
    import language_layer
    from declaration_mask import declaration_view
    from language_model import blanked
    from language_policy import LanguageName
    from language_units import grammar_test_nodes, named_test_path
    from language_views import code_view
    from test_units import SYNTAX_ERROR, parsed_python, rust_cfg_test_spans, table_language

PYTHON = LanguageName("Python")
RUST = LanguageName("Rust")
PYTHON_FRAMEWORKS = frozenset({"pytest", "unittest", "hypothesis", "nose", "nose2", "testtools", "doctest", "behave", "pytest_bdd"})
PYTHON_CASE_BASES = frozenset({"TestCase", "IsolatedAsyncioTestCase"})
PYTEST_SETTINGS = frozenset({"pytestmark", "collect_ignore", "collect_ignore_glob", "__test__"})
BRANCHING = (ast.If, ast.Try, ast.With, ast.AsyncWith)
PYTHON_GRAMMAR = "python"
PYTHON_STATEMENTS = r"\b(?:import|class|def|pytestmark|collect_ignore|__test__)\b"
JS_TEST_IMPORT_RE = (
    r"(?:\bfrom|\brequire\s*\(|^\s*import)\s*['\"](?:vitest|jest|@jest/globals|bun:test|node:test|mocha|chai|ava|tap|uvu"
    r"|@playwright/test|@testing-library/[\w-]+|supertest)(?:/[^'\"]*)?['\"]"
)
JS_TEST_CALL_RE = r"^\s*(?:describe|it|test|suite|context|bench)(?:(?:\.\w+)*\s*\(\s*['\"`]|(?:\.\w+)*\.each\b)"
RUST_TEST = r"#\[\s*(?:tokio\s*::\s*)?test\b"
GO_TEST = r'^import\s+(?:\w+\s+)?"testing"|^\s*(?:\w+\s+)?"testing"\s*$|^func\s+(?:Test|Benchmark|Fuzz|Example)(?![a-z])\w*\s*\('
RUBY_TEST = (
    r"^\s*require(?:_relative)?\s*\(?\s*['\"](?:rspec|minitest|test/unit|test_helper|spec_helper|rails_helper)\b"
    r"|\bRSpec\.describe\b|^\s*describe\s+\S.*\bdo\b|<\s*(?:Minitest::Test|Test::Unit::TestCase|ActiveSupport::TestCase)\b|^\s*def\s+test_"
)
JVM_TEST = (
    r"^\s*import\s+(?:static\s+)?(?:org\.junit|org\.testng|io\.kotest|kotlin\.test|org\.spockframework|org\.scalatest|munit)\b"
    r"|@(?:Test|ParameterizedTest|RepeatedTest|TestFactory)\b"
)
DOTNET_TEST = r"^\s*using\s+(?:Xunit|NUnit\.Framework|Microsoft\.VisualStudio\.TestTools)\b|\[\s*(?:Fact|Theory|Test|TestMethod|TestCase|TestFixture)\b"
PHP_TEST = r"PHPUnit\\Framework|\bextends\s+(?:\\?\w+\\)*TestCase\b|^\s*(?:it|test|describe)\s*\(\s*['\"]"
SWIFT_TEST = r"^\s*(?:@testable\s+)?import\s+(?:XCTest|Testing)\b|\bXCTestCase\b|^\s*@Test\b"
ELIXIR_TEST = r"\buse\s+ExUnit\.Case\b|^\s*test\s+\""
NATIVE_TEST = (
    r"^\s*#\s*include\s*[<\"](?:gtest/|gmock/|catch2/|catch\.hpp|doctest|boost/test/|CUnit/|check\.h|unity\.h|criterion/)"
    r"|^\s*(?:TEST|TEST_F|TEST_P|TYPED_TEST|TEST_CASE|SCENARIO)\s*\("
)
DART_TEST = r"^\s*import\s+['\"]package:(?:test|flutter_test|integration_test)/"
SHELL_TEST = r"^@test\s|^\s*(?:\.|source)\s+\S*shunit2\b"
LUA_TEST = r"^\s*(?:describe|it)\s*\(\s*['\"]"
SNAPSHOT_TEST = r"^exports\["
JS_TEST = JS_TEST_IMPORT_RE + "|" + JS_TEST_CALL_RE
PATTERNS = {
    PYTHON: PYTHON_STATEMENTS,
    RUST: RUST_TEST,
    **dict.fromkeys(map(LanguageName, ("TypeScript", "TSX", "JavaScript")), JS_TEST),
    LanguageName("Go"): GO_TEST,
    LanguageName("Ruby"): RUBY_TEST,
    LanguageName("PHP"): PHP_TEST,
    LanguageName("Swift"): SWIFT_TEST,
    LanguageName("Dart"): DART_TEST,
    **dict.fromkeys(map(LanguageName, ("Java", "Kotlin", "Scala", "Groovy")), JVM_TEST),
    LanguageName("C#"): DOTNET_TEST,
    LanguageName("Elixir"): ELIXIR_TEST,
    **dict.fromkeys(map(LanguageName, ("C", "C++")), NATIVE_TEST),
    LanguageName("Shell"): SHELL_TEST,
    LanguageName("Lua"): LUA_TEST,
    LanguageName("Jest Snapshot"): SNAPSHOT_TEST,
}
COMPILED = {language: re.compile(pattern, re.M) for language, pattern in PATTERNS.items()}
ASSERTING_CALLS = frozenset({"raises", "warns", "fail"})


def declaring_language(path: str) -> LanguageName | None:
    return table_language(COMPILED, path)


def declares_tests(path: str, text: str) -> bool:
    language = declaring_language(path)
    if language == PYTHON:
        return _python_declares(path, text)
    if language is None or not COMPILED[language].search(text):
        return False
    views = _declaration_views(path, language, text)
    if language == RUST:
        outside_cfg_blocks = (blanked(view, rust_cfg_test_spans(view)) for view in views)
        return any(COMPILED[RUST].search(view) for view in outside_cfg_blocks)
    for match in COMPILED[language].finditer(text):
        start = match.start() + len(match[0]) - len(match[0].lstrip())
        if any(view[start:start + 1].strip() for view in views):
            return True
    return False


def unread_tests(path: str, text: str) -> int:
    language = declaring_language(path)
    if language is None:
        return grammar_test_nodes(path, text)
    if language == PYTHON or not COMPILED[language].search(text):
        return 0
    if _declaration_views(path, language, text):
        return 0
    return len(COMPILED[language].findall(text))


def _declaration_views(path: str, language: LanguageName, text: str) -> tuple[str, ...]:
    lexer = declaration_view(text, PurePath(path.lower()).suffix)
    if language_layer.grammar_name(language) is None:
        return (lexer,)
    layer = language_layer.layer_for(path, language, text)
    if layer.errors:
        language_layer.log_reduced_precision(path, layer.language, SYNTAX_ERROR)
        return ()
    if not layer.precise:
        return () if layer.reason == language_layer.PARSER_FAILED else (lexer,)
    return (code_view(text, layer),)


def _python_declares(path: str, text: str) -> bool:
    if not COMPILED[PYTHON].search(text):
        return False
    parsed = parsed_python(text)
    if parsed.tree is None:
        language_layer.log_reduced_precision(path, PYTHON_GRAMMAR, parsed.gap)
        return False
    named = named_test_path(path)
    return any(_python_test_node(node, named=named) for node in _module_statements(parsed.tree.body))


def _module_statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    for node in body:
        yield node
        if isinstance(node, BRANCHING):
            yield from _module_statements(_branches(node))


def _branches(node: ast.stmt) -> list[ast.stmt]:
    nested = [*getattr(node, "body", []), *getattr(node, "orelse", []), *getattr(node, "finalbody", [])]
    return nested + [statement for handler in getattr(node, "handlers", []) for statement in handler.body]


def _python_test_node(node: ast.AST, *, named: bool) -> bool:
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return any(root in PYTHON_FRAMEWORKS for root in _imported_roots(node)) or _star_import(node)
    if isinstance(node, ast.ClassDef):
        bases = {_base_name(base) for base in node.bases}
        nested = any(_python_test_node(inner, named=named) for inner in node.body)
        return node.name.startswith("Test") or bool(bases & PYTHON_CASE_BASES) or nested
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        test_function = node.name.startswith("test_") and (named or _asserts(node))
        return node.name.startswith("pytest_") or _fixture(node) or test_function
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return any(getattr(target, "id", "") in PYTEST_SETTINGS for target in targets)
    return False


def _star_import(node: ast.Import | ast.ImportFrom) -> bool:
    return any(alias.name == "*" for alias in node.names)


def _imported_roots(node: ast.Import | ast.ImportFrom) -> list[str]:
    if isinstance(node, ast.ImportFrom):
        return [(node.module or "").split(".")[0]]
    return [alias.name.split(".")[0] for alias in node.names]


def _base_name(base: ast.expr) -> str:
    return base.attr if isinstance(base, ast.Attribute) else getattr(base, "id", "")


def _fixture(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any("fixture" in ast.unparse(decorator) for decorator in node.decorator_list)


def _asserts(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(isinstance(inner, ast.Assert) or _assert_call(inner) for inner in ast.walk(node))


def _assert_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
    return name.startswith("assert") or name in ASSERTING_CALLS
