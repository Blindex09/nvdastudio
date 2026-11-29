"""Tests for automatic model, reasoning effort, and web search routing."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

PLUGIN_DIR = Path(__file__).resolve().parents[1] / "globalPlugins" / "NVDAStudio"
if str(PLUGIN_DIR) not in sys.path:
	sys.path.insert(0, str(PLUGIN_DIR))

import model_router  # noqa: E402


class TestModelRouter(unittest.TestCase):
	"""Verifies tier selection, web gating, and Codex cache fallback."""

	def test_light_prompt_saves_quota_and_disables_web(self) -> None:
		missing_cache = Path(__file__).resolve().parent / "_no_such_codex_cache.json"
		claude = model_router.route_turn("claude", "oi, tudo bem? quais addons existem?", codex_cache_path=missing_cache)
		self.assertEqual(claude.tier, "light")
		self.assertEqual(claude.model, "haiku")
		self.assertEqual(claude.fallback_model, "sonnet")
		self.assertEqual(claude.effort, "low")
		self.assertFalse(claude.enable_web_search)

		codex = model_router.route_turn("codex", "oi, tudo bem?", codex_cache_path=missing_cache)
		self.assertEqual(codex.tier, "light")
		self.assertEqual(codex.model, "gpt-6-luna")
		self.assertEqual(codex.effort, "low")
		self.assertFalse(codex.enable_web_search)
		self.assertEqual(codex.codex_web_search, "disabled")

	def test_standard_coding_prompt_uses_balanced_models(self) -> None:
		missing_cache = Path(__file__).resolve().parent / "_no_such_codex_cache.json"
		claude = model_router.route_turn(
			"claude",
			"crie um complemento simples que anuncia a hora atual com NVDA+T",
			codex_cache_path=missing_cache,
		)
		self.assertEqual(claude.tier, "standard")
		self.assertEqual(claude.model, "sonnet")
		self.assertEqual(claude.fallback_model, "")
		self.assertEqual(claude.effort, "medium")
		self.assertFalse(claude.enable_web_search)

		codex = model_router.route_turn(
			"codex",
			"crie um complemento que anuncia a hora atual",
			codex_cache_path=missing_cache,
		)
		self.assertEqual(codex.tier, "standard")
		self.assertEqual(codex.model, "gpt-6.2-sol")
		self.assertEqual(codex.effort, "medium")
		self.assertEqual(codex.codex_web_search, "disabled")

	def test_complex_prompt_or_attached_bugfix_uses_top_models(self) -> None:
		missing_cache = Path(__file__).resolve().parent / "_no_such_codex_cache.json"
		claude = model_router.route_turn(
			"claude",
			"investigue a fundo o travamento com UIA e threads no meu complemento",
			codex_cache_path=missing_cache,
		)
		self.assertEqual(claude.tier, "complex")
		self.assertEqual(claude.model, "opus")
		self.assertEqual(claude.fallback_model, "sonnet")
		self.assertEqual(claude.effort, "high")

		codex = model_router.route_turn(
			"codex",
			"corrija os bugs de acessibilidade do complemento anexado",
			has_attachments=True,
			codex_cache_path=missing_cache,
		)
		self.assertEqual(codex.tier, "complex")
		self.assertEqual(codex.model, "gpt-6.2-astra")
		self.assertEqual(codex.effort, "high")

	def test_web_search_only_enabled_when_prompt_requests_external_lookup(self) -> None:
		missing_cache = Path(__file__).resolve().parent / "_no_such_codex_cache.json"
		web_turn = model_router.route_turn(
			"codex",
			"pesquise na web a documentação online do módulo wx.TreeCtrl",
			codex_cache_path=missing_cache,
		)
		self.assertTrue(web_turn.enable_web_search)
		self.assertEqual(web_turn.codex_web_search, "live")

	def test_codex_cache_fallback_when_default_slug_is_retired(self) -> None:
		with tempfile.TemporaryDirectory() as tmp:
			cache_file = Path(tmp) / "models_cache.json"
			cache_file.write_text(
				json.dumps(
					{
						"models": [
							{"slug": "gpt-6.3-astra", "visibility": "list", "priority": 2},
							{"slug": "gpt-6.3-sol", "visibility": "list", "priority": 1},
							{"slug": "gpt-hidden-astra", "visibility": "hide", "priority": 0},
						]
					}
				),
				encoding="utf-8",
			)
			decision = model_router.route_turn(
				"codex",
				"refatore a arquitetura de múltiplos módulos",
				codex_cache_path=cache_file,
			)
			self.assertEqual(decision.model, "gpt-6.3-astra")

	def test_min_tier_preserves_capability_when_answering_short_question_option(self) -> None:
		missing_cache = Path(__file__).resolve().parent / "_no_such_codex_cache.json"
		standard_answer = model_router.route_turn(
			"codex",
			"GlobalPlugin (Recomendado)",
			codex_cache_path=missing_cache,
			min_tier="standard",
		)
		self.assertEqual(standard_answer.tier, "standard")
		self.assertEqual(standard_answer.model, "gpt-6.2-sol")

		complex_answer = model_router.route_turn(
			"claude",
			"Opção 1",
			codex_cache_path=missing_cache,
			min_tier="complex",
		)
		self.assertEqual(complex_answer.tier, "complex")
		self.assertEqual(complex_answer.model, "opus")

	def test_ollama_cloud_routes_across_cloud_tiers_without_api_keys(self) -> None:
		light = model_router.route_turn("ollama", "oi, tudo bem?")
		self.assertEqual(light.tier, "light")
		self.assertEqual(light.model, "glm-5.3-flash:cloud")
		self.assertTrue(light.model.endswith(":cloud"))
		self.assertEqual(light.fallback_model, "")
		self.assertEqual(light.effort, "low")

		standard = model_router.route_turn("ollama", "crie um complemento de hora atual")
		self.assertEqual(standard.tier, "standard")
		self.assertEqual(standard.model, "glm-5.3:cloud")
		self.assertEqual(standard.effort, "medium")

		complex_turn = model_router.route_turn(
			"ollama",
			"refatore a arquitetura com UIA e múltiplas threads",
		)
		self.assertEqual(complex_turn.tier, "complex")
		self.assertEqual(complex_turn.model, "kimi-k3.1-pro:cloud")
		self.assertEqual(complex_turn.effort, "high")
