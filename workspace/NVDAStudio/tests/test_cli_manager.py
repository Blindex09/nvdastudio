"""Unit tests for CLI discovery, auth status parsing, and MCP runtime check."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import types
from typing import Any
import unittest
from unittest.mock import patch

_PKG_DIR = Path(__file__).resolve().parents[1] / "globalPlugins" / "NVDAStudio"

if "NVDAStudio" not in sys.modules:
	_pkg: Any = types.ModuleType("NVDAStudio")
	_pkg.__path__ = [str(_PKG_DIR)]
	sys.modules["NVDAStudio"] = _pkg

_spec = importlib.util.spec_from_file_location("NVDAStudio.cli_manager", _PKG_DIR / "cli_manager.py")
assert _spec is not None and _spec.loader is not None
cli_manager: Any = importlib.util.module_from_spec(_spec)
sys.modules["NVDAStudio.cli_manager"] = cli_manager
_spec.loader.exec_module(cli_manager)


class TestCliManager(unittest.TestCase):
	"""Tests for Claude/Codex detection, auth status parsers, and MCP runtime preparation."""

	def test_parse_claude_auth_logged_in(self) -> None:
		ok, info = cli_manager.parse_claude_auth_status(
			'{"loggedIn": true, "authMethod": "claude.ai", "email": "user@example.com"}',
			0,
		)
		self.assertTrue(ok)
		self.assertEqual(info, "user@example.com")

	def test_parse_claude_auth_logged_out_or_invalid(self) -> None:
		ok, _info = cli_manager.parse_claude_auth_status('{"loggedIn": false}', 1)
		self.assertFalse(ok)
		ok_bad, _ = cli_manager.parse_claude_auth_status("not json", 1)
		self.assertFalse(ok_bad)

	def test_parse_codex_auth_status(self) -> None:
		ok, info = cli_manager.parse_codex_auth_status("", "Logged in using ChatGPT", 0)
		self.assertTrue(ok)
		self.assertIn("Logged in", info)

		ok_fail, _ = cli_manager.parse_codex_auth_status("Not logged in", "", 1)
		self.assertFalse(ok_fail)

	def test_find_cli_binary_uses_shutil_which(self) -> None:
		with patch.object(cli_manager.shutil, "which", side_effect=lambda name: f"/usr/local/bin/{name}"):
			self.assertEqual(cli_manager.find_cli_binary("claude"), "/usr/local/bin/claude")
			self.assertEqual(cli_manager.find_cli_binary("ollama"), "/usr/local/bin/ollama")

	def test_parse_ollama_me_response_and_live_probe_fallback(self) -> None:
		self.assertEqual(
			cli_manager.parse_ollama_me_response('{"email": "dev@example.com"}', 200),
			(True, "dev@example.com"),
		)
		self.assertEqual(
			cli_manager.parse_ollama_me_response('{"user": {"username": "exampleuser"}}', 200),
			(True, "exampleuser"),
		)
		self.assertEqual(cli_manager.parse_ollama_me_response("{}", 401), (False, ""))

	def test_probe_provider_ollama_requires_engine_and_tracks_signin(self) -> None:
		ver_ok = subprocess.CompletedProcess(args=["ollama", "--version"], returncode=0, stdout="ollama version 0.40.2", stderr="")
		with (
			patch.object(cli_manager, "find_cli_binary", return_value=r"C:\Ollama\ollama.exe"),
			patch.object(cli_manager, "find_ollama_agent_engine", return_value=("claude", r"C:\claude.exe")),
			patch.object(cli_manager, "_run_hidden", return_value=ver_ok),
			patch.object(cli_manager, "ensure_dir_in_user_path", return_value=True),
		):
			with patch.object(cli_manager, "check_ollama_cloud_auth", return_value=(True, "dev@example.com")):
				out_live = cli_manager.probe_provider("ollama", ollama_signed_in=False)
			with patch.object(cli_manager, "check_ollama_cloud_auth", return_value=(False, "")):
				out_denied = cli_manager.probe_provider("ollama", ollama_signed_in=True)
			with patch.object(cli_manager, "check_ollama_cloud_auth", return_value=(None, "")):
				out_fallback = cli_manager.probe_provider("ollama", ollama_signed_in=True)

		self.assertTrue(out_live.installed)
		self.assertTrue(out_live.logged_in)
		self.assertEqual(out_live.account_info, "dev@example.com")
		self.assertFalse(out_denied.logged_in)
		self.assertEqual(out_denied.account_info, "")
		self.assertTrue(out_fallback.logged_in)
		self.assertEqual(out_fallback.account_info, "ollama.com")

	def test_find_cli_binary_returns_none_for_unknown_provider(self) -> None:
		self.assertIsNone(cli_manager.find_cli_binary("other"))

	def test_run_hidden_defaults_cwd_to_home(self) -> None:
		ok_proc = subprocess.CompletedProcess(args=["python"], returncode=0, stdout="", stderr="")
		with patch.object(cli_manager.subprocess, "run", return_value=ok_proc) as mock_run:
			cli_manager._run_hidden(["python", "--version"])
		kwargs = mock_run.call_args.kwargs
		self.assertEqual(kwargs.get("cwd"), str(Path.home()))

	def test_ensure_mcp_runtime_succeeds_immediately_when_importable(self) -> None:
		ok_proc = subprocess.CompletedProcess(args=["python"], returncode=0, stdout="", stderr="")
		with patch.object(cli_manager, "_run_hidden", return_value=ok_proc) as mock_run:
			res = cli_manager.ensure_mcp_runtime("python", "/tmp/lib")
		self.assertTrue(res.ok)
		self.assertEqual(mock_run.call_count, 1)
		env = mock_run.call_args.kwargs["env"]
		self.assertEqual(env.get("PYTHONSAFEPATH"), "1")
		self.assertNotIn("PYTHONHOME", env)

	def test_ensure_mcp_runtime_installs_mcp_when_missing_and_keeps_error_tail(self) -> None:
		long_tb = "Traceback (most recent call last):\n" + ("  File 'a.py', line 1\n" * 20) + "ImportError: Module use of python313.dll conflicts"
		fail_proc = subprocess.CompletedProcess(args=["python"], returncode=1, stdout="", stderr=long_tb)
		ok_proc = subprocess.CompletedProcess(args=["python"], returncode=0, stdout="", stderr="")
		with patch.object(cli_manager, "_run_hidden", side_effect=[fail_proc, ok_proc, ok_proc]) as mock_run:
			res = cli_manager.ensure_mcp_runtime("python", "/tmp/lib")
		self.assertTrue(res.ok)
		self.assertEqual(mock_run.call_count, 3)

		with patch.object(cli_manager, "_run_hidden", side_effect=[fail_proc, ok_proc, fail_proc]):
			res_fail = cli_manager.ensure_mcp_runtime("python", "/tmp/lib")
		self.assertFalse(res_fail.ok)
		self.assertIn("python313.dll conflicts", res_fail.message)

	def test_write_claude_mcp_config_sets_pythonsafepath(self) -> None:
		cfg_path = cli_manager.write_claude_mcp_config("python", "/tmp/lib", "/tmp/ws")
		data = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
		env = data["mcpServers"]["nvdastudio"]["env"]
		self.assertEqual(env.get("PYTHONSAFEPATH"), "1")


if __name__ == "__main__":
	unittest.main()
