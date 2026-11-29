"""Unit tests for staging attached add-on packages and folders."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import types
from typing import Any
import unittest
import zipfile

_PKG_DIR = Path(__file__).resolve().parents[1] / "globalPlugins" / "NVDAStudio"

if "NVDAStudio" not in sys.modules:
	_pkg: Any = types.ModuleType("NVDAStudio")
	_pkg.__path__ = [str(_PKG_DIR)]
	sys.modules["NVDAStudio"] = _pkg

_spec = importlib.util.spec_from_file_location("NVDAStudio.attachments", _PKG_DIR / "attachments.py")
assert _spec is not None and _spec.loader is not None
attachments: Any = importlib.util.module_from_spec(_spec)
sys.modules["NVDAStudio.attachments"] = attachments
_spec.loader.exec_module(attachments)


class TestAttachments(unittest.TestCase):
	"""Tests for staging .nvda-addon packages and manifest.ini add-on folders."""

	def test_stage_valid_nvda_addon_package(self) -> None:
		with tempfile.TemporaryDirectory() as tmp:
			root = Path(tmp)
			pkg_path = root / "Meu Addon.nvda-addon"
			with zipfile.ZipFile(pkg_path, "w") as zf:
				zf.writestr("manifest.ini", "name = MeuAddon\n")
			ws = root / "workspace"
			attached = attachments.stage_attachment(str(pkg_path), str(ws))
			self.assertEqual(attached.kind, "package")
			self.assertEqual(attached.workspace_ref, "anexos/Meu_Addon.nvda-addon")
			self.assertTrue((ws / "anexos" / "Meu_Addon.nvda-addon").is_file())
			prompt = attachments.format_attachments_prompt([attached])
			self.assertIn('package_inspect(package="anexos/Meu_Addon.nvda-addon")', prompt)

	def test_rejects_corrupt_nvda_addon_and_unknown_files(self) -> None:
		with tempfile.TemporaryDirectory() as tmp:
			root = Path(tmp)
			bad_pkg = root / "corrupt.nvda-addon"
			bad_pkg.write_text("not a zip", encoding="utf-8")
			with self.assertRaises(ValueError):
				attachments.stage_attachment(str(bad_pkg), str(root / "ws"))

			txt = root / "notes.txt"
			txt.write_text("hello", encoding="utf-8")
			with self.assertRaises(ValueError):
				attachments.stage_attachment(str(txt), str(root / "ws"))

	def test_stage_manifest_folder(self) -> None:
		with tempfile.TemporaryDirectory() as tmp:
			root = Path(tmp)
			addon_src = root / "OrigemAddon"
			(addon_src / "globalPlugins" / "OrigemAddon").mkdir(parents=True)
			manifest = addon_src / "manifest.ini"
			manifest.write_text("name = OrigemAddon\n", encoding="utf-8")
			(addon_src / "globalPlugins" / "OrigemAddon" / "__init__.py").write_text("# code\n", encoding="utf-8")
			ws = root / "workspace"
			attached = attachments.stage_attachment(str(manifest), str(ws))
			self.assertEqual(attached.kind, "folder")
			self.assertEqual(attached.workspace_ref, "OrigemAddon")
			self.assertTrue((ws / "OrigemAddon" / "manifest.ini").is_file())
			prompt = attachments.format_attachments_prompt([attached])
			self.assertIn('addon_tree(addon="OrigemAddon")', prompt)


if __name__ == "__main__":
	unittest.main()
