"""Friendly error translation for NVDA Studio (English source with optional gettext hook)."""

from __future__ import annotations

import re
from typing import Callable

_SERVER_CODE_RE = re.compile(r"\b(500|502|503|504)\b")
_HTTP_OR_EXIT_RE = re.compile(r"\b(4\d{2}|5\d{2})\b")

_EMPTY_FALLBACKS = {
	"install": "Could not complete the {label} installation. Check your internet connection and try again.",
	"login": "Could not complete sign-in for {label}. Try clicking Connect account again.",
	"attach": "Could not attach the selected add-on. Check that the file exists and try again.",
	"probe": "Could not check the status of {label} right now.",
	"turn": "Could not complete your request with {label}. Please try again shortly.",
}

_GENERIC_TECH_MARKERS = (
	"traceback",
	"{",
	"}",
	"winerror",
	"errno",
	"error:",
	"exception",
	"failed",
	"cannot",
	"unable",
	"invalid",
	"missing",
	"unexpected",
	"denied",
	"refused",
	"not found",
	"retornou código",
)


def _identity(text: str) -> str:
	return text


def _provider_label(provider: str, translate: Callable[[str], str] = _identity) -> str:
	"""Returns a human-friendly provider label."""
	normalized = (provider or "").strip().lower()
	if normalized == "claude":
		return "Claude"
	if normalized == "codex":
		return "Codex"
	if normalized == "ollama":
		return "Ollama Cloud"
	return translate("agent")


def is_auth_error(raw_error: str) -> bool:
	"""Returns True when raw_error indicates expired, missing, or rejected authentication."""
	lower = (raw_error or "").strip().lower()
	if not lower:
		return False
	return _has_any(
		lower,
		(
			"401",
			"403",
			"unauthorized",
			"forbidden",
			"invalid_api_key",
			"invalid api key",
			"authentication_error",
			"authentication failed",
			"not logged in",
			"not signed in",
			"ollama signin",
			"login required",
			"token expired",
			"session expired",
			"please log in",
			"re-authenticate",
			"invalid_token",
			"permission_error",
		),
	)


def _has_any(lower: str, needles: tuple[str, ...]) -> bool:
	return any(needle in lower for needle in needles)


def format_error(
	raw_error: str,
	*,
	provider: str = "",
	context: str = "",
	translate: Callable[[str], str] | None = None,
) -> str:
	"""Translates technical CLI, MCP, system, or API errors into clear user-facing messages."""
	tr = translate or _identity
	label = _provider_label(provider, tr)
	text = (raw_error or "").strip()
	ctx = (context or "turn").strip().lower()
	if not text:
		template = _EMPTY_FALLBACKS.get(ctx, _EMPTY_FALLBACKS["turn"])
		return tr(template).format(label=label)

	lower = text.lower()

	if _has_any(lower, ("cancelada pelo usuário", "cancelled", "canceled")):
		return tr("Operation cancelled.")

	if _has_any(
		lower,
		(
			"disabled claude subscription",
			"subscription access for claude code",
			"organization has disabled",
			"anthropic api key instead",
			"ask your admin to enable",
			"does not have access to claude code",
		),
	):
		return tr(
			"Your current Claude account does not have subscription access to Claude Code. "
			"Use an account with a Pro or Max plan, an Anthropic Console API key, "
			"or switch the provider to Codex in NVDA Studio."
		)

	if _has_any(
		lower,
		(
			"insufficient_quota",
			"credit balance",
			"out of credits",
			"usage limit",
			"quota exceeded",
			"exceeded your current quota",
			"spending limit",
			"payment required",
			"402",
			"plan limit",
			"upgrade your plan",
			"billing",
		),
	):
		return tr(
			"Your {label} account usage limit or credits have been reached. "
			"Wait for renewal, check your plan, or switch providers in NVDA Studio."
		).format(label=label)

	if _has_any(
		lower,
		(
			"429",
			"rate_limit",
			"rate limit",
			"too many requests",
			"overloaded",
			"529",
			"at capacity",
		),
	):
		return tr(
			"The {label} service is temporarily overloaded or reached its requests-per-minute limit. "
			"Please wait a moment and try again."
		).format(label=label)

	if _has_any(
		lower,
		(
			"401",
			"403",
			"unauthorized",
			"forbidden",
			"invalid_api_key",
			"invalid api key",
			"authentication_error",
			"authentication failed",
			"not logged in",
			"not signed in",
			"ollama signin",
			"login required",
			"token expired",
			"session expired",
			"please log in",
			"re-authenticate",
			"invalid_token",
			"permission_error",
		),
	):
		return tr(
			"Your {label} authentication has expired or was rejected. "
			"Click Connect account to sign in again, or switch providers in NVDA Studio."
		).format(label=label)

	if _has_any(
		lower,
		(
			"could not connect to a running ollama",
			"serviço do ollama cloud",
			"failed to connect to ollama",
			"11434",
		),
	):
		return tr(
			"Could not start or connect to the background Ollama Cloud service. "
			"Please try again shortly."
		)

	if _has_any(
		lower,
		(
			"context_length_exceeded",
			"context length",
			"maximum context",
			"prompt is too long",
			"too many tokens",
			"token limit",
			"413",
			"payload too large",
		),
	):
		return tr(
			"The current conversation has grown too long for {label}. "
			"Click New session to clear the history and try again."
		).format(label=label)

	if _has_any(lower, ("model_not_found", "model not found", "unsupported model")):
		return tr("The configured model in {label} is currently unavailable for your account.").format(label=label)

	if (
		_has_any(
			lower,
			(
				"internal server error",
				"bad gateway",
				"service unavailable",
				"gateway timeout",
				"api_error",
				"server_error",
			),
		)
		or _SERVER_CODE_RE.search(lower)
	):
		return tr(
			"The {label} servers are temporarily unavailable. "
			"Please wait a moment and try again."
		).format(label=label)

	if _has_any(
		lower,
		(
			"econnrefused",
			"econnreset",
			"etimedout",
			"enotfound",
			"getaddrinfo",
			"connection refused",
			"connection reset",
			"network error",
			"failed to fetch",
			"fetch failed",
			"unable to connect",
			"could not resolve host",
			"ssl error",
			"ssl handshake",
			"tls handshake",
			"ssl certificate",
			"certificate verify failed",
			"self-signed certificate",
			"self signed certificate",
			"offline",
			"no internet",
			"socket hang up",
		),
	):
		return tr(
			"Could not connect to the internet or the {label} server. "
			"Check your network connection and try again."
		).format(label=label)

	if _has_any(lower, ("tempo esgotado", "timed out", "timeout", "deadline exceeded")):
		return tr(
			"The request timed out before {label} finished responding. "
			"Try again or break your request into smaller steps."
		).format(label=label)

	if "python não encontrado" in lower or (
		"python" in lower and _has_any(lower, ("winerror 2", "file not found", "not recognized"))
	):
		return tr(
			"Could not find Python required to start the internal NVDA Studio server. "
			"Check the Python path in NVDA Preferences, Settings, NVDA Studio."
		)

	if _has_any(
		lower,
		(
			"no module named",
			"modulenotfounderror",
			"importerror",
			"dll load failed",
			"python313.dll",
			"python312.dll",
			"nvdastudio_mcp",
			"dependência mcp",
			"servidor mcp",
			"mcp server",
			"traceback (most recent call last)",
		),
	):
		return tr(
			"An internal error occurred while starting the NVDA Studio server or loading Python dependencies. "
			"Check Python in NVDA Preferences, Settings, NVDA Studio, and try again."
		)

	if _has_any(
		lower,
		(
			"não está instalado",
			"winerror 2",
			"cannot find the file",
			"não é reconhecido como um comando",
			"is not recognized as an internal",
			"command not found",
			"enoent",
		),
	):
		if ctx == "attach":
			return tr("The selected file was not found. Check that it still exists and try attaching it again.")
		return tr(
			"The {label} CLI application was not found on this computer. "
			"Use the Install now button to install and configure it automatically."
		).format(label=label)

	if _has_any(lower, ("winerror 5", "access is denied", "acesso negado", "permission denied", "eacces", "eperm")):
		return tr(
			"Windows blocked access to a required file or folder. "
			"Check the permissions of your workspace folder in NVDA Studio settings."
		)

	if ctx == "attach":
		if text.startswith("Arquivo não encontrado"):
			return tr("The selected file was not found.")
		if text.startswith("O arquivo .nvda-addon"):
			return tr("The selected .nvda-addon file is not a valid ZIP package.")
		if text.startswith("Selecione um arquivo .nvda-addon"):
			return tr("Select a .nvda-addon file or the manifest.ini of an add-on folder.")
		return tr("Could not attach the selected add-on. Check that the file is valid and accessible.")

	looks_technical = (
		len(text) > 220
		or _has_any(lower, _GENERIC_TECH_MARKERS)
		or bool(_HTTP_OR_EXIT_RE.search(lower))
	)
	if looks_technical:
		if ctx == "install":
			return tr(
				"Could not complete the {label} installation. "
				"Check your internet connection and try again."
			).format(label=label)
		if ctx == "login":
			return tr("Could not complete sign-in for {label}. Try clicking Connect account again.").format(label=label)
		if ctx == "probe":
			return tr("Could not check the status of {label} right now.").format(label=label)
		return tr(
			"Could not complete your request with {label} due to an API or system error. "
			"Check the session history for technical details or try again."
		).format(label=label)

	return text


def format_error_pt(
	raw_error: str,
	*,
	provider: str = "",
	context: str = "",
	translate: Callable[[str], str] | None = None,
) -> str:
	"""Compatibility wrapper for format_error."""
	return format_error(raw_error, provider=provider, context=context, translate=translate)


def format_history_error(
	friendly_message: str,
	raw_error: str,
	*,
	translate: Callable[[str], str] | None = None,
) -> str:
	"""Formats an error block for session history with concise technical detail."""
	tr = translate or _identity
	compact = " ".join((raw_error or "").split())
	if len(compact) > 240:
		compact = compact[:237].rstrip() + "..."
	if not compact or compact == friendly_message:
		return friendly_message
	return tr("{friendly_message}\nTechnical detail: {detail}").format(
		friendly_message=friendly_message,
		detail=compact,
	)
