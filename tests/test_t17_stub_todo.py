import unittest

from t17_home import DENY, LIBRARY_NEEDED, LIBRARY_READY, VAGUE_TODO, WELL_FORMED_TODO, source, verdict


ALLOWED = (0, None, ())


def python_stub(marker, raised="raise NotImplementedError"):
    return source("def export(rows):", "    # " + marker, "    " + raised)


class PythonStubCarriesTodo(unittest.TestCase):
    def test_stub_raising_not_implemented_with_a_well_formed_todo_is_allowed(self):
        self.assertEqual(verdict(self, "src/mod.py", python_stub(WELL_FORMED_TODO)), ALLOWED)

    def test_method_stub_raising_not_implemented_with_an_argument_is_allowed(self):
        content = source(
            "class Report:",
            "    def export(self, rows):",
            "        # " + WELL_FORMED_TODO,
            '        raise NotImplementedError("later")',
        )
        self.assertEqual(verdict(self, "src/mod.py", content), ALLOWED)

    def test_well_formed_todo_on_the_line_above_a_stub_is_allowed(self):
        content = source("# " + WELL_FORMED_TODO, "def export(rows):", "    raise NotImplementedError")
        self.assertEqual(verdict(self, "src/mod.py", content), ALLOWED)

    def test_stub_with_a_vague_todo_gets_an_observe_row_and_no_deny(self):
        """Observable behavior is an operation or a state that helps a client reach one of its goals."""
        self.assertEqual(verdict(self, "src/mod.py", python_stub(VAGUE_TODO)), (0, None, (("deferred_work_comment", 2),)))

    def test_well_formed_todo_in_a_function_that_returns_is_allowed(self):
        """The test fails when a real bug enters the code it exercises."""
        content = python_stub(WELL_FORMED_TODO, raised="return rows")
        self.assertEqual(verdict(self, "src/mod.py", content), ALLOWED)


class BraceStubCarriesTodo(unittest.TestCase):
    def test_javascript_stub_throwing_not_implemented_with_a_well_formed_todo_is_allowed(self):
        content = source("function exportRows() {", "  // " + WELL_FORMED_TODO, '  throw new Error("not implemented");', "}")
        self.assertEqual(verdict(self, "src/mod.js", content), ALLOWED)


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class LayerStubCarriesTodo(unittest.TestCase):
    def test_java_stub_throwing_unsupported_operation_with_a_well_formed_todo_is_allowed(self):
        content = source(
            "class Report {",
            "    void export() {",
            "        // " + WELL_FORMED_TODO,
            '        throw new UnsupportedOperationException("not implemented");',
            "    }",
            "}",
        )
        self.assertEqual(verdict(self, "src/Report.java", content, exact=True), ALLOWED)


if __name__ == "__main__":
    unittest.main()
