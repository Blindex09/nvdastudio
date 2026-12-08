"""Unit tests for headless Claude command building and output parsing."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import types
from typing import Any
import unittest

_PKG_DIR = Path(__file__).resolve().parents[1] / "globalPlugins" / "NVDAStudio"

if "NVDAStudio" not in sys.modules:
	_pkg: Any = types.ModuleType("NVDAStudio")
	_pkg.__path__ = [str(_PKG_DIR)]
	sys.modules["NVDAStudio"] = _pkg

if "NVDAStudio.cli_manager" not in sys.modules:
	_cli_spec = importlib.util.spec_from_file_location("NVDAStudio.cli_manager", _PKG_DIR / "cli_manager.py")
	assert _cli_spec is not None and _cli_spec.loader is not None
	_cli_mod: Any = importlib.util.module_from_spec(_cli_spec)
	sys.modules["NVDAStudio.cli_manager"] = _cli_mod
	_cli_spec.loader.exec_module(_cli_mod)

if "NVDAStudio.model_router" not in sys.modules:
	_mr_spec = importlib.util.spec_from_file_location("NVDAStudio.model_router", _PKG_DIR / "model_router.py")
	assert _mr_spec is not None and _mr_spec.loader is not None
	_mr_mod: Any = importlib.util.module_from_spec(_mr_spec)
	sys.modules["NVDAStudio.model_router"] = _mr_mod
	_mr_spec.loader.exec_module(_mr_mod)

_run_spec = importlib.util.spec_from_file_location("NVDAStudio.agent_runner", _PKG_DIR / "agent_runner.py")
assert _run_spec is not None and _run_spec.loader is not None
agent_runner: Any = importlib.util.module_from_spec(_run_spec)
sys.modules["NVDAStudio.agent_runner"] = agent_runner
_run_spec.loader.exec_module(agent_runner)


class TestAgentRunner(unittest.TestCase):
	"""Tests for command builders, built-in workflow prompt, and JSON/JSONL parsers."""

	def test_workflow_prompt_covers_scope_superpowers_and_verification(self) -> None:
		prompt = agent_runner.NVDASTUDIO_WORKFLOW_PROMPT
		self.assertIn("Escopo exclusivo", prompt)
		self.assertIn("apresente-se sempre como NVDAStudio", prompt)
		self.assertIn("NUNCA mencione ao usuário nomes de metodologias internas como Superpowers", prompt)
		self.assertIn("no máximo UMA pergunta essencial por mensagem", prompt)
		self.assertIn("[OPCOES]", prompt)
		self.assertIn("TDD", prompt)
		self.assertIn("addon_validate", prompt)
		self.assertIn("addon_test", prompt)
		self.assertEqual(agent_runner.DEFAULT_TURN_TIMEOUT_SECONDS, 1200)

	def test_build_claude_command_strict_mcp_and_resume(self) -> None:
		cmd = agent_runner.build_claude_command(
			r"C:\Users\example\.local\bin\claude.exe",
			"crie um addon",
			mcp_config_path=r"C:\temp\mcp.json",
			model="opus",
			fallback_model="sonnet",
			effort="high",
			enable_web_search=True,
		)
		self.assertIn("-p", cmd)
		self.assertIn("--tools", cmd)
		self.assertEqual(cmd[cmd.index("--tools") + 1], "WebSearch,WebFetch")
		self.assertEqual(cmd[cmd.index("--allowedTools") + 1], "mcp__nvdastudio__*,WebSearch,WebFetch")
		self.assertEqual(cmd[cmd.index("--model") + 1], "opus")
		self.assertEqual(cmd[cmd.index("--fallback-model") + 1], "sonnet")
		self.assertEqual(cmd[cmd.index("--effort") + 1], "high")
		self.assertIn("--mcp-config", cmd)
		self.assertIn("--strict-mcp-config", cmd)
		self.assertIn("--append-system-prompt", cmd)
		self.assertNotIn("--resume", cmd)

		resumed = agent_runner.build_claude_command(
			r"C:\Users\example\.local\bin\claude.exe",
			"continue",
			session_id="sess-123",
		)
		self.assertIn("--resume", resumed)
		self.assertIn("sess-123", resumed)
		self.assertEqual(resumed[resumed.index("--tools") + 1], "")
		self.assertEqual(resumed[resumed.index("--allowedTools") + 1], "mcp__nvdastudio__*")
		self.assertNotIn("--append-system-prompt", resumed)

	def test_subagent_review_disabled_by_default_and_enabled_when_requested(self) -> None:
		claude_off = agent_runner.build_claude_command(
			r"C:\Users\example\.local\bin\claude.exe",
			"crie um addon",
		)
		tools_idx = claude_off.index("--tools")
		allowed_idx = claude_off.index("--allowedTools")
		sys_idx = claude_off.index("--append-system-prompt")
		self.assertEqual(claude_off[tools_idx + 1], "")
		self.assertEqual(claude_off[allowed_idx + 1], "mcp__nvdastudio__*")
		self.assertNotIn(agent_runner.SUBAGENT_REVIEW_ADDENDUM, claude_off[sys_idx + 1])

		claude_on = agent_runner.build_claude_command(
			r"C:\Users\example\.local\bin\claude.exe",
			"crie um addon grande",
			enable_subagent_review=True,
			enable_web_search=True,
		)
		self.assertEqual(claude_on[claude_on.index("--tools") + 1], "WebSearch,WebFetch,Agent")
		self.assertEqual(
			claude_on[claude_on.index("--allowedTools") + 1],
			"mcp__nvdastudio__*,WebSearch,WebFetch,Agent",
		)
		self.assertIn(
			agent_runner.SUBAGENT_REVIEW_ADDENDUM,
			claude_on[claude_on.index("--append-system-prompt") + 1],
		)

	def test_parse_claude_json_output(self) -> None:
		res = agent_runner.parse_claude_json_output(
			'{"type":"result","is_error":false,"result":"Addon criado!","session_id":"sid-1"}',
			"",
			0,
		)
		self.assertTrue(res.ok)
		self.assertEqual(res.reply, "Addon criado!")
		self.assertEqual(res.session_id, "sid-1")


if __name__ == "__main__":
	unittest.main()
