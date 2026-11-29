"""CLI discovery, PATH registration, installation, login, and MCP setup."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from typing import Any
from urllib.error import HTTPError, URLError
import urllib.request

try:
	import winreg
except ImportError:
	winreg = None  # type: ignore[assignment]

PROVIDER_CLAUDE = "claude"
PROVIDER_CODEX = "codex"
PROVIDER_OLLAMA = "ollama"
PROVIDERS = (PROVIDER_CLAUDE, PROVIDER_CODEX, PROVIDER_OLLAMA)
OLLAMA_HOST = "http://127.0.0.1:11434"


@dataclass(frozen=True)
class ProviderStatus:
	"""Installation and authentication state of a CLI provider."""

	provider: str
	installed: bool
	logged_in: bool
	binary_path: str = ""
	version: str = ""
	account_info: str = ""
	detail: str = ""


@dataclass(frozen=True)
class ActionResult:
	"""Outcome of installing, logging in, or configuring a CLI provider."""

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


def _candidate_paths(provider: str) -> list[Path]:
	home = Path.home()
	appdata = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
	localappdata = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
	if provider == PROVIDER_CLAUDE:
		return [
			home / ".local" / "bin" / "claude.exe",
			localappdata / "Programs" / "claude" / "claude.exe",
			appdata / "npm" / "claude.cmd",
			appdata / "npm" / "claude.exe",
		]
	if provider == PROVIDER_OLLAMA:
		return [
			localappdata / "Programs" / "Ollama" / "ollama.exe",
			Path(r"C:\Program Files\Ollama\ollama.exe"),
			home / ".local" / "bin" / "ollama.exe",
		]
	return [
		appdata / "npm" / "codex.cmd",
		appdata / "npm" / "codex.exe",
		home / ".local" / "bin" / "codex.exe",
	]


def find_ollama_agent_engine() -> tuple[str, str]:
	"""Returns the auxiliary CLI engine ('claude' or 'codex') available to drive Ollama Cloud MCP turns."""
	claude_bin = find_cli_binary(PROVIDER_CLAUDE)
	if claude_bin:
		return (PROVIDER_CLAUDE, claude_bin)
	codex_bin = find_cli_binary(PROVIDER_CODEX)
	if codex_bin:
		return (PROVIDER_CODEX, codex_bin)
	return ("", "")


def is_ollama_server_running(host: str = OLLAMA_HOST, timeout: float = 1.5) -> bool:
	"""Checks whether the local Ollama Cloud proxy endpoint is reachable."""
	url = f"{host.rstrip('/')}/api/version"
	try:
		with urllib.request.urlopen(url, timeout=timeout) as resp:
			return int(getattr(resp, "status", 200)) == 200
	except (OSError, URLError, ValueError):
		return False


def ensure_ollama_server(ollama_binary: str = "", host: str = OLLAMA_HOST, wait_seconds: float = 8.0) -> ActionResult:
	"""Ensures the hidden Ollama proxy process is listening for cloud model requests."""
	if is_ollama_server_running(host):
		return ActionResult(ok=True, message="Serviço do Ollama Cloud pronto.")
	binary = ollama_binary or find_cli_binary(PROVIDER_OLLAMA) or ""
	if not binary:
		return ActionResult(ok=False, message="ollama não está instalado.")

	env = os.environ.copy()
	env.pop("OLLAMA_NO_CLOUD", None)
	env["OLLAMA_HOST"] = host.replace("http://", "").replace("https://", "")
	env["OLLAMA_CONTEXT_LENGTH"] = "64000"
	try:
		subprocess.Popen(
			[*command_prefix(binary), "serve"],
			cwd=str(Path.home()),
			env=env,
			stdout=subprocess.DEVNULL,
			stderr=subprocess.DEVNULL,
			**_hidden_popen_kwargs(),
		)
	except (OSError, subprocess.SubprocessError) as exc:
		return ActionResult(ok=False, message=f"Falha ao iniciar o serviço do Ollama Cloud: {exc}")

	deadline = time.monotonic() + max(0.5, wait_seconds)
	while time.monotonic() < deadline:
		if is_ollama_server_running(host, timeout=1.0):
			return ActionResult(ok=True, message="Serviço do Ollama Cloud pronto.", binary_path=binary)
		time.sleep(0.4)

	return ActionResult(
		ok=False,
		message="Não foi possível iniciar o serviço do Ollama Cloud em segundo plano.",
		binary_path=binary,
	)


def parse_ollama_me_response(body: str, status_code: int) -> tuple[bool, str]:
	"""Parses the JSON payload returned by Ollama's `/api/me` auth endpoint."""
	if status_code != 200:
		return (False, "")
	try:
		data = json.loads((body or "").strip())
	except ValueError:
		return (False, "")
	if not isinstance(data, dict):
		return (False, "")

	sources: list[dict[str, Any]] = [data]
	nested_user = data.get("user")
	if isinstance(nested_user, dict):
		sources.append(nested_user)

	for source in sources:
		for key in ("email", "username", "name"):
			val = source.get(key)
			if isinstance(val, str) and val.strip():
				return (True, val.strip())

	if data.get("signed_in") is True or data.get("authenticated") is True:
		return (True, "ollama.com")
	return (False, "")


def check_ollama_cloud_auth(ollama_binary: str = "", host: str = OLLAMA_HOST) -> tuple[bool | None, str]:
	"""Checks live Ollama Cloud authentication via local `/api/me` without local models."""
	srv = ensure_ollama_server(ollama_binary, host=host)
	if not srv.ok:
		return (None, "")
	url = f"{host.rstrip('/')}/api/me"
	req = urllib.request.Request(
		url,
		data=b"{}",
		headers={"Content-Type": "application/json"},
		method="POST",
	)
	try:
		with urllib.request.urlopen(req, timeout=5.0) as resp:
			raw = resp.read().decode("utf-8", errors="replace")
			code = int(getattr(resp, "status", 200))
			return parse_ollama_me_response(raw, code)
	except HTTPError as exc:
		if exc.code in (401, 403):
			return (False, "")
		return (None, "")
	except (OSError, URLError, ValueError):
		return (None, "")


def find_cli_binary(provider: str) -> str | None:
	"""Finds the installed executable path for Claude Code or Codex CLI."""
	if provider not in PROVIDERS:
		return None
	found = shutil.which(provider)
	if found:
		return found
	for candidate in _candidate_paths(provider):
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


def parse_codex_auth_status(stdout: str, stderr: str, returncode: int) -> tuple[bool, str]:
	"""Parses output from `codex login status`."""
	combined = "\n".join(part.strip() for part in (stdout, stderr) if part and part.strip()).strip()
	if returncode == 0 and "logged in" in combined.lower():
		first_line = combined.splitlines()[0] if combined else "Logged in"
		return (True, first_line[:120])
	return (False, combined.splitlines()[0][:120] if combined else "")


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


def probe_provider(provider: str, *, ollama_signed_in: bool = False) -> ProviderStatus:
	"""Checks whether the selected CLI is installed and authenticated."""
	binary = find_cli_binary(provider)
	if not binary:
		return ProviderStatus(
			provider=provider,
			installed=False,
			logged_in=False,
			detail="CLI não encontrado no sistema.",
		)

	ensure_dir_in_user_path(str(Path(binary).parent))
	prefix = command_prefix(binary)
	version = ""
	try:
		ver_res = _run_hidden([*prefix, "--version"], timeout=10)
		version = (ver_res.stdout or ver_res.stderr).strip().splitlines()[0] if (ver_res.stdout or ver_res.stderr).strip() else ""
	except (OSError, subprocess.SubprocessError):
		version = ""

	if provider == PROVIDER_OLLAMA:
		_engine_name, engine_bin = find_ollama_agent_engine()
		if not engine_bin:
			return ProviderStatus(
				provider=PROVIDER_OLLAMA,
				installed=False,
				logged_in=False,
				binary_path=binary,
				version=version,
				detail="Motor auxiliar não instalado para Ollama Cloud.",
			)
		live_ok, live_account = check_ollama_cloud_auth(binary)
		if live_ok is True:
			logged_in = True
			account = live_account or "ollama.com"
		elif live_ok is False:
			logged_in = False
			account = ""
		else:
			logged_in = bool(ollama_signed_in)
			account = "ollama.com" if logged_in else ""
		return ProviderStatus(
			provider=PROVIDER_OLLAMA,
			installed=True,
			logged_in=logged_in,
			binary_path=binary,
			version=version,
			account_info=account,
			detail="" if logged_in else "Conta do Ollama Cloud ainda não conectada.",
		)

	if provider == PROVIDER_CLAUDE:
		try:
			auth_res = _run_hidden([*prefix, "auth", "status"], timeout=15)
			logged_in, account = parse_claude_auth_status(auth_res.stdout, auth_res.returncode)
			return ProviderStatus(
				provider=provider,
				installed=True,
				logged_in=logged_in,
				binary_path=binary,
				version=version,
				account_info=account,
				detail="" if logged_in else "Conta do Claude ainda não conectada.",
			)
		except (OSError, subprocess.SubprocessError) as exc:
			return ProviderStatus(
				provider=provider,
				installed=True,
				logged_in=False,
				binary_path=binary,
				version=version,
				detail=str(exc),
			)

	try:
		auth_res = _run_hidden([*prefix, "login", "status"], timeout=15)
		logged_in, account = parse_codex_auth_status(auth_res.stdout, auth_res.stderr, auth_res.returncode)
		return ProviderStatus(
			provider=provider,
			installed=True,
			logged_in=logged_in,
			binary_path=binary,
			version=version,
			account_info=account,
			detail="" if logged_in else "Conta do Codex ainda não conectada.",
		)
	except (OSError, subprocess.SubprocessError) as exc:
		return ProviderStatus(
			provider=provider,
			installed=True,
			logged_in=False,
			binary_path=binary,
			version=version,
			detail=str(exc),
		)


def install_cli(provider: str) -> ActionResult:
	"""Installs the selected CLI using its official installer and registers it in User PATH."""
	if provider not in PROVIDERS:
		return ActionResult(ok=False, message=f"Provedor inválido: {provider}")

	if provider == PROVIDER_OLLAMA:
		last_res: subprocess.CompletedProcess[str] | None = None
		if not find_cli_binary(PROVIDER_OLLAMA):
			try:
				last_res = _run_hidden(
					[
						"powershell.exe",
						"-NoProfile",
						"-ExecutionPolicy",
						"Bypass",
						"-Command",
						"irm https://ollama.com/install.ps1 | iex",
					],
					timeout=300,
				)
			except (OSError, subprocess.SubprocessError) as exc:
				return ActionResult(ok=False, message=f"Falha ao instalar Ollama Cloud: {exc}")
			localappdata = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
			ensure_dir_in_user_path(str(Path(localappdata) / "Programs" / "Ollama"))
		if not find_ollama_agent_engine()[1]:
			engine_res = install_cli(PROVIDER_CLAUDE)
			if not engine_res.ok and not find_ollama_agent_engine()[1]:
				return engine_res
		ollama_bin = find_cli_binary(PROVIDER_OLLAMA)
		if ollama_bin and find_ollama_agent_engine()[1]:
			ensure_dir_in_user_path(str(Path(ollama_bin).parent))
			return ActionResult(
				ok=True,
				message="Ollama Cloud instalado e configurado no PATH.",
				binary_path=ollama_bin,
			)
		err = _tail_error(last_res, "Não foi possível localizar Ollama Cloud após a instalação.") if last_res else "Não foi possível localizar Ollama Cloud após a instalação."
		return ActionResult(ok=False, message=err)

	try:
		if provider == PROVIDER_CLAUDE:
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
		else:
			npm_bin = shutil.which("npm.cmd") or shutil.which("npm")
			if npm_bin:
				res = _run_hidden([*command_prefix(npm_bin), "install", "-g", "@openai/codex"], timeout=300)
				appdata = os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))
				ensure_dir_in_user_path(str(Path(appdata) / "npm"))
			else:
				res = _run_hidden(
					[
						"powershell.exe",
						"-NoProfile",
						"-ExecutionPolicy",
						"Bypass",
						"-Command",
						"irm https://chatgpt.com/codex/install.ps1 | iex",
					],
					timeout=300,
				)
				ensure_dir_in_user_path(str(Path.home() / ".local" / "bin"))
	except (OSError, subprocess.SubprocessError) as exc:
		return ActionResult(ok=False, message=f"Falha ao instalar {provider}: {exc}")

	binary = find_cli_binary(provider)
	if binary:
		ensure_dir_in_user_path(str(Path(binary).parent))
		return ActionResult(ok=True, message=f"{provider} instalado e adicionado ao PATH.", binary_path=binary)
	err = _tail_error(res, f"Não foi possível localizar {provider} após a instalação.")
	return ActionResult(ok=False, message=err)


def login_cli(provider: str, binary_path: str = "") -> ActionResult:
	"""Runs the official browser login command for the selected CLI."""
	binary = binary_path or find_cli_binary(provider) or ""
	if not binary:
		return ActionResult(ok=False, message=f"{provider} não está instalado.")
	prefix = command_prefix(binary)
	if provider == PROVIDER_OLLAMA:
		try:
			res = _run_hidden([*prefix, "signin"], timeout=300)
		except (OSError, subprocess.SubprocessError) as exc:
			return ActionResult(ok=False, message=f"Falha ao iniciar login do Ollama Cloud: {exc}", binary_path=binary)
		if res.returncode == 0:
			return ActionResult(ok=True, message="Conta do Ollama Cloud conectada com sucesso.", binary_path=binary)
		err = _tail_error(res, "Login no Ollama Cloud não foi concluído.")
		return ActionResult(ok=False, message=err, binary_path=binary)

	cmd = [*prefix, "auth", "login", "--claudeai"] if provider == PROVIDER_CLAUDE else [*prefix, "login"]
	try:
		res = _run_hidden(cmd, timeout=300)
	except (OSError, subprocess.SubprocessError) as exc:
		return ActionResult(ok=False, message=f"Falha ao iniciar login do {provider}: {exc}", binary_path=binary)

	status = probe_provider(provider)
	if status.logged_in:
		return ActionResult(ok=True, message="Conta conectada com sucesso.", binary_path=binary)
	err = _tail_error(res, "Login não foi concluído.")
	return ActionResult(ok=False, message=err, binary_path=binary)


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


def ensure_codex_mcp_config(binary_path: str, python_exe: str, mcp_src: str, workspace: str) -> bool:
	"""Registers or updates the nvdastudio MCP server in Codex if needed."""
	if not binary_path:
		return False
	prefix = command_prefix(binary_path)
	try:
		check = _run_hidden([*prefix, "mcp", "get", "nvdastudio"], timeout=15)
		if check.returncode == 0:
			return True
	except (OSError, subprocess.SubprocessError):
		return False

	cmd = [*prefix, "mcp", "add", "nvdastudio"]
	if mcp_src:
		cmd.extend(["--env", f"PYTHONPATH={mcp_src}"])
	if workspace:
		cmd.extend(["--env", f"NVDASTUDIO_WORKSPACE={workspace}"])
	cmd.extend(
		[
			"--env",
			"PYTHONUTF8=1",
			"--env",
			"PYTHONSAFEPATH=1",
			"--",
			python_exe or "python",
			"-m",
			"nvdastudio_mcp",
		]
	)
	try:
		add_res = _run_hidden(cmd, timeout=20)
		return add_res.returncode == 0
	except (OSError, subprocess.SubprocessError):
		return False
