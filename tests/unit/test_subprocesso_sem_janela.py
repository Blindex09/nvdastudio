"""Regressao: subprocessos do pipeline (droid da Factory, sandbox, pytest, pip)
abriam uma janela de console no Windows que ROUBAVA O FOCO do NVDA -- para um
usuario de leitor de tela, o leitor salta para o terminal e ele perde o lugar. Todos tem que
rodar escondidos (creationflags=CREATE_NO_WINDOW, 0/no-op fora do Windows).
"""

import inspect
import subprocess
from unittest.mock import MagicMock, patch


def test_create_no_window_e_o_flag_do_windows_ou_zero():
	from nvdastudio_mcp.hidden_process import CREATE_NO_WINDOW

	assert CREATE_NO_WINDOW == getattr(subprocess, "CREATE_NO_WINDOW", 0)


def test_code_sandbox_run_hidden_injeta_o_flag():
	from nvdastudio_mcp import code_sandbox
	from nvdastudio_mcp.hidden_process import CREATE_NO_WINDOW

	fake = MagicMock(returncode=0, stdout="", stderr="")
	with patch("nvdastudio_mcp.code_sandbox.subprocess.run", return_value=fake) as m:
		code_sandbox._run_hidden(["algum", "comando"])

	flags = m.call_args.kwargs.get("creationflags")
	assert flags is not None, "o wrapper tem que passar creationflags"
	# Inclui o flag (no Windows) ou e 0 (fora dele) -- os dois satisfazem.
	assert flags & CREATE_NO_WINDOW == CREATE_NO_WINDOW


def test_code_sandbox_run_hidden_preserva_kwargs_do_chamador():
	"""O flag nao pode atropelar env/timeout -- por isso os testes de pytest
	continuam lendo o env que passaram."""
	from nvdastudio_mcp import code_sandbox

	fake = MagicMock(returncode=0, stdout="", stderr="")
	with patch("nvdastudio_mcp.code_sandbox.subprocess.run", return_value=fake) as m:
		code_sandbox._run_hidden(["x"], env={"MARCA": "1"}, timeout=9)

	assert m.call_args.kwargs.get("env") == {"MARCA": "1"}
	assert m.call_args.kwargs.get("timeout") == 9


def test_pip_do_bundle_roda_escondido():
	from nvdastudio_mcp import addon_builder

	src = inspect.getsource(addon_builder)
	# O pip install do bundle de dependencias -- a chamada com timeout=120.
	assert "creationflags=CREATE_NO_WINDOW" in src


def test_code_sandbox_nao_tem_subprocess_run_nu():
	"""Fitness function: o unico subprocess.run em code_sandbox e dentro do
	wrapper _run_hidden. Um subprocess.run novo direto voltaria a abrir
	terminal -- este teste obriga a passar pelo wrapper."""
	from nvdastudio_mcp import code_sandbox

	src = inspect.getsource(code_sandbox)
	assert src.count("subprocess.run(") == 1, (
		"code_sandbox deve chamar subprocess.run so dentro de _run_hidden"
	)


def test_find_python_nunca_devolve_o_nvda():
	"""O nvda.exe nao e interpretador -- roda-lo como python da WinError 740."""
	from nvdastudio_mcp.hidden_process import find_python

	achado = find_python()
	assert achado is None or "nvda" not in achado.lower()


class TestValidacaoDeExecucaoUsaBackendIsolado:
	"""O nvda.exe nunca é usado como Python e falta de sandbox falha fechada."""

	_ADDON = (
		"import globalPluginHandler\n"
		"class GlobalPlugin(globalPluginHandler.GlobalPlugin):\n"
		"\tpass\n"
	)

	def test_sem_python_local_ainda_usa_container(self, monkeypatch):
		from nvdastudio_mcp import code_sandbox
		from types import SimpleNamespace

		monkeypatch.setattr(code_sandbox, "_PYTHON", None)
		monkeypatch.setattr(
			code_sandbox.CodeSandbox, "_isolated_python",
			lambda *_args, **_kwargs: SimpleNamespace(
				returncode=0, stdout="OK\n", stderr="", error="", timed_out=False,
				isolated=True, backend="docker",
			),
		)
		r = code_sandbox.CodeSandbox().validate_addon_execution(
			{"globalPlugins/X/__init__.py": self._ADDON}
		)
		assert r.success is True
		assert r.isolated is True
		assert r.isolation_backend == "docker"

	def test_backend_indisponivel_nao_e_aprovado_como_seguro(self, monkeypatch):
		from nvdastudio_mcp import code_sandbox
		from types import SimpleNamespace

		monkeypatch.setattr(
			code_sandbox.CodeSandbox, "_isolated_python",
			lambda *_args, **_kwargs: SimpleNamespace(
				returncode=-1, stdout="", stderr="", error="ISOLATION_UNAVAILABLE",
				timed_out=False, isolated=False, backend="",
			),
		)
		r = code_sandbox.CodeSandbox().validate_addon_execution(
			{"globalPlugins/X/__init__.py": self._ADDON}
		)
		assert r.success is False
		assert r.error == "ISOLATION_UNAVAILABLE"


def test_scrub_nvda_sys_path_remove_pasta_nvda_e_cwd_vazio(tmp_path):
	from nvdastudio_mcp.hidden_process import scrub_nvda_sys_path

	nvda_dir = tmp_path / "NVDA"
	nvda_dir.mkdir()
	(nvda_dir / "nvda.exe").write_text("", encoding="utf-8")
	other_dir = tmp_path / "site-packages"
	other_dir.mkdir()

	cleaned = scrub_nvda_sys_path(
		["", ".", str(nvda_dir), str(other_dir)],
		cwd=str(nvda_dir),
	)
	assert cleaned == [str(other_dir)]


def test_safe_python_env_remove_pythonhome_e_define_safepath(monkeypatch):
	from nvdastudio_mcp.hidden_process import safe_python_env

	monkeypatch.setenv("PYTHONHOME", "C:\\Python313")
	env = safe_python_env({"CUSTOM_VAR": "ok"})
	assert "PYTHONHOME" not in env
	assert env["PYTHONSAFEPATH"] == "1"
	assert env["PYTHONUTF8"] == "1"
	assert env["CUSTOM_VAR"] == "ok"


def test_code_sandbox_run_hidden_injeta_cwd_e_env_seguros():
	from nvdastudio_mcp import code_sandbox
	from nvdastudio_mcp.hidden_process import safe_cwd

	fake = MagicMock(returncode=0, stdout="", stderr="")
	with patch("nvdastudio_mcp.code_sandbox.subprocess.run", return_value=fake) as m:
		code_sandbox._run_hidden(["python", "-V"])

	assert m.call_args.kwargs.get("cwd") == safe_cwd()
	env = m.call_args.kwargs.get("env")
	assert env is not None
	assert env.get("PYTHONSAFEPATH") == "1"


def test_addon_builder_bundle_passa_cwd_e_env_seguros(tmp_path):
	from nvdastudio_mcp import addon_builder
	from nvdastudio_mcp.hidden_process import safe_cwd

	addon_dir = tmp_path / "MeuAddon"
	plugin_dir = addon_dir / "globalPlugins" / "MeuAddon"
	plugin_dir.mkdir(parents=True)
	fake = MagicMock(returncode=0, stdout="", stderr="")
	with patch("nvdastudio_mcp.addon_builder.find_python", return_value="python"), \
		patch("nvdastudio_mcp.addon_builder.subprocess.run", return_value=fake) as m:
		addon_builder.bundle_addon_dependencies(
			str(addon_dir),
			["requests"],
			"MeuAddon",
			_pypi_checker=lambda _pkg: True,
		)

	assert m.call_args.kwargs.get("cwd") == safe_cwd()
	env = m.call_args.kwargs.get("env")
	assert env is not None
	assert env.get("PYTHONSAFEPATH") == "1"
