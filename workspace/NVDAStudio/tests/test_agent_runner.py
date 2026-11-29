"""Unit tests for headless Claude and Codex command building and output parsing."""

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

	def test_build_codex_command_isolated_mcp_and_resume(self) -> None:
		cmd = agent_runner.build_codex_command(
			r"C:\Users\example\AppData\Roaming\npm\codex.cmd",
			"liste addons",
			output_file="out.txt",
			python_exe=r"C:\Python314\python.exe",
			mcp_src=r"C:\nvdastudio\lib",
			workspace=r"C:\nvdastudio\ws",
			model="gpt-6.2-astra",
			reasoning_effort="high",
			web_search="live",
		)
		self.assertEqual(cmd[:3], ["cmd.exe", "/d", "/c"])
		self.assertIn("--ignore-user-config", cmd)
		self.assertIn('sandbox_mode="read-only"', cmd)
		self.assertIn('mcp_servers.nvdastudio.args=["-m", "nvdastudio_mcp"]', cmd)
		self.assertIn("-m", cmd)
		self.assertEqual(cmd[cmd.index("-m") + 1], "gpt-6.2-astra")
		self.assertIn('model_reasoning_effort="high"', cmd)
		self.assertIn('web_search="live"', cmd)
		self.assertNotIn("resume", cmd)

		oss_cmd = agent_runner.build_codex_command(
			r"C:\Users\example\AppData\Roaming\npm\codex.cmd",
			"crie um addon",
			output_file="out.txt",
			model="glm-5.3:cloud",
			oss_local_provider="ollama",
		)
		self.assertIn("--oss", oss_cmd)
		self.assertIn("--local-provider", oss_cmd)
		self.assertEqual(oss_cmd[oss_cmd.index("--local-provider") + 1], "ollama")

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

		codex_off = agent_runner.build_codex_command(
			r"C:\Users\example\AppData\Roaming\npm\codex.cmd",
			"liste addons",
			output_file="out.txt",
		)
		self.assertNotIn("features.multi_agent=true", codex_off)
		self.assertIn('web_search="disabled"', codex_off)

		codex_on = agent_runner.build_codex_command(
			r"C:\Users\example\AppData\Roaming\npm\codex.cmd",
			"crie um addon grande",
			output_file="out.txt",
			enable_subagent_review=True,
		)
		self.assertIn("features.multi_agent=true", codex_on)

		resumed = agent_runner.build_codex_command(
			r"C:\Users\example\AppData\Roaming\npm\codex.cmd",
			"empacote",
			output_file="out.txt",
			session_id="thread-abc",
		)
		self.assertIn("resume", resumed)
		self.assertIn("thread-abc", resumed)
		self.assertIn("--ignore-user-config", resumed)

	def test_parse_claude_json_output(self) -> None:
		res = agent_runner.parse_claude_json_output(
			'{"type":"result","is_error":false,"result":"Addon criado!","session_id":"sid-1"}',
			"",
			0,
		)
		self.assertTrue(res.ok)
		self.assertEqual(res.reply, "Addon criado!")
		self.assertEqual(res.session_id, "sid-1")

	def test_parse_codex_jsonl_output(self) -> None:
		stdout = (
			'{"type":"thread.started","thread_id":"th-99"}\n'
			'{"type":"item.completed","item":{"type":"agent_message","text":"Pronto"}}\n'
		)
		res = agent_runner.parse_codex_jsonl_output(stdout, last_message="Resposta final", stderr="", returncode=0)
		self.assertTrue(res.ok)
		self.assertEqual(res.session_id, "th-99")
		self.assertEqual(res.reply, "Resposta final")

	def test_parse_codex_jsonl_extracts_turn_failed_error(self) -> None:
		stdout = (
			'{"type":"thread.started","thread_id":"th-err"}\n'
			'{"type":"turn.failed","error":{"message":"401 Unauthorized: token expired"}}\n'
		)
		res = agent_runner.parse_codex_jsonl_output(stdout, last_message="", stderr="noisy stderr", returncode=1)
		self.assertFalse(res.ok)
		self.assertEqual(res.session_id, "th-err")
		self.assertEqual(res.error, "401 Unauthorized: token expired")


if __name__ == "__main__":
	unittest.main()
