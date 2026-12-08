"""Claude Code CLI discovery, PATH registration, installation, login, and MCP setup."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any

try:
	import winreg
except ImportError:
	winreg = None  # type: ignore[assignment]

CLAUDE_BINARY = "claude"


@dataclass(frozen=True)
class ClaudeStatus:
	"""Installation and authentication state of the Claude Code CLI."""

	installed: bool
	logged_in: bool
	binary_path: str = ""
	version: str = ""
	account_info: str = ""
	detail: str = ""


@dataclass(frozen=True)
class ActionResult:
	"""Outcome of installing, logging in, or configuring the Claude Code CLI."""

	ok: bool
	message: str
	binary_path: str = ""


def _hidden_popen_kwargs() -> dict[str, Any]:
	"""Returns subprocess options to run commands completely hidden without stdin."""
	kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL}
	create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
	if create_no_window:
		kwargs["creationflags"] = create_no_window
	return kwargs


def command_prefix(binary_path: str) -> list[str]:
	"""Wraps .cmd/.bat launchers via cmd.exe so shell=True is never needed."""
	if binary_path.lower().endswith((".cmd", ".bat")):
		return ["cmd.exe", "/d", "/c", binary_path]
	return [binary_path]


def _candidate_paths() -> list[Path]:
	home = Path.home()
	appdata = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
	localappdata = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
	return [
		home / ".local" / "bin" / "claude.exe",
		localappdata / "Programs" / "claude" / "claude.exe",
		appdata / "npm" / "claude.cmd",
		appdata / "npm" / "claude.exe",
	]


def find_cli_binary() -> str | None:
	"""Finds the installed executable path for the Claude Code CLI."""
	found = shutil.which(CLAUDE_BINARY)
	if found:
		return found
	for candidate in _candidate_paths():
		if candidate.is_file():
			return str(candidate)
	return None


def ensure_dir_in_user_path(directory: str) -> bool:
	"""Adds directory to the Windows User PATH and current process PATH if missing."""
	target = directory.strip().rstrip("\\/")
	if not target:
		return False
	current_proc = os.environ.get("PATH", "")
	proc_parts = [p for p in current_proc.split(os.pathsep) if p.strip()]
	if not any(p.strip().rstrip("\\/").lower() == target.lower() for p in proc_parts):
		os.environ["PATH"] = os.pathsep.join([*proc_parts, target])

	if winreg is None:
		return False
	try:
		with winreg.OpenKey(
			winreg.HKEY_CURRENT_USER,
			"Environment",
			0,
			winreg.KEY_READ | winreg.KEY_WRITE,
		) as key:
			try:
				raw_path, reg_type = winreg.QueryValueEx(key, "Path")
			except FileNotFoundError:
				raw_path, reg_type = "", winreg.REG_EXPAND_SZ
			parts = [p for p in str(raw_path).split(";") if p.strip()]
			if any(p.strip().rstrip("\\/").lower() == target.lower() for p in parts):
				return True
			parts.append(target)
			winreg.SetValueEx(key, "Path", 0, reg_type, ";".join(parts))
			return True
	except OSError:
		return False


def parse_claude_auth_status(stdout: str, returncode: int) -> tuple[bool, str]:
	"""Parses JSON output from `claude auth status`."""
	text = stdout.strip()
	if not text:
		return (False, "")
	try:
		data = json.loads(text)
	except ValueError:
		lowered = text.lower()
		if returncode == 0 and "loggedin" in lowered and "true" in lowered:
			return (True, "claude.ai")
		return (False, text.splitlines()[0][:120])
	if not isinstance(data, dict):
		return (False, "")
	if data.get("loggedIn") is True:
		info = str(data.get("email") or data.get("authMethod") or "claude.ai")
		return (True, info)
	return (False, str(data.get("authMethod") or ""))


def _tail_error(res: subprocess.CompletedProcess[str], fallback: str) -> str:
	text = (res.stderr or res.stdout).strip()
	return text[-400:] if text else fallback


def _run_hidden(
	cmd: list[str],
	*,
	timeout: int = 15,
	env: dict[str, str] | None = None,
	cwd: str | None = None,
) -> subprocess.CompletedProcess[str]:
	return subprocess.run(
		cmd,
		capture_output=True,
		text=True,
		encoding="utf-8",
		errors="replace",
		timeout=timeout,
		env=env,
		cwd=cwd or str(Path.home()),
		**_hidden_popen_kwargs(),
	)


def probe_claude() -> ClaudeStatus:
	"""Checks whether the Claude Code CLI is installed and authenticated."""
	binary = find_cli_binary()
	if not binary:
		return ClaudeStatus(installed=False, logged_in=False, detail="CLI não encontrado no sistema.")

	ensure_dir_in_user_path(str(Path(binary).parent))
	prefix = command_prefix(binary)
	version = ""
	try:
		ver_res = _run_hidden([*prefix, "--version"], timeout=10)
		version = (ver_res.stdout or ver_res.stderr).strip().splitlines()[0] if (ver_res.stdout or ver_res.stderr).strip() else ""
	except (OSError, subprocess.SubprocessError):
		version = ""

	try:
		auth_res = _run_hidden([*prefix, "auth", "status"], timeout=15)
		logged_in, account = parse_claude_auth_status(auth_res.stdout, auth_res.returncode)
		return ClaudeStatus(
			installed=True,
			logged_in=logged_in,
			binary_path=binary,
			version=version,
			account_info=account,
			detail="" if logged_in else "Conta do Claude ainda não conectada.",
		)
	except (OSError, subprocess.SubprocessError) as exc:
		return ClaudeStatus(installed=True, logged_in=False, binary_path=binary, version=version, detail=str(exc))


def install_cli() -> ActionResult:
	"""Installs Claude Code with its official installer and registers it in User PATH."""
	try:
		res = _run_hidden(
			[
				"powershell.exe",
				"-NoProfile",
				"-ExecutionPolicy",
				"Bypass",
				"-Command",
				"irm https://claude.ai/install.ps1 | iex",
			],
			timeout=300,
		)
		ensure_dir_in_user_path(str(Path.home() / ".local" / "bin"))
	except (OSError, subprocess.SubprocessError) as exc:
		return ActionResult(ok=False, message=f"Falha ao instalar claude: {exc}")

	binary = find_cli_binary()
	if binary:
		ensure_dir_in_user_path(str(Path(binary).parent))
		return ActionResult(ok=True, message="claude instalado e adicionado ao PATH.", binary_path=binary)
	return ActionResult(ok=False, message=_tail_error(res, "Não foi possível localizar claude após a instalação."))


def login_cli(binary_path: str = "") -> ActionResult:
	"""Runs the official browser login command of Claude Code."""
	binary = binary_path or find_cli_binary() or ""
	if not binary:
		return ActionResult(ok=False, message="claude não está instalado.")
	try:
		res = _run_hidden([*command_prefix(binary), "auth", "login", "--claudeai"], timeout=300)
	except (OSError, subprocess.SubprocessError) as exc:
		return ActionResult(ok=False, message=f"Falha ao iniciar login do claude: {exc}", binary_path=binary)

	if probe_claude().logged_in:
		return ActionResult(ok=True, message="Conta conectada com sucesso.", binary_path=binary)
	return ActionResult(ok=False, message=_tail_error(res, "Login não foi concluído."), binary_path=binary)


def ensure_mcp_runtime(python_exe: str, mcp_src: str) -> ActionResult:
	"""Verifies that Python can import mcp and nvdastudio_mcp, installing mcp if missing."""
	py = python_exe or "python"
	env = os.environ.copy()
	env.pop("PYTHONHOME", None)
	env["PYTHONUTF8"] = "1"
	env["PYTHONSAFEPATH"] = "1"
	if mcp_src:
		existing = env.get("PYTHONPATH", "")
		env["PYTHONPATH"] = mcp_src + (os.pathsep + existing if existing else "")
	safe_cwd = str(Path.home())

	try:
		check = _run_hidden([py, "-c", "import mcp, nvdastudio_mcp"], timeout=15, env=env, cwd=safe_cwd)
		if check.returncode == 0:
			return ActionResult(ok=True, message="Servidor MCP pronto.")
	except (OSError, subprocess.SubprocessError) as exc:
		return ActionResult(
			ok=False,
			message=f"Python não encontrado para iniciar o servidor MCP ({py}): {exc}",
		)

	try:
		install_res = _run_hidden(
			[py, "-m", "pip", "install", "--user", "mcp>=1.30,<2"],
			timeout=180,
			env=env,
			cwd=safe_cwd,
		)
		if install_res.returncode == 0:
			recheck = _run_hidden([py, "-c", "import mcp, nvdastudio_mcp"], timeout=15, env=env, cwd=safe_cwd)
			if recheck.returncode == 0:
				return ActionResult(ok=True, message="Dependência mcp instalada e servidor pronto.")
			return ActionResult(ok=False, message=_tail_error(recheck, "Falha ao carregar o servidor MCP."))
		err = _tail_error(install_res, "erro desconhecido")
		return ActionResult(ok=False, message=f"Falha ao instalar dependência mcp: {err}")
	except (OSError, subprocess.SubprocessError) as exc:
		return ActionResult(ok=False, message=f"Não foi possível preparar o servidor MCP: {exc}")


def write_claude_mcp_config(python_exe: str, mcp_src: str, workspace: str) -> str:
	"""Writes a dedicated MCP config JSON file so headless Claude connects to nvdastudio."""
	env: dict[str, str] = {"PYTHONUTF8": "1", "PYTHONSAFEPATH": "1"}
	if mcp_src:
		env["PYTHONPATH"] = mcp_src
	if workspace:
		env["NVDASTUDIO_WORKSPACE"] = workspace
	payload = {
		"mcpServers": {
			"nvdastudio": {
				"command": python_exe or "python",
				"args": ["-m", "nvdastudio_mcp"],
				"env": env,
			}
		}
	}
	target = Path(tempfile.gettempdir()) / "nvdastudio_claude_mcp.json"
	target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
	return str(target)
