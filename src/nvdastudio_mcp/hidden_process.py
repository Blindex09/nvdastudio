"""Suppresses the console window of subprocesses on Windows.

A console-app subprocess (the sandbox python, pytest, pip) opens a terminal
window on Windows. That window STEALS FOCUS: for a screen reader user, the
screen reader jumps to the terminal and they lose their place in the
NVDAStudio window -- exactly what must not happen.

CREATE_NO_WINDOW only exists on Windows; on other platforms getattr returns
0 (no-op), so passing creationflags=CREATE_NO_WINDOW is safe on any OS.
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys

# 0 outside Windows -- OR with 0 changes nothing, so the flag is portable.
CREATE_NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def safe_cwd() -> str:
	"""Returns a safe working directory outside NVDA's installation folder."""
	return str(Path.home())


def safe_python_env(extra: dict[str, str] | None = None) -> dict[str, str]:
	"""Returns a sanitized environment for external Python subprocesses."""
	env = os.environ.copy()
	env.pop("PYTHONHOME", None)
	env["PYTHONUTF8"] = "1"
	env["PYTHONSAFEPATH"] = "1"
	if extra:
		env.update(extra)
	return env


def _is_nvda_install_dir(path_str: str) -> bool:
	"""Returns True when path_str points to an NVDA installation directory."""
	if not path_str:
		return False
	try:
		folder = Path(path_str)
		return folder.is_dir() and (
			(folder / "nvda.exe").is_file() or (folder / "nvda_slave.exe").is_file()
		)
	except OSError:
		return False


def scrub_nvda_sys_path(
	paths: list[str] | None = None,
	cwd: str | None = None,
) -> list[str]:
	"""Removes NVDA's install dir (and '' when cwd is NVDA's dir) from sys.path.

	When an external Python runs with cwd=C:\\Program Files\\NVDA without -P /
	PYTHONSAFEPATH=1, sys.path[0] == '' resolves NVDA's python313.dll extensions
	(such as _socket.pyd), crashing imports like httpx/mcp on Python 3.14+.
	"""
	target = sys.path if paths is None else paths
	try:
		current_cwd = os.getcwd() if cwd is None else cwd
	except OSError:
		current_cwd = ""
	cwd_is_nvda = _is_nvda_install_dir(current_cwd)
	cleaned = [
		entry
		for entry in target
		if not (
			(cwd_is_nvda and entry in {"", "."})
			or _is_nvda_install_dir(entry)
		)
	]
	if paths is None:
		target[:] = cleaned
	return cleaned


def find_python() -> "str | None":
	"""Path of a REAL python.exe, or None if there is only nvda.exe.

	INSIDE NVDA, sys.executable is `nvda.exe` -- running it as an
	interpreter fails with WinError 740 (requires elevation), which was exactly
	the "real execution error" loop in code validation. addon_builder already
	handled this for pip; this is the single source, also used by
	code_sandbox.

	Returns None when there is only nvda.exe: the caller must SKIP validation by
	subprocess (there is no way to execute), and never treat the absence of
	python as a defect of the generated code.
	"""
	exe = sys.executable or ""
	base = os.path.basename(exe).lower()
	if "python" in base and "nvda" not in base:
		# pytest/CI/dev: sys.executable is already a real python.
		return exe
	for candidato in ("python.exe", "python3.exe", "python", "python3"):
		achado = shutil.which(candidato)
		if achado and "nvda" not in achado.lower() and "windowsapps" not in achado.lower():
			return achado
	return None
