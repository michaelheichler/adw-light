import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from in_memory_hook import LIBRARY_NEEDED, LIBRARY_READY, language_home

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "engine"))

from lib import config_roots, language_index, language_layer, linguist_update
from t19_language_home import BUNDLE, GRAMMARS

CHECKED_AT = 1_800_000_000.0
ONE_DAY = 24 * 60 * 60
GRAMMAR_NAMES = frozenset({"go", "python"})
GO_SOURCE = "package main\n"


def module_folder(case_class):
    workspace = TemporaryDirectory()
    case_class.addClassCleanup(workspace.cleanup)
    return Path(workspace.name).resolve()


def linguist_cache(home):
    return config_roots.cache_root(home) / language_index.LINGUIST_CACHE_DIR


def staged(home, text):
    cache = linguist_cache(home)
    cache.mkdir(parents=True)
    (cache / language_index.STAGED_INDEX_NAME).write_text(text, encoding="utf-8")
    return cache


def active_index(home):
    with mock.patch.dict(os.environ, {"HOME": str(home)}):
        return language_index.active_index_path()


class UnreachableServer:
    def __init__(self, host, timeout):
        self.host = host

    def request(self, method, path, headers):
        raise ConnectionRefusedError(self.host)

    def close(self):
        return None


class DailyLinguistCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = module_folder(cls)

    def stamp(self):
        return linguist_update.stamp_path(self.root / self._testMethodName)

    def test_a_cache_without_a_stamp_is_due_for_a_check(self):
        """Feed input, check the return value."""
        self.assertTrue(linguist_update.update_due(self.stamp(), CHECKED_AT))

    def test_a_check_marked_an_hour_ago_is_not_due_again(self):
        """The test fails when a real bug enters the code it exercises."""
        stamp = self.stamp()
        linguist_update.try_mark_checked(stamp, CHECKED_AT)
        self.assertFalse(linguist_update.update_due(stamp, CHECKED_AT + 60 * 60))

    def test_a_check_marked_a_day_ago_is_due_again(self):
        """The test fails when a real bug enters the code it exercises."""
        stamp = self.stamp()
        linguist_update.try_mark_checked(stamp, CHECKED_AT)
        self.assertTrue(linguist_update.update_due(stamp, CHECKED_AT + ONE_DAY))


class StagedIndexPromotion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = module_folder(cls)

    def home(self):
        return self.root / self._testMethodName

    def test_a_damaged_staged_index_is_discarded_and_the_shipped_index_stays_active(self):
        """Act, then check the state of the system under test or its collaborators through the public API."""
        home = self.home()
        cache = staged(home, '{"header": ')
        promoted = language_index.promote_staged_index(cache)
        self.assertEqual((promoted, (cache / language_index.STAGED_INDEX_NAME).exists(), active_index(home)),
                         (False, False, language_index.SHIPPED_INDEX_PATH))

    def test_a_valid_staged_index_is_promoted_and_becomes_the_active_index(self):
        """Act, then check the state of the system under test or its collaborators through the public API."""
        home = self.home()
        cache = staged(home, language_index.SHIPPED_INDEX_PATH.read_text(encoding="utf-8"))
        promoted = language_index.promote_staged_index(cache)
        self.assertEqual((promoted, active_index(home)), (True, cache / language_index.ACTIVE_INDEX_NAME))


class LinguistRefreshWithoutNetwork(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = module_folder(cls)

    def test_an_unreachable_release_server_stages_no_index(self):
        """Mock an interface you own that wraps an unmanaged dependency."""
        cache = self.root / "linguist"
        with mock.patch.object(linguist_update, "HTTPSConnection", UnreachableServer), \
                self.assertRaises(linguist_update.LinguistUpdateError):
            linguist_update.try_refresh_index(cache, GRAMMAR_NAMES)
        self.assertFalse((cache / language_index.STAGED_INDEX_NAME).exists())


@unittest.skipUnless(LIBRARY_READY, LIBRARY_NEEDED)
class ParserPinGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = module_folder(cls)
        cls.shipped_pins = language_layer.pins()

    def requirements(self, extra):
        lines = [f"{name}=={version}" for name, version in {**self.shipped_pins, **extra}.items()]
        path = self.root / self._testMethodName / "requirements.txt"
        path.parent.mkdir()
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def go_layer(self, requirements):
        grammars = self.root / self._testMethodName / "grammars"
        grammars.mkdir()
        (grammars / BUNDLE).symlink_to(GRAMMARS / BUNDLE, target_is_directory=True)
        with mock.patch.dict(os.environ, {"HOME": str(language_home())}), \
                mock.patch.object(language_layer, "REQUIREMENTS", requirements):
            layer = language_layer.parse("Go", GO_SOURCE, grammars)
        return layer.precise, layer.reason

    def test_an_extra_pin_outside_the_parser_packages_keeps_the_grammar_layer(self):
        """The test fails when a real bug enters the code it exercises."""
        requirements = self.requirements({"PyYAML": "0.0.1"})
        self.assertEqual(self.go_layer(requirements), (True, ""))

    def test_a_wrong_tree_sitter_pin_turns_the_grammar_layer_off(self):
        """The test fails when a real bug enters the code it exercises."""
        requirements = self.requirements({"tree-sitter": "0.0.1"})
        self.assertEqual(self.go_layer(requirements), (False, language_layer.VERSION_MISMATCH))


if __name__ == "__main__":
    unittest.main()
