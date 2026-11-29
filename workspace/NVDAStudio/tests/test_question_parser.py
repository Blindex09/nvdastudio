"""Tests for extracting interactive one-at-a-time questions and option buttons."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

PLUGIN_DIR = Path(__file__).resolve().parents[1] / "globalPlugins" / "NVDAStudio"
if str(PLUGIN_DIR) not in sys.path:
	sys.path.insert(0, str(PLUGIN_DIR))

import question_parser  # noqa: E402


class TestQuestionParser(unittest.TestCase):
	"""Verifies structured and heuristic extraction of clarifying question options."""

	def test_parses_structured_pergunta_and_opcoes_block(self) -> None:
		reply = (
			"Entendi o que você quer criar.\n\n"
			"[PERGUNTA]\n"
			"Onde esse comando deve ficar disponível?\n"
			"[OPCOES]\n"
			"- Globalmente em qualquer aplicativo (Recomendado)\n"
			"- Somente dentro do Bloco de Notas\n"
			"[/OPCOES]"
		)
		parsed = question_parser.parse_reply_question(reply)
		self.assertEqual(parsed.question, "Onde esse comando deve ficar disponível?")
		self.assertEqual(
			parsed.options,
			(
				"Globalmente em qualquer aplicativo (Recomendado)",
				"Somente dentro do Bloco de Notas",
			),
		)
		self.assertNotIn("[PERGUNTA]", parsed.clean_reply)
		self.assertNotIn("[OPCOES]", parsed.clean_reply)
		self.assertNotIn("[/OPCOES]", parsed.clean_reply)
		self.assertIn("Onde esse comando deve ficar disponível?", parsed.clean_reply)

	def test_parses_accented_case_insensitive_opcoes_tag(self) -> None:
		reply = (
			"[pergunta]\nQual atalho você prefere?\n"
			"[opções]\n"
			"1. NVDA+Alt+H (Recomendado)\n"
			"2. Sem atalho, apenas menu Ferramentas\n"
			"[/Opções]"
		)
		parsed = question_parser.parse_reply_question(reply)
		self.assertEqual(parsed.question, "Qual atalho você prefere?")
		self.assertEqual(
			parsed.options,
			(
				"NVDA+Alt+H (Recomendado)",
				"Sem atalho, apenas menu Ferramentas",
			),
		)

	def test_heuristic_parses_plain_question_with_short_options(self) -> None:
		reply = (
			"Como você prefere salvar as preferências?\n\n"
			"1. Painel nas Configurações do NVDA\n"
			"2. Arquivo INI na pasta do usuário\n"
			"3. Sem configurações persistentes"
		)
		parsed = question_parser.parse_reply_question(reply)
		self.assertEqual(parsed.question, "Como você prefere salvar as preferências?")
		self.assertEqual(
			parsed.options,
			(
				"Painel nas Configurações do NVDA",
				"Arquivo INI na pasta do usuário",
				"Sem configurações persistentes",
			),
		)

	def test_ignores_single_option_or_regular_reply(self) -> None:
		single = question_parser.parse_reply_question(
			"[PERGUNTA]\nPosso prosseguir?\n[OPCOES]\n- Sim\n[/OPCOES]"
		)
		self.assertEqual(single.options, ())

		plain = question_parser.parse_reply_question(
			"Complemento criado e validado:\n- manifest.ini ok\n- 12 testes passando"
		)
		self.assertEqual(plain.options, ())
		self.assertEqual(plain.question, "")
