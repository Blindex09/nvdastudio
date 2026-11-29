"""Tests for friendly English and pt_BR error translation in NVDAStudio."""

from __future__ import annotations

import gettext
from pathlib import Path
import sys
from typing import Any
import unittest

_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR = _ROOT / "globalPlugins" / "NVDAStudio"
_MO_PATH = _ROOT / "locale" / "pt_BR" / "LC_MESSAGES" / "nvda.mo"

if str(PLUGIN_DIR) not in sys.path:
	sys.path.insert(0, str(PLUGIN_DIR))

import error_messages  # noqa: E402


def _pt_translator() -> Any:
	if _MO_PATH.is_file():
		with open(_MO_PATH, "rb") as fh:
			return gettext.GNUTranslations(fh).gettext
	_fallback_pt = {
		"Operation cancelled.": "Operação cancelada.",
		"Your current Claude account does not have subscription access to Claude Code. Use an account with a Pro or Max plan, an Anthropic Console API key, or switch the provider to Codex in NVDA Studio.": "A sua conta atual do Claude não tem acesso ao Claude Code por assinatura. Use uma conta com plano Pro ou Max, uma chave de API do Anthropic Console, ou troque o provedor para Codex no NVDA Studio.",
		"Your {label} account usage limit or credits have been reached. Wait for renewal, check your plan, or switch providers in NVDA Studio.": "O limite de uso ou os créditos da sua conta do {label} foram atingidos. Aguarde a renovação, verifique seu plano ou troque de provedor no NVDA Studio.",
		"The {label} service is temporarily overloaded or reached its requests-per-minute limit. Please wait a moment and try again.": "O serviço do {label} está temporariamente sobrecarregado ou atingiu o limite de requisições por minuto. Aguarde alguns instantes e tente novamente.",
		"Your {label} authentication has expired or was rejected. Click Connect account to sign in again, or switch providers in NVDA Studio.": "A autenticação do {label} expirou ou foi recusada. Clique em Conectar conta para fazer login novamente ou troque de provedor no NVDA Studio.",
		"The current conversation has grown too long for {label}. Click New session to clear the history and try again.": "A conversa atual ficou longa demais para o {label}. Clique em Nova sessão para limpar o histórico e tente novamente.",
		"The configured model in {label} is currently unavailable for your account.": "O modelo configurado no {label} não está disponível para a sua conta no momento.",
		"The {label} servers are temporarily unavailable. Please wait a moment and try again.": "Os servidores do {label} estão temporariamente indisponíveis. Aguarde um pouco e tente novamente.",
		"Could not connect to the internet or the {label} server. Check your network connection and try again.": "Não foi possível conectar à internet ou ao servidor do {label}. Verifique sua conexão de rede e tente novamente.",
		"The request timed out before {label} finished responding. Try again or break your request into smaller steps.": "O tempo de espera esgotou antes que o {label} terminasse a resposta. Tente novamente ou divida o pedido em etapas menores.",
		"Could not find Python required to start the internal NVDA Studio server. Check the Python path in NVDA Preferences, Settings, NVDA Studio.": "Não foi possível encontrar o Python necessário para iniciar o servidor interno do NVDA Studio. Verifique o caminho do Python em Preferências do NVDA, Configurações, NVDA Studio.",
		"An internal error occurred while starting the NVDA Studio server or loading Python dependencies. Check Python in NVDA Preferences, Settings, NVDA Studio, and try again.": "Ocorreu um erro interno ao iniciar o servidor do NVDA Studio ou carregar as dependências do Python. Verifique o Python em Preferências do NVDA, Configurações, NVDA Studio, e tente novamente.",
		"The {label} CLI application was not found on this computer. Use the Install now button to install and configure it automatically.": "O aplicativo do {label} não foi encontrado no computador. Use o botão Instalar agora para instalar e configurar automaticamente.",
		"Windows blocked access to a required file or folder. Check the permissions of your workspace folder in NVDA Studio settings.": "O Windows bloqueou o acesso a um arquivo ou pasta necessária. Verifique as permissões da pasta workspace nas configurações do NVDA Studio.",
		"The selected .nvda-addon file is not a valid ZIP package.": "O arquivo .nvda-addon selecionado não é um pacote ZIP válido.",
		"Could not attach the selected add-on. Check that the file is valid and accessible.": "Não foi possível anexar o complemento selecionado. Verifique se o arquivo é válido e está acessível.",
		"Could not complete your request with {label} due to an API or system error. Check the session history for technical details or try again.": "Não foi possível concluir o pedido com o {label} devido a um erro da API ou do sistema. Consulte o histórico para detalhes técnicos ou tente novamente.",
		"{friendly_message}\nTechnical detail: {detail}": "{friendly_message}\nDetalhe técnico: {detail}",
		"Could not start or connect to the background Ollama Cloud service. Please try again shortly.": "Não foi possível iniciar ou conectar ao serviço em segundo plano do Ollama Cloud. Tente novamente em instantes.",
	}
	return lambda s: _fallback_pt.get(s, s)


class TestErrorMessages(unittest.TestCase):
	"""Verifies friendly English default output and pt_BR output via gettext."""

	def test_claude_subscription_disabled_message(self) -> None:
		raw = (
			"Your organization has disabled Claude subscription access for Claude Code · "
			"Use an Anthropic API key instead, or ask your admin to enable access"
		)
		en_msg = error_messages.format_error(raw, provider="claude")
		self.assertIn("subscription", en_msg)
		self.assertIn("Codex", en_msg)
		self.assertNotIn("organization has disabled", en_msg.lower())

		tr = _pt_translator()
		pt_msg = error_messages.format_error_pt(raw, provider="claude", translate=tr)
		self.assertIn("assinatura", pt_msg)
		self.assertIn("Codex", pt_msg)
		self.assertNotIn("organization has disabled", pt_msg.lower())

	def test_quota_and_rate_limit_messages(self) -> None:
		tr = _pt_translator()

		en_quota = error_messages.format_error("insufficient_quota: credit balance is too low", provider="codex")
		self.assertIn("Codex", en_quota)
		self.assertIn("credits", en_quota)

		pt_quota = error_messages.format_error_pt("insufficient_quota: credit balance is too low", provider="codex", translate=tr)
		self.assertIn("Codex", pt_quota)
		self.assertIn("créditos", pt_quota)

		en_rate = error_messages.format_error("HTTP 429 rate_limit_exceeded", provider="claude")
		self.assertIn("Claude", en_rate)
		self.assertIn("overloaded", en_rate)

		pt_rate = error_messages.format_error_pt("HTTP 429 rate_limit_exceeded", provider="claude", translate=tr)
		self.assertIn("Claude", pt_rate)
		self.assertIn("sobrecarregado", pt_rate)

	def test_auth_context_model_and_server_errors(self) -> None:
		tr = _pt_translator()

		en_auth = error_messages.format_error("401 Unauthorized: token expired", provider="codex")
		self.assertIn("authentication", en_auth.lower())
		self.assertIn("Connect account", en_auth)

		pt_auth = error_messages.format_error_pt("401 Unauthorized: token expired", provider="codex", translate=tr)
		self.assertIn("autenticação", pt_auth.lower())
		self.assertIn("Conectar conta", pt_auth)

		ctx = error_messages.format_error_pt("context_length_exceeded: maximum context", provider="codex", translate=tr)
		self.assertIn("Nova sessão", ctx)

		model = error_messages.format_error_pt("model_not_found: unknown", provider="codex", translate=tr)
		self.assertIn("modelo", model.lower())

		srv = error_messages.format_error_pt("HTTP 503 service unavailable", provider="claude", translate=tr)
		self.assertIn("indisponíveis", srv)

	def test_network_and_timeout_errors(self) -> None:
		tr = _pt_translator()

		net = error_messages.format_error_pt("getaddrinfo ENOTFOUND api.openai.com", provider="codex", translate=tr)
		self.assertIn("conexão de rede", net)

		tout = error_messages.format_error_pt("Command timed out after 300s", provider="codex", translate=tr)
		self.assertIn("tempo de espera", tout.lower())

	def test_python_mcp_cli_and_permission_errors(self) -> None:
		tr = _pt_translator()

		py_err = error_messages.format_error_pt(
			"Python não encontrado para iniciar o servidor MCP (python): [WinError 2]",
			provider="codex",
			translate=tr,
		)
		self.assertIn("Python", py_err)
		self.assertIn("Preferências do NVDA", py_err)

		mcp_err = error_messages.format_error_pt(
			"Traceback (most recent call last): ImportError: DLL load failed while importing _ssl: python313.dll",
			provider="codex",
			translate=tr,
		)
		self.assertIn("servidor do NVDA Studio", mcp_err)
		self.assertNotIn("Traceback", mcp_err)

		cli_err = error_messages.format_error_pt("codex is not recognized as an internal command", provider="codex", translate=tr)
		self.assertIn("Instalar agora", cli_err)

		perm = error_messages.format_error_pt("[WinError 5] Access is denied", provider="codex", translate=tr)
		self.assertIn("permissões", perm)

	def test_cancellation_and_attachments(self) -> None:
		tr = _pt_translator()

		self.assertEqual(
			error_messages.format_error("Execução cancelada pelo usuário.", provider="codex"),
			"Operation cancelled.",
		)
		self.assertEqual(
			error_messages.format_error_pt("Execução cancelada pelo usuário.", provider="codex", translate=tr),
			"Operação cancelada.",
		)
		self.assertEqual(
			error_messages.format_error(
				"O arquivo .nvda-addon selecionado não é um pacote ZIP válido.",
				context="attach",
			),
			"The selected .nvda-addon file is not a valid ZIP package.",
		)
		self.assertEqual(
			error_messages.format_error_pt(
				"O arquivo .nvda-addon selecionado não é um pacote ZIP válido.",
				context="attach",
				translate=tr,
			),
			"O arquivo .nvda-addon selecionado não é um pacote ZIP válido.",
		)
		attach_os = error_messages.format_error_pt("PermissionError: [WinError 5] denied", context="attach", translate=tr)
		self.assertIn("permissões", attach_os)

	def test_unknown_english_fallback_and_history_format(self) -> None:
		tr = _pt_translator()

		raw = "Unexpected transport failure: socket frame invalid error: code 99"
		en_friendly = error_messages.format_error(raw, provider="codex", context="turn")
		self.assertIn("Could not complete your request with Codex", en_friendly)
		self.assertNotIn("socket frame invalid", en_friendly)

		en_hist = error_messages.format_history_error(en_friendly, raw)
		self.assertIn("Technical detail:", en_hist)

		pt_friendly = error_messages.format_error_pt(raw, provider="codex", context="turn", translate=tr)
		self.assertIn("Não foi possível concluir o pedido com o Codex", pt_friendly)
		self.assertNotIn("socket frame invalid", pt_friendly)

		pt_hist = error_messages.format_history_error(pt_friendly, raw, translate=tr)
		self.assertIn(pt_friendly, pt_hist)
		self.assertIn("Detalhe técnico:", pt_hist)

	def test_ollama_cloud_daemon_and_is_auth_error(self) -> None:
		tr = _pt_translator()

		daemon_msg = error_messages.format_error_pt(
			"Error: could not connect to a running ollama instance at 127.0.0.1:11434",
			provider="ollama",
			translate=tr,
		)
		self.assertIn("Ollama Cloud", daemon_msg)
		self.assertIn("segundo plano", daemon_msg)

		signin_msg = error_messages.format_error_pt("not signed in, please run ollama signin", provider="ollama", translate=tr)
		self.assertIn("Conectar conta", signin_msg)
		self.assertTrue(error_messages.is_auth_error("not signed in, please run ollama signin"))
		self.assertTrue(error_messages.is_auth_error("401 Unauthorized"))
		self.assertFalse(error_messages.is_auth_error("timed out"))


if __name__ == "__main__":
	unittest.main()
