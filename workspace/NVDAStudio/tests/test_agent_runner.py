"""Unit tests for headless Claude command building and output parsing."""

from __future__ import annotations

import importlib.util
from pathlib import Path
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
		self.assertIn("workflow_guide", prompt)
		self.assertIn("workflow_write", prompt)
		self.assertIn("workflow_snapshot", prompt)
		self.assertIn("workflow_diff", prompt)
		self.assertIn("<HARD-GATE>", prompt)
		self.assertIn("Review Focus", prompt)
		self.assertIn("Ruling", prompt)
		self.assertIn("i18n_status", prompt)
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
		self.assertIn("Declined to judge", agent_runner.SUBAGENT_REVIEW_ADDENDUM)
		self.assertIn("workflow_diff", agent_runner.SUBAGENT_REVIEW_ADDENDUM)

	def test_run_turn_preserves_tier_for_open_followup_in_active_session_and_resets_on_new_session(self) -> None:
		runner = agent_runner.AgentRunner()
		recorded_cmds: list[list[str]] = []

		class _FakeProc:
			def __init__(self, session_id: str) -> None:
				self.returncode = 0
				self._session_id = session_id

			def poll(self) -> int:
				return 0

			def communicate(self, timeout: int = 0) -> tuple[str, str]:
				return (
					f'{{"type":"result","is_error":false,"result":"ok","session_id":"{self._session_id}"}}',
					"",
				)

		def _fake_popen(cmd: list[str], **kwargs: Any) -> _FakeProc:
			recorded_cmds.append(list(cmd))
			return _FakeProc("sess-xyz")

		with (
			patch.object(
				agent_runner.cli_manager,
				"ensure_mcp_runtime",
				return_value=agent_runner.cli_manager.ActionResult(True, "ok"),
			),
			patch.object(
				agent_runner.cli_manager,
				"write_claude_mcp_config",
				return_value=r"C:\temp\mcp.json",
			),
			patch.object(agent_runner.subprocess, "Popen", side_effect=_fake_popen),
		):
			# 1. Standard coding turn -> sonnet
			res1 = runner.run_turn(
				"claude.exe",
				"crie um complemento simples de relógio",
				session_id=None,
			)
			self.assertTrue(res1.ok)
			self.assertEqual(recorded_cmds[0][recorded_cmds[0].index("--model") + 1], "sonnet")

			# 2. Short open-question approval in the SAME session (is_question_answer=False) must NOT drop to haiku
			res2 = runner.run_turn(
				"claude.exe",
				"sim, pode seguir",
				session_id="sess-xyz",
				is_question_answer=False,
			)
			self.assertTrue(res2.ok)
			self.assertEqual(recorded_cmds[1][recorded_cmds[1].index("--model") + 1], "sonnet")

			# 3. Complex turn upgrades to opus and stays opus on short follow-up
			res3 = runner.run_turn(
				"claude.exe",
				"investigue a fundo o travamento com UIA e threads",
				session_id="sess-xyz",
			)
			self.assertTrue(res3.ok)
			self.assertEqual(recorded_cmds[2][recorded_cmds[2].index("--model") + 1], "opus")

			res4 = runner.run_turn(
				"claude.exe",
				"sim, pode aplicar",
				session_id="sess-xyz",
				is_question_answer=False,
			)
			self.assertTrue(res4.ok)
			self.assertEqual(recorded_cmds[3][recorded_cmds[3].index("--model") + 1], "opus")

			# 4. Brand-new session resets tier so a light prompt uses haiku
			res5 = runner.run_turn(
				"claude.exe",
				"quais addons existem?",
				session_id=None,
			)
			self.assertTrue(res5.ok)
			self.assertEqual(recorded_cmds[4][recorded_cmds[4].index("--model") + 1], "haiku")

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
