"""Unit tests verifying 100% pt_BR gettext catalog coverage for NVDAStudio."""

from __future__ import annotations

import ast
import gettext
import importlib.util
from pathlib import Path
import sys
import types
from typing import Any
import unittest

_ROOT = Path(__file__).resolve().parents[1]
_PKG_DIR = _ROOT / "globalPlugins" / "NVDAStudio"
_MO_PATH = _ROOT / "locale" / "pt_BR" / "LC_MESSAGES" / "nvda.mo"

if "NVDAStudio" not in sys.modules:
	_pkg: Any = types.ModuleType("NVDAStudio")
	_pkg.__path__ = [str(_PKG_DIR)]
	sys.modules["NVDAStudio"] = _pkg

_err_spec = importlib.util.spec_from_file_location("NVDAStudio.error_messages", _PKG_DIR / "error_messages.py")
assert _err_spec is not None and _err_spec.loader is not None
error_messages: Any = importlib.util.module_from_spec(_err_spec)
sys.modules["NVDAStudio.error_messages"] = error_messages
_err_spec.loader.exec_module(error_messages)


def _load_pt_br_translations() -> gettext.GNUTranslations:
	if not _MO_PATH.is_file():
		raise unittest.SkipTest("nvda.mo is not mounted in the Python-only sandbox")
	with open(_MO_PATH, "rb") as fh:
		return gettext.GNUTranslations(fh)


class TestTranslations(unittest.TestCase):
	"""Ensures all UI and error strings exist in the compiled pt_BR .mo catalog."""

	def test_all_ui_strings_are_translated_in_mo(self) -> None:
		trans = _load_pt_br_translations()
		missing: list[str] = []
		for fname in ("__init__.py", "dialogs.py", "cli_manager.py"):
			tree = ast.parse((_PKG_DIR / fname).read_text(encoding="utf-8"))
			for node in ast.walk(tree):
				if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_":
					if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
						msgid = node.args[0].value
						translated = trans._catalog.get(msgid)  # type: ignore[attr-defined]
						if not isinstance(translated, str) or not translated.strip():
							missing.append(f"{fname}:{node.lineno}: {msgid!r}")
		self.assertEqual(missing, [], f"Missing pt_BR translations: {missing}")

	def test_all_error_templates_are_translated_in_mo(self) -> None:
		trans = _load_pt_br_translations()
		missing: list[str] = []
		tree = ast.parse((_PKG_DIR / "error_messages.py").read_text(encoding="utf-8"))
		for node in ast.walk(tree):
			if isinstance(node, ast.Assign):
				for target in node.targets:
					if isinstance(target, ast.Name) and target.id == "_EMPTY_FALLBACKS" and isinstance(node.value, ast.Dict):
						for val in node.value.values:
							if isinstance(val, ast.Constant) and isinstance(val.value, str):
								translated = trans._catalog.get(val.value)  # type: ignore[attr-defined]
								if not isinstance(translated, str) or not translated.strip():
									missing.append(f"_EMPTY_FALLBACKS: {val.value!r}")
			if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("tr", "translate", "N_"):
				if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
					msgid = node.args[0].value
					translated = trans._catalog.get(msgid)  # type: ignore[attr-defined]
					if not isinstance(translated, str) or not translated.strip():
						missing.append(f"error_messages.py:{node.lineno}: {msgid!r}")
		self.assertEqual(missing, [], f"Missing pt_BR error translations: {missing}")

	def test_format_error_renders_pt_br_via_mo_catalog(self) -> None:
		trans = _load_pt_br_translations()
		msg = error_messages.format_error("401 Unauthorized: token expired", translate=trans.gettext)
		self.assertIn("autenticação do Claude", msg)
		self.assertIn("Conectar conta", msg)


if __name__ == "__main__":
	unittest.main()
