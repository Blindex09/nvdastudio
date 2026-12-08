"""Tests for automatic Claude model, reasoning effort, and web search routing."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

PLUGIN_DIR = Path(__file__).resolve().parents[1] / "globalPlugins" / "NVDAStudio"
if str(PLUGIN_DIR) not in sys.path:
	sys.path.insert(0, str(PLUGIN_DIR))

import model_router  # noqa: E402


class TestModelRouter(unittest.TestCase):
	"""Verifies tier selection and web gating."""

	def test_light_prompt_saves_quota_and_disables_web(self) -> None:
		route = model_router.route_turn("oi, tudo bem? quais addons existem?")
		self.assertEqual(route.tier, "light")
		self.assertEqual(route.model, "haiku")
		self.assertEqual(route.fallback_model, "sonnet")
		self.assertEqual(route.effort, "low")
		self.assertFalse(route.enable_web_search)

	def test_standard_coding_prompt_uses_balanced_model(self) -> None:
		route = model_router.route_turn("crie um complemento simples que anuncia a hora atual com NVDA+T")
		self.assertEqual(route.tier, "standard")
		self.assertEqual(route.model, "sonnet")
		self.assertEqual(route.fallback_model, "")
		self.assertEqual(route.effort, "medium")
		self.assertFalse(route.enable_web_search)

	def test_complex_prompt_or_attached_bugfix_uses_top_model(self) -> None:
		route = model_router.route_turn("investigue a fundo o travamento com UIA e threads no meu complemento")
		self.assertEqual(route.tier, "complex")
		self.assertEqual(route.model, "opus")
		self.assertEqual(route.fallback_model, "sonnet")
		self.assertEqual(route.effort, "high")

		attached = model_router.route_turn("corrija os bugs de acessibilidade do complemento anexado", has_attachments=True)
		self.assertEqual(attached.tier, "complex")
		self.assertEqual(attached.model, "opus")

	def test_web_search_only_enabled_when_prompt_requests_external_lookup(self) -> None:
		route = model_router.route_turn("pesquise na web a documentação online do módulo wx.TreeCtrl")
		self.assertTrue(route.enable_web_search)

	def test_min_tier_preserves_capability_when_answering_short_question_option(self) -> None:
		standard_answer = model_router.route_turn("GlobalPlugin (Recomendado)", min_tier="standard")
		self.assertEqual(standard_answer.tier, "standard")
		self.assertEqual(standard_answer.model, "sonnet")

		complex_answer = model_router.route_turn("Opção 1", min_tier="complex")
		self.assertEqual(complex_answer.tier, "complex")
		self.assertEqual(complex_answer.model, "opus")


if __name__ == "__main__":
	unittest.main()
