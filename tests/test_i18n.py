import ast
import os
import unittest

import i18n

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CONVERTED_FILES = [
    "main.py", "join_pack.py", "settings_page.py", "launch_flow.py", "profile_dialogs.py",
    "server_widget.py", "server_pages.py", "server_console.py", "server_lifecycle.py",
    "server_content.py", "installed_mods.py", "ui_components.py", "content_browser.py",
    "card_widget.py", "server_downloader.py", "engine_installer.py", "auth_window.py",
    "crash_analyzer.py", "mod_manager.py", "runtime_provisioner.py", "app_updater.py",
    "backup_manager.py", "prism_meta_provider.py", "java_provisioner.py", "vanilla_thread.py",
    "theme_manager.py", "server_thread.py",
]


def _is_str(n):
    return isinstance(n, ast.JoinedStr) or (isinstance(n, ast.Constant) and isinstance(n.value, str))


def _is_lang_test(t):
    if isinstance(t, ast.Name):
        return t.id in ("en", "is_en")
    if isinstance(t, ast.Attribute):
        return t.attr in ("en", "is_en")
    if isinstance(t, ast.UnaryOp) and isinstance(t.op, ast.Not):
        return _is_lang_test(t.operand)
    if isinstance(t, ast.Compare) and len(t.comparators) == 1:
        c = t.comparators[0]
        return isinstance(c, ast.Constant) and c.value in ("en", "tr")
    return False


class TestI18n(unittest.TestCase):
    def tearDown(self):
        i18n.set_language("tr")

    def test_tx_explicit_lang(self):
        self.assertEqual(i18n.tx("A", "B", "en"), "A")
        self.assertEqual(i18n.tx("A", "B", "tr"), "B")

    def test_tx_global(self):
        i18n.set_language("en")
        self.assertEqual(i18n.tx("A", "B"), "A")
        i18n.set_language("tr")
        self.assertEqual(i18n.tx("A", "B"), "B")

    def test_unknown_lang_is_turkish(self):
        i18n.set_language("de")
        self.assertEqual(i18n.current(), "tr")
        self.assertEqual(i18n.tx("A", "B", "de"), "B")

    def test_explicit_lang_beats_global(self):
        i18n.set_language("en")
        self.assertEqual(i18n.tx("A", "B", "tr"), "B")

    def test_main_sets_language_before_init_ui(self):
        with open(os.path.join(ROOT, "main.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertLess(src.index("i18n.set_language(self.settings"), src.index("self.init_ui()"))

    def test_no_inline_bilingual_ternaries(self):
        for name in CONVERTED_FILES:
            with open(os.path.join(ROOT, name), encoding="utf-8") as f:
                tree = ast.parse(f.read())
            left = [n.lineno for n in ast.walk(tree)
                    if isinstance(n, ast.IfExp) and _is_str(n.body) and _is_str(n.orelse)
                    and _is_lang_test(n.test)]
            self.assertEqual(left, [], f"{name}: inline bilingual ternary at lines {left}")


if __name__ == "__main__":
    unittest.main()
