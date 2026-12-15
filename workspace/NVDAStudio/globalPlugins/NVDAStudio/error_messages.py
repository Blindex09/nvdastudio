"""Friendly error translation for NVDA Studio (English source with optional gettext hook)."""

from __future__ import annotations

import re
from typing import Callable

_SERVER_CODE_RE = re.compile(r"\b(500|502|503|504)\b")
_HTTP_OR_EXIT_RE = re.compile(r"\b(4\d{2}|5\d{2})\b")

def _identity(text: str) -> str:
	return text


_ = _identity
N_ = _identity


_EMPTY_FALLBACKS = {
	# Translators: Fallback error when Claude installation fails without details
	"install": N_("Could not complete the {label} installation. Check your internet connection and try again."),
	# Translators: Fallback error when Claude sign-in fails without details
	"login": N_("Could not complete sign-in for {label}. Try clicking Connect account again."),
	# Translators: Fallback error when attaching an add-on fails without details
	"attach": N_("Could not attach the selected add-on. Check that the file exists and try again."),
	# Translators: Fallback error when probing Claude status fails without details
	"probe": N_("Could not check the status of {label} right now."),
	# Translators: Fallback error when a request fails without details
	"turn": N_("Could not complete your request with {label}. Please try again shortly."),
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


_LABEL = "Claude"


def _has_any(lower: str, needles: tuple[str, ...]) -> bool:
	return any(needle in lower for needle in needles)


def format_error(
	raw_error: str,
	*,
	context: str = "",
	translate: Callable[[str], str] | None = None,
) -> str:
	"""Translates technical CLI, MCP, system, or API errors into clear user-facing messages."""
	tr = translate or _identity
	label = _LABEL
	text = (raw_error or "").strip()
	ctx = (context or "turn").strip().lower()
	if not text:
		template = _EMPTY_FALLBACKS.get(ctx, _EMPTY_FALLBACKS["turn"])
		return tr(template).format(label=label)

	lower = text.lower()

	if _has_any(lower, ("cancelada pelo usuário", "cancelled", "canceled")):
		# Translators: Message when the user cancels a running operation
		return tr(N_("Operation cancelled."))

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
		# Translators: Error when Claude account lacks subscription access to Claude Code
		return tr(N_(
			"Your current Claude account does not have subscription access to Claude Code. "
			"Use an account with a Pro or Max plan or an Anthropic Console API key."
		))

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
		# Translators: Error when the Claude account hits quota or billing limits
		return tr(N_(
			"Your {label} account usage limit or credits have been reached. "
			"Wait for renewal or check your plan."
		)).format(label=label)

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
		# Translators: Error when Claude is overloaded or rate-limited
		return tr(N_(
			"The {label} service is temporarily overloaded or reached its requests-per-minute limit. "
			"Please wait a moment and try again."
		)).format(label=label)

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
			"login required",
			"token expired",
			"session expired",
			"please log in",
			"re-authenticate",
			"invalid_token",
			"permission_error",
		),
	):
		# Translators: Error when Claude authentication expires or fails
		return tr(N_(
			"Your {label} authentication has expired or was rejected. "
			"Click Connect account to sign in again."
		)).format(label=label)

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
		# Translators: Error when the conversation exceeds the model context window
		return tr(N_(
			"The current conversation has grown too long for {label}. "
			"Click New session to clear the history and try again."
		)).format(label=label)

	if _has_any(lower, ("model_not_found", "model not found", "unsupported model")):
		# Translators: Error when the selected model is unavailable
		return tr(N_("The configured model in {label} is currently unavailable for your account.")).format(label=label)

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
		# Translators: Error when Claude servers return a 5xx error
		return tr(N_(
			"The {label} servers are temporarily unavailable. "
			"Please wait a moment and try again."
		)).format(label=label)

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
		# Translators: Error when network connectivity fails
		return tr(N_(
			"Could not connect to the internet or the {label} server. "
			"Check your network connection and try again."
		)).format(label=label)

	if _has_any(lower, ("tempo esgotado", "timed out", "timeout", "deadline exceeded")):
		# Translators: Error when the request times out
		return tr(N_(
			"The request timed out before {label} finished responding. "
			"Try again or break your request into smaller steps."
		)).format(label=label)

	if "python não encontrado" in lower or "python not found" in lower or (
		"python" in lower and _has_any(lower, ("winerror 2", "file not found", "not recognized"))
	):
		# Translators: Error when Python executable cannot be found
		return tr(N_(
			"Could not find Python required to start the internal NVDA Studio server. "
			"Check the Python path in NVDA Preferences, Settings, NVDA Studio."
		))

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
			"mcp dependency",
			"servidor mcp",
			"mcp server",
			"traceback (most recent call last)",
		),
	):
		# Translators: Error when starting the internal MCP server or importing dependencies fails
		return tr(N_(
			"An internal error occurred while starting the NVDA Studio server or loading Python dependencies. "
			"Check Python in NVDA Preferences, Settings, NVDA Studio, and try again."
		))

	if _has_any(
		lower,
		(
			"não está instalado",
			"is not installed",
			"winerror 2",
			"cannot find the file",
			"não é reconhecido como um comando",
			"is not recognized as an internal",
			"command not found",
			"enoent",
		),
	):
		if ctx == "attach":
			# Translators: Error when an attached file cannot be found
			return tr(N_("The selected file was not found. Check that it still exists and try attaching it again."))
		# Translators: Error when the Claude Code CLI is missing
		return tr(N_(
			"The {label} CLI application was not found on this computer. "
			"Use the Install now button to install and configure it automatically."
		)).format(label=label)

	if _has_any(lower, ("winerror 5", "access is denied", "acesso negado", "permission denied", "eacces", "eperm")):
		# Translators: Error when Windows denies file or folder access
		return tr(N_(
			"Windows blocked access to a required file or folder. "
			"Check the permissions of your workspace folder in NVDA Studio settings."
		))

	if ctx == "attach":
		if text.startswith("Arquivo não encontrado"):
			# Translators: Attachment validation error when file does not exist
			return tr(N_("The selected file was not found."))
		if text.startswith("O arquivo .nvda-addon"):
			# Translators: Attachment validation error for corrupt or non-ZIP .nvda-addon
			return tr(N_("The selected .nvda-addon file is not a valid ZIP package."))
		if text.startswith("Selecione um arquivo .nvda-addon"):
			# Translators: Attachment validation error for unsupported file type
			return tr(N_("Select a .nvda-addon file or the manifest.ini of an add-on folder."))
		# Translators: Generic attachment error
		return tr(N_("Could not attach the selected add-on. Check that the file is valid and accessible."))

	looks_technical = (
		len(text) > 220
		or _has_any(lower, _GENERIC_TECH_MARKERS)
		or bool(_HTTP_OR_EXIT_RE.search(lower))
	)
	if looks_technical:
		if ctx == "install":
			# Translators: Generic error during Claude CLI installation
			return tr(N_(
				"Could not complete the {label} installation. "
				"Check your internet connection and try again."
			)).format(label=label)
		if ctx == "login":
			# Translators: Generic error during Claude sign-in
			return tr(N_("Could not complete sign-in for {label}. Try clicking Connect account again.")).format(label=label)
		if ctx == "probe":
			# Translators: Generic error while checking Claude CLI status
			return tr(N_("Could not check the status of {label} right now.")).format(label=label)
		# Translators: Generic API or system error during a turn
		return tr(N_(
			"Could not complete your request with {label} due to an API or system error. "
			"Check the session history for technical details or try again."
		)).format(label=label)

	return text


def format_error_pt(
	raw_error: str,
	*,
	context: str = "",
	translate: Callable[[str], str] | None = None,
) -> str:
	"""Compatibility wrapper for format_error."""
	return format_error(raw_error, context=context, translate=translate)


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
	# Translators: Session history error block formatting
	return tr(N_("{friendly_message}\nTechnical detail: {detail}")).format(
		friendly_message=friendly_message,
		detail=compact,
	)
