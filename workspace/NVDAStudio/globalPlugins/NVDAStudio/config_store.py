"""Configuration management for the NVDAStudio add-on."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any

import config

SECTION = "NVDAStudio"
VALID_PROVIDERS = ("claude", "codex", "ollama")
DEFAULT_PROVIDER = "claude"

CONF_SPEC: dict[str, str] = {
	"provider": f'option("claude", "codex", "ollama", default="{DEFAULT_PROVIDER}")',
	"pythonExecutable": 'string(default="")',
	"mcpSrcPath": 'string(default="")',
	"workspacePath": 'string(default="")',
	"enableSubagentReview": "boolean(default=False)",
	"ollamaSignedIn": "boolean(default=False)",
}


def init_config() -> None:
	"""Registers the add-on configuration specification in NVDA."""
	try:
		spec = getattr(config.conf, "spec", None)
		if spec is not None:
			spec[SECTION] = dict(CONF_SPEC)
	except (AttributeError, TypeError, KeyError, RuntimeError):
		pass


def _read_section() -> Any:
	"""Returns the NVDA configuration section safely."""
	try:
		return config.conf[SECTION]
	except (AttributeError, TypeError, KeyError, RuntimeError):
		return {}


def get_provider() -> str:
	"""Returns the selected agent provider ('claude' or 'codex')."""
	section = _read_section()
	try:
		value = section["provider"]
	except (AttributeError, TypeError, KeyError):
		return DEFAULT_PROVIDER
	if isinstance(value, str) and value in VALID_PROVIDERS:
		return value
	return DEFAULT_PROVIDER


def set_provider(provider: str) -> None:
	"""Persists the selected agent provider."""
	chosen = provider if provider in VALID_PROVIDERS else DEFAULT_PROVIDER
	section = _read_section()
	try:
		section["provider"] = chosen
	except (AttributeError, TypeError, KeyError):
		pass


def _get_str(key: str) -> str:
	section = _read_section()
	try:
		value = section[key]
	except (AttributeError, TypeError, KeyError):
		return ""
	return value.strip() if isinstance(value, str) else ""


def _set_str(key: str, value: str) -> None:
	section = _read_section()
	try:
		section[key] = value.strip()
	except (AttributeError, TypeError, KeyError):
		pass


def bundled_mcp_src_path() -> str:
	"""Returns the bundled lib/ directory when nvdastudio_mcp is packaged inside the add-on."""
	lib_dir = Path(__file__).resolve().parent / "lib"
	if (lib_dir / "nvdastudio_mcp" / "server.py").is_file():
		return str(lib_dir)
	return ""


def _python_dir_version_key(path: Path) -> tuple[int, ...]:
	match = re.search(r"Python(\d+)", path.parent.name, re.IGNORECASE)
	if not match:
		return (0,)
	digits = match.group(1)
	if len(digits) >= 2:
		return (int(digits[0]), int(digits[1:]))
	return (int(digits),)


def get_python_executable() -> str:
	"""Returns the configured Python executable path or auto-detects a real Python 3 install."""
	configured = _get_str("pythonExecutable")
	if configured:
		return configured

	local_appdata = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
	python_root = local_appdata / "Programs" / "Python"
	if python_root.is_dir():
		candidates = sorted(
			(p for p in python_root.glob("Python3*/python.exe") if p.is_file()),
			key=_python_dir_version_key,
			reverse=True,
		)
		if candidates:
			return str(candidates[0])

	which_py = shutil.which("python")
	if which_py and "windowsapps" not in which_py.lower():
		return which_py

	exe = Path(sys.executable)
	if "python" in exe.name.lower() and "nvda" not in exe.name.lower() and exe.is_file():
		return str(exe)
	return "python"


def set_python_executable(path: str) -> None:
	"""Persists a custom Python executable path (empty restores auto-detection)."""
	_set_str("pythonExecutable", path)


def get_mcp_src_path() -> str:
	"""Returns the configured NVDAStudio src directory, preferring the bundled copy."""
	configured = _get_str("mcpSrcPath")
	if configured:
		return configured
	bundled = bundled_mcp_src_path()
	if bundled:
		return bundled
	return ""


def set_mcp_src_path(path: str) -> None:
	"""Persists the NVDAStudio MCP src path."""
	_set_str("mcpSrcPath", path)


def get_workspace_path() -> str:
	"""Returns the configured NVDAStudio workspace directory or default."""
	configured = _get_str("workspacePath")
	if configured:
		return configured
	return str(Path.home() / "NVDAStudio")


def set_workspace_path(path: str) -> None:
	"""Persists the NVDAStudio workspace directory."""
	_set_str("workspacePath", path)


def is_subagent_review_enabled() -> bool:
	"""Returns whether optional subagent code and accessibility review is enabled."""
	section = _read_section()
	try:
		value = section["enableSubagentReview"]
	except (AttributeError, TypeError, KeyError):
		return False
	return value if isinstance(value, bool) else False


def set_subagent_review_enabled(enabled: bool) -> None:
	"""Persists whether optional subagent review is enabled."""
	section = _read_section()
	try:
		section["enableSubagentReview"] = bool(enabled)
	except (AttributeError, TypeError, KeyError):
		pass


def is_ollama_signed_in() -> bool:
	"""Returns whether the user has completed Ollama Cloud browser sign-in."""
	section = _read_section()
	try:
		value = section["ollamaSignedIn"]
	except (AttributeError, TypeError, KeyError):
		return False
	return value if isinstance(value, bool) else False


def set_ollama_signed_in(signed_in: bool) -> None:
	"""Persists whether Ollama Cloud browser sign-in has been completed."""
	section = _read_section()
	try:
		section["ollamaSignedIn"] = bool(signed_in)
	except (AttributeError, TypeError, KeyError):
		pass


def resolve_mcp_settings() -> tuple[str, str, str]:
	"""Returns (python_executable, mcp_src_path, workspace_path)."""
	return (
		get_python_executable(),
		get_mcp_src_path(),
		get_workspace_path(),
	)
