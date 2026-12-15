import ast
import io
import configparser
import hashlib
import json
import os
import re
import tokenize
import shutil
import struct
import sys
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from html.parser import HTMLParser

from .hidden_process import CREATE_NO_WINDOW, find_python, safe_cwd, safe_python_env
from .logger import get_logger, log_decision
from .nvda_facts import NVDA_CONFIG_SECTIONS, NVDA_CORE_MODULES, NVDA_RUNTIME_PACKAGES
from .project_policy import (
	ENTRY_POINT_DIRS,
	PROJECT_MIN_NVDA,
	PROJECT_LAST_TESTED_NVDA,
	parse_version_tuple,
)

MODULE_VERSION = "4.29.0"

# NVDA 2026.1+ is built with CPython 3.13 for 64-bit Windows.  Dependency
# wheels must target that runtime, not the Python interpreter that runs
# this server.
_NVDA_PYTHON_VERSION = "313"
_NVDA_WHEEL_PLATFORM = "win_amd64"
_NVDA_WHEEL_ABI = "cp313"


_logger = get_logger("addon_builder")

# Regex para nomes pip validos (PEP 508 basico — sem extras, URLs, paths ou versao).
# Aceita: "requests", "openai-whisper", "Pillow", "my.package", "pkg_2"
# Rejeita: "../evil", "http://...", "pkg[extra]", "pkg; sys_platform=='win32'"
_SAFE_PKG_NAME: re.Pattern = re.compile(
	r'^[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?$'
)


# Gestures de teclado que o NVDA 2026.3.1 ja usa em globalCommands.py (layouts desktop e
# laptop), sem o prefixo "kb:", em minusculas e com os modificadores em ordem alfabetica
# (ver _normalize_gesture). Addons nao devem redefinir esses atalhos.
# Usado por _check_reserved_gestures() / NVDA-009.
_NVDA_CORE_GESTURES: frozenset = frozenset({
	"alt+control+nvda+t", "alt+nvda+downarrow", "alt+nvda+end", "alt+nvda+home", "alt+nvda+j", "alt+nvda+k",
	"alt+nvda+l", "alt+nvda+leftarrow", "alt+nvda+m", "alt+nvda+r", "alt+nvda+rightarrow", "alt+nvda+s",
	"alt+nvda+shift+downarrow", "alt+nvda+shift+leftarrow", "alt+nvda+shift+rightarrow",
	"alt+nvda+shift+uparrow", "alt+nvda+t", "alt+nvda+tab", "alt+nvda+uparrow", "control+nvda+.",
	"control+nvda+[", "control+nvda+]", "control+nvda+a", "control+nvda+b", "control+nvda+c", "control+nvda+d",
	"control+nvda+downarrow", "control+nvda+end", "control+nvda+escape", "control+nvda+f1", "control+nvda+f2",
	"control+nvda+f3", "control+nvda+g", "control+nvda+home", "control+nvda+k", "control+nvda+leftarrow",
	"control+nvda+m", "control+nvda+o", "control+nvda+p", "control+nvda+pagedown", "control+nvda+pageup",
	"control+nvda+r", "control+nvda+rightarrow", "control+nvda+s", "control+nvda+shift+.",
	"control+nvda+shift+downarrow", "control+nvda+shift+f1", "control+nvda+shift+leftarrow",
	"control+nvda+shift+pagedown", "control+nvda+shift+pageup", "control+nvda+shift+rightarrow",
	"control+nvda+shift+uparrow", "control+nvda+space", "control+nvda+t", "control+nvda+u",
	"control+nvda+uparrow", "control+nvda+v", "control+nvda+w", "control+nvda+x", "control+nvda+z", "numpad1",
	"numpad2", "numpad3", "numpad4", "numpad5", "numpad6", "numpad7", "numpad8", "numpad9", "numpaddivide",
	"numpadmultiply", "numpadplus", "nvda+.", "nvda+1", "nvda+2", "nvda+3", "nvda+4", "nvda+5", "nvda+6",
	"nvda+7", "nvda+[", "nvda+]", "nvda+a", "nvda+b", "nvda+backspace", "nvda+c", "nvda+d", "nvda+delete",
	"nvda+downarrow", "nvda+end", "nvda+enter", "nvda+f", "nvda+f1", "nvda+f10", "nvda+f12", "nvda+f2",
	"nvda+f9", "nvda+home", "nvda+k", "nvda+l", "nvda+leftarrow", "nvda+m", "nvda+n", "nvda+numpad1",
	"nvda+numpad2", "nvda+numpad3", "nvda+numpad4", "nvda+numpad5", "nvda+numpad6", "nvda+numpad7",
	"nvda+numpad8", "nvda+numpad9", "nvda+numpaddelete", "nvda+numpaddivide", "nvda+numpadenter",
	"nvda+numpadminus", "nvda+numpadmultiply", "nvda+p", "nvda+pagedown", "nvda+pageup", "nvda+q", "nvda+r",
	"nvda+rightarrow", "nvda+s", "nvda+shift+-", "nvda+shift+.", "nvda+shift+=", "nvda+shift+[", "nvda+shift+]",
	"nvda+shift+a", "nvda+shift+b", "nvda+shift+backspace", "nvda+shift+d", "nvda+shift+delete",
	"nvda+shift+downarrow", "nvda+shift+end", "nvda+shift+f", "nvda+shift+f9", "nvda+shift+i", "nvda+shift+l",
	"nvda+shift+leftarrow", "nvda+shift+m", "nvda+shift+n", "nvda+shift+numpaddelete", "nvda+shift+numpadminus",
	"nvda+shift+o", "nvda+shift+pagedown", "nvda+shift+pageup", "nvda+shift+rightarrow", "nvda+shift+s",
	"nvda+shift+uparrow", "nvda+shift+w", "nvda+shift+z", "nvda+space", "nvda+t", "nvda+tab", "nvda+u",
	"nvda+uparrow", "nvda+x", "shift+numpad1", "shift+numpad2", "shift+numpad3", "shift+numpad7",
	"shift+numpad9", "shift+numpaddivide", "shift+numpadmultiply",
})


def _normalize_gesture(gesture: str) -> str:
	"""kb(laptop):NVDA+Shift+S -> shift+nvda+s ordenado: modificadores em ordem alfabetica."""
	g = re.sub(r"^kb(\((?:desktop|laptop)\))?:", "", gesture.lower())
	tokens = g.split("+")
	return "+".join(sorted(tokens[:-1]) + [tokens[-1]])


def _package_exists_on_pypi(pkg: str) -> bool:
	"""
	Verifica se um pacote existe no PyPI via HEAD request.

	Retorna True se o pacote existe (HTTP 200) ou se nao foi possivel verificar
	(timeout, sem rede, erro de servidor) — fail-open para nao bloquear instalaÃ§ao.
	Retorna False apenas para HTTP 404 — pacote definitivamente nao existe.

	nao executa codigo — apenas consulta API REST.
	"""

	url = f"https://pypi.org/pypi/{pkg}/json"
	# B310: valida o scheme explicitamente antes de abrir -- url e montada com
	# prefixo https:// fixo (pkg entra so no path), mas a checagem fecha a
	# classe de bug de qualquer jeito que um scheme file:/ftp:/etc pudesse entrar.
	parsed = urllib.parse.urlparse(url)
	if parsed.scheme not in ("http", "https"):
		_logger.warning("[PYPI] Scheme nao permitido para verificar '%s': %s", pkg, parsed.scheme)
		return True
	req = urllib.request.Request(url, method="HEAD")
	try:
		with urllib.request.urlopen(req, timeout=5) as resp:  # nosec B310 -- scheme validado acima
			return resp.status == 200
	except urllib.error.HTTPError as exc:
		if exc.code == 404:
			_logger.info("[PYPI] Pacote '%s' nao encontrado no PyPI (404).", pkg)
			return False
		# 5xx, 403, etc — PyPI pode estar instavel, fail-open
		_logger.info("[PYPI] Erro HTTP %d ao verificar '%s' — fail-open.", exc.code, pkg)
		return True
	except (TimeoutError, OSError) as exc:
		# Sem internet ou timeout — nao bloqueia o bundle
		_logger.info("[PYPI] Sem conectividade ao verificar '%s' (%s) — fail-open.", pkg, exc)
		return True
	except Exception as exc:
		_logger.info("[PYPI] Erro inesperado ao verificar '%s' (%s) — fail-open.", pkg, exc)
		return True


def _is_safe_package_name(pkg: str) -> bool:
	"""
	Valida nome de pacote pip antes de passar ao subprocess.
	Extrai apenas o nome base (sem versao) e verifica contra PEP 508 basico.
	Rejeita extras, URLs, paths e qualquer metacaractere.

	"""
	# Remove especificadores de versao simples: pkg==1.0, pkg>=2.0, pkg~=1.2
	base = re.split(r'[=<>!~@]', pkg)[0].strip()
	return bool(_SAFE_PKG_NAME.match(base))












_FUNCOES_GETTEXT = frozenset({"_", "ngettext", "pgettext", "npgettext"})


def chama_gettext(code: str) -> bool:
	"""
	O modulo CHAMA uma funcao de traducao? Via AST, nao por texto.

	Uma varredura textual acusa `_()` escrito dentro de docstring, comentario
	positivos em 3 acusacoes: todas mencoes em texto, nenhuma chamada.

	Erro de sintaxe devolve False: quem reporta isso e a validacao de sintaxe,
	e um NVDA-003 em cima de um arquivo que nem compila so confunde o
	diagnostico.
	"""
	try:
		arvore = ast.parse(code)
	except SyntaxError:
		return False
	for no in ast.walk(arvore):
		if (
			isinstance(no, ast.Call)
			and isinstance(no.func, ast.Name)
			and no.func.id in _FUNCOES_GETTEXT
		):
			return True
	return False


def chama_init_translation(code: str) -> bool:
	"""O modulo CHAMA initTranslation() (addonHandler.initTranslation() ou direto)? Via AST."""
	try:
		arvore = ast.parse(code)
	except SyntaxError:
		return "initTranslation(" in code
	for no in ast.walk(arvore):
		if isinstance(no, ast.Call):
			alvo = no.func
			nome = alvo.id if isinstance(alvo, ast.Name) else alvo.attr if isinstance(alvo, ast.Attribute) else ""
			if nome == "initTranslation":
				return True
	return False


class AddonBuilderError(Exception):
	"""Error while generating or packaging the add-on."""
	pass

# Campos que nunca devem aparecer no manifest.ini do addon gerado.
# sha256: calculado pelo empacotador, nunca declarado manualmente.
# configSpec: responsabilidade do codigo Python do addon, nao do manifest.
_FORBIDDEN_MANIFEST_FIELDS = frozenset({"sha256", "configspec"})
_MANIFEST_SCALAR_FIELDS = frozenset({
	"name", "summary", "description", "author", "version", "changelog",
	"minimumnvdaversion", "lasttestednvdaversion", "url", "docfilename",
})


def _triple_quote_opener(value: str) -> str | None:
	"""Devolve aspas triplas se o valor abre uma string de aspas triplas (ConfigObj), senao None."""
	for quote in ('"""', "'''"):
		if value.startswith(quote):
			return quote
	return None


def _manifest_logical_lines(code: str):
	"""Itera (numero_da_linha, linhas_fisicas, chave, valor) de cada campo do manifest.

	Um campo com valor entre aspas triplas pode ocupar varias linhas fisicas; o ConfigObj
	le tudo ate as aspas triplas de fechamento. Linhas de outro tipo (comentario, secao,
	vazia, continuacao) voltam com chave None.
	"""
	lines = code.splitlines()
	index = 0
	while index < len(lines):
		line = lines[index]
		match = re.match(r"^(\w+)\s*=\s*(.*)$", line)
		if not match or not line or line[0].isspace():
			yield index + 1, [line], None, ""
			index += 1
			continue
		key, value = match.group(1), match.group(2).strip()
		opener = _triple_quote_opener(value)
		physical = [line]
		if opener and value.find(opener, len(opener)) == -1:
			# abre aspas triplas e nao fecha na mesma linha: consome ate fechar
			end = index + 1
			while end < len(lines):
				physical.append(lines[end])
				if opener in lines[end]:
					break
				end += 1
			yield index + 1, physical, key, value
			index = end + 1
			continue
		yield index + 1, physical, key, value
		index += 1


def _is_quoted_manifest_value(value: str) -> bool:
	"""Aspas simples, duplas ou triplas: para o ConfigObj e uma string, mesmo com virgulas."""
	return bool(_triple_quote_opener(value)) or (
		len(value) >= 2 and value[0] in {'"', "'"} and value[-1] == value[0]
	)


def _manifest_scalar_errors(code: str) -> list[str]:
	"""Detecta valores que o ConfigObj do NVDA converteria em lista.

	O ConfigObj do NVDA transforma um valor SEM aspas que contem virgula numa lista, e a
	validacao ``string()`` rejeita o manifesto. Valor entre aspas simples, duplas ou
	triplas (inclusive de varias linhas, como o addonTemplate oficial gera) e uma string.
	"""
	errors: list[str] = []
	for line_number, _physical, key, value in _manifest_logical_lines(code):
		if key is None or key.casefold() not in _MANIFEST_SCALAR_FIELDS:
			continue
		if "," in value and not _is_quoted_manifest_value(value):
			errors.append(
				f"MANIFEST-001: Field '{key}' on line {line_number} "
				"contains an unquoted comma and NVDA would parse it as a list."
			)
	return errors


def _quote_for_configobj(text: str) -> str:
	"""Aspas que o ConfigObj entende para um texto de uma linha com virgula."""
	if '"' not in text:
		return f'"{text}"'
	if "'" not in text:
		return f"'{text}'"
	return f'"""{text}"""'


def _sanitize_manifest(code: str) -> str:
	"""Prepara o manifest.ini para o ConfigObj do NVDA, sem tocar no que ja esta certo.

	1. Remove campos que o NVDA nao conhece (sha256, configSpec).
	2. Valores entre aspas (simples, duplas ou triplas, de uma ou varias linhas) passam
	   byte a byte: sao strings validas, e o addonTemplate oficial gera description e
	   changelog assim.
	3. Valor de texto SEM aspas e com virgula ganha aspas (senao o ConfigObj faz lista).
	4. Valor de texto sem aspas continuado em linhas indentadas e unido numa linha.
	"""
	text_fields = {"summary", "description", "changelog", "author"}
	kept = []
	for _ln in code.splitlines():
		_m = re.match(r"^(\w+)\s*=", _ln)
		if _m and _m.group(1).lower() in _FORBIDDEN_MANIFEST_FIELDS:
			_logger.warning("[MANIFEST] Campo proibido removido: %s", _m.group(1))
			continue
		kept.append(_ln)
	code = "\n".join(kept)

	out: list[str] = []
	pending_key: str | None = None
	pending_parts: list[str] = []

	def flush() -> None:
		nonlocal pending_key, pending_parts
		if pending_key is None:
			return
		if pending_key.casefold() in text_fields:
			joined = " ".join(p.strip() for p in pending_parts if p.strip())
			joined = re.sub(r",\s*$", "", joined.strip())
			if "," in joined:
				joined = _quote_for_configobj(joined)
			out.append(f"{pending_key} = {joined}")
		else:
			out.append(f"{pending_key} = {pending_parts[0]}")
			out.extend(pending_parts[1:])
		pending_key, pending_parts = None, []

	for _number, physical, key, value in _manifest_logical_lines(code):
		if key is None:
			line = physical[0]
			if pending_key is not None and line[:1] in (" ", "\t") and line.strip():
				pending_parts.append(line.strip())  # continuacao indentada de valor sem aspas
				continue
			flush()
			out.append(line)
			continue
		flush()
		if _is_quoted_manifest_value(value):
			out.extend(physical)  # string valida: byte a byte
			continue
		pending_key, pending_parts = key, [value]
	flush()
	return "\n".join(out)


def _is_development_artifact(relative_path: str) -> bool:
	"""Retorna True para arquivos de desenvolvimento que nao integram o addon."""
	normalized = relative_path.replace("\\", "/").lstrip("/")
	parts = normalized.split("/")
	basename = parts[-1].casefold()
	development_dirs = {"tests", "test", ".pytest_cache", "__pycache__"}
	return (
		any(part.casefold() in development_dirs for part in parts[:-1])
		or basename == "conftest.py"
		or (basename.startswith("test_") and basename.endswith(".py"))
		or basename.endswith("_test.py")
		or basename in {"pytest.ini", "tox.ini", ".coverage", "coverage.xml"}
	)


# ------------------------------------------------------------------
# Helpers publicos para nome do addon
# ------------------------------------------------------------------



# ------------------------------------------------------------------
# Extracao de codigo
# ------------------------------------------------------------------








# ------------------------------------------------------------------
# Validacao de estrutura
# ------------------------------------------------------------------

# Modulos sempre disponiveis no ambiente NVDA
_NVDA_MODULES: frozenset = frozenset({
	"globalPluginHandler", "appModuleHandler", "addonHandler",
	"ui", "api", "config", "speech", "braille", "gui", "tones",
	"nvwave", "winUser", "scriptHandler", "keyboardHandler",
	"mouseHandler", "watchdog", "globalVars", "languageHandler",
	"versionInfo", "buildVersion", "logHandler", "extensionPoints",
	"NVDAObjects", "textInfos", "controlTypes", "cursorManager",
	"reviewCursor", "baseObject", "eventHandler", "inputCore",
	"sayAllHandler", "characterProcessing", "synthDriverHandler",
	"bdDetect", "hwIo", "hwPortUtils", "winKernel", "winAPI",
	"winConsoleHandler", "UIAHandler", "IAccessibleHandler",
	"JABHandler", "oleacc", "comtypes", "ctypes", "wx", "serial",
	"speechDictHandler", "brailleInput", "vision",
	# Adicionados em v1.5.0 — estavam causando falsos positivos (B3)
	"queueHandler",   # fila de eventos/anuncios do NVDA (core nativo)
	"core",           # modulo principal do NVDA (restart, callLater, etc.)
	"NVDAState",      # estado do NVDA (shouldWriteToDisk, isRunning, etc.)
	"winBindings",    # novo nome de winUser/winKernel/etc em NVDA 2026.1
	"screenCurtain",  # Screen Curtain (refatorado em 2026.1)
	# hardware I/O (braille displays)
	"ftdi2",          # FTDI USB driver (refatorado em 2026.1)
	# Adicionados em v3.2.0 — nvdaHelper e NVDAHelper sao extensoes C internas do NVDA
	"nvdaHelper",     # extensao C interna do NVDA (nvdaHelper.dll)
	"NVDAHelper",     # alias capitalizado para o mesmo modulo
	# Adicionados em v3.6.0 — nomes de pasta do NVDA confundidos com pacotes pip (NVDA-024)
	"globalPlugins",    # diretorio de plugins — nao e pacote pip
	"appModules",       # diretorio de app modules — nao e pacote pip
	"synthDrivers",     # diretorio de synth drivers — nao e pacote pip
	"brailleDisplayDrivers",  # diretorio de braille drivers — nao e pacote pip
	"installTasks",     # modulo raiz do addon — nao e pacote pip
	"nvdaBuiltin",      # modulo builtin do NVDA — nao e pacote pip
	# causando FALHA NA INSTALACAO (nao existe no PyPI). skill: lint-and-validate.
	"nvda",             # nome generico do leitor de tela — nao e pacote pip
	"pynvda",           # binding C do NVDA — nao e pacote pip externo
})

# Versao lowercase de _NVDA_MODULES para comparacao case-insensitive (v2.0.0)
_NVDA_MODULES_LOWER: frozenset = frozenset(m.lower() for m in (_NVDA_MODULES | NVDA_CORE_MODULES))
_NVDA_RUNTIME_PACKAGES_LOWER: frozenset = frozenset(m.lower() for m in NVDA_RUNTIME_PACKAGES)


def _bundled_lib_roots(addon_folder: str) -> set[str]:
	"""Nomes (minusculos) dos modulos que o proprio addon empacota em alguma pasta lib/."""
	found: set[str] = set()
	for root, dirs, _files in os.walk(addon_folder):
		if os.path.basename(root) != "lib":
			continue
		for entry in os.listdir(root):
			name = entry[:-3] if entry.endswith(".py") else entry
			if "-" not in name and not name.endswith((".dist-info", ".egg-info")):
				found.add(name.lower())
		dirs[:] = []
	return found

# Modulos stdlib disponiveis em qualquer Python 3.x
_STDLIB_MODULES: frozenset = frozenset({
	"os", "sys", "re", "json", "time", "datetime", "threading",
	"queue", "logging", "pathlib", "io", "math", "random",
	"collections", "itertools", "functools", "operator",
	"subprocess", "tempfile", "shutil", "glob", "fnmatch",
	"hashlib", "base64", "urllib", "http", "socket", "ssl",
	"struct", "array", "typing", "dataclasses", "enum",
	"abc", "contextlib", "copy", "weakref", "gc", "inspect",
	"importlib", "ast", "dis", "tokenize", "traceback",
	"warnings", "unittest", "zipfile", "tarfile", "csv",
	"configparser", "argparse", "textwrap", "string", "unicodedata",
	# Adicionados em v3.2.0 — estavam faltando, causando falsos positivos no bundler
	"webbrowser", "email", "html", "xml", "platform", "locale",
	"pprint", "pickle", "sqlite3", "concurrent", "multiprocessing",
	"gettext", "codecs", "binascii", "mimetypes",
})



def _is_known_module(root: str, bundled_roots: set) -> bool:
	# Usa _NVDA_MODULES_LOWER para comparacao case-insensitive (v3.2.0).
	# A checagem NVDA-022 passa o root em lowercase; _NVDA_MODULES tem nomes
	# mixed-case (addonHandler, globalPluginHandler, etc.) — sem .lower(), o
	# check falhava e gerava NVDA-022 falso positivo para modulos NVDA nativos.
	return (
		root.lower() in _NVDA_MODULES_LOWER
		or root in _STDLIB_MODULES
		or root in getattr(sys, "stdlib_module_names", ())
		or root in bundled_roots
		or root.startswith("_")
	)


def _validate_html_block(code: str) -> bool:
	"""
	Verifica se o codigo e HTML valido com estrutura minima (fluxos 8.2 R:b).
	Usa html.parser (stdlib) para detectar erros de parse.
	Retorna True se o conteudo parece HTML valido com ao menos uma tag estrutural.
	Retorna False se invalido ou vazio de marcacao estrutural.
	Nao executa o HTML — apenas analise textual .
	"""

	class _CheckParser(HTMLParser):
		def __init__(self):
			super().__init__()
			self.has_error = False

		def handle_starttag(self, _tag, _attrs):
			pass

		def handle_endtag(self, _tag):
			pass

		def unknown_decl(self, data: str):
			pass  # declaracoes nao-HTML nao sao erros fatais

	parser = _CheckParser()
	try:
		parser.feed(code)
		parser.close()
	except Exception:
		return False

	# Exige ao menos uma tag estrutural HTML
	return bool(re.search(
		r'<(?:html|body|div|p|h[1-6]|ul|ol|table|head)\b',
		code, re.IGNORECASE
	))


# ------------------------------------------------------------------
# Persistencia
# ------------------------------------------------------------------






def write_addon_file(addon_folder: str, dest_rel: str, code: str) -> str | None:
	"""Grava UM arquivo dentro de addon_folder, com as protecoes do NVDAStudio.

	- impede path traversal (o destino tem de ficar dentro de addon_folder);
	- sanitiza manifest.ini (valores multilinha quebram o configobj do NVDA);
	- embrulha HTML sem estrutura minima;
	- grava .py e .ini em UTF-8 com LF.

	Retorna o caminho absoluto gravado, ou None se o destino foi bloqueado.
	"""
	# startswith() sozinho tem o furo classico (CWE-22): '...\MyAddonExtra\x.py'
	# comeca com '...\MyAddon'. Compara contra a pasta + separador.
	addon_folder_norm = os.path.normpath(addon_folder)
	dest_abs = os.path.normpath(os.path.join(addon_folder, dest_rel))
	if dest_abs != addon_folder_norm and not dest_abs.startswith(addon_folder_norm + os.sep):
		_logger.warning("[AVISO] Path traversal bloqueado: %s", dest_rel)
		return None

	os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
	# manifest com valores multiline causa VdtTypeError no NVDA
	if dest_abs.lower().endswith("manifest.ini"):
		code = _sanitize_manifest(code)
	if dest_abs.lower().endswith(".html") and not _validate_html_block(code):
		if not re.search(r'<html', code, re.IGNORECASE):
			_logger.warning("[AVISO] userGuide HTML sem estrutura minima — adicionando wrapper.")
			code = (
				'<!DOCTYPE html>\n<html lang="pt">\n'
				'<head><meta charset="utf-8"><title>User Guide</title></head>\n'
				f'<body>\n{code}\n</body>\n</html>'
			)
	open_kwargs: dict = {"encoding": "utf-8"}
	if dest_abs.lower().endswith((".py", ".ini")):
		code = code.replace("\r\n", "\n").replace("\r", "\n")
		open_kwargs["newline"] = "\n"
	with open(dest_abs, "w", **open_kwargs) as f:
		f.write(code)
	log_decision(_logger, "arquivo_salvo", dest_abs)
	return dest_abs




def _collect_local_module_roots(addon_folder: str, addon_name: str) -> frozenset:
	"""
	Coleta os nomes (sem .py) de todos os arquivos Python presentes em QUALQUER
	subpasta de globalPlugins/ do addon gerado.

	Escaneia todos os subdirs (nao so o do addon_name) para cobrir o caso em que
	GeminiTranscriptor, TranscricaoGemini). Sem isso, modulos locais em pastas
	alternativas passavam pelo filtro e chegavam ao pip com falha.
	"""
	roots: set = set()
	gp = os.path.join(addon_folder, "globalPlugins")
	if not os.path.isdir(gp):
		return frozenset()
	for subdir in os.listdir(gp):
		subdir_path = os.path.join(gp, subdir)
		if not os.path.isdir(subdir_path):
			continue
		for fname in os.listdir(subdir_path):
			if fname.endswith(".py"):
				stem = fname[:-3]
				roots.add(stem)
				roots.add(stem.lower())
				roots.add(stem.replace("-", "_").lower())
	return frozenset(roots)


def bundle_addon_dependencies(
	addon_folder: str,
	packages: list[str],
	addon_name: str,
	on_package_progress=None,
	_pypi_checker=None,
) -> list[str]:
	"""
	Bundla pacotes pip em lib/ dentro do addon gerado.
	  pip install --target=<plugin_dir>/lib/ --no-compile --quiet

	Garante que o addon funcione sem que o usuario instale nada.
	O __init__.py gerado deve adicionar lib/ ao sys.path (igual ao NVDAStudio).

	Args:
		addon_folder: pasta raiz do addon (contem manifest.ini e globalPlugins/)
		packages: lista de nomes pip ex ["openai-whisper", "Pillow"]
		addon_name: nome do addon para localizar a pasta globalPlugins/<addon_name>/
		on_package_progress: callback opcional(pkg: str, status: str) chamado para
			cada pacote com status "iniciando", "ok" ou "falha".
		_pypi_checker: callable(pkg) -> bool opcional para injecao em testes.
			Default: _package_exists_on_pypi. Permite testes sem rede.

	Returns:
		Lista de pacotes instalados com sucesso.
	"""
	if not packages:
		return []

	# Coleta modulos locais do addon — nao devem ser instalados via pip (v2.0.0)
	local_roots = _collect_local_module_roots(addon_folder, addon_name)

	safe_packages: list[str] = []
	for pkg in packages:
		if not _is_safe_package_name(pkg):
			_logger.warning(
				"[AVISO] Nome de pacote rejeitado (invalido/inseguro): %r. "
				"Apenas nomes PEP 508 basicos sao aceitos.", pkg
			)
			if on_package_progress:
				on_package_progress(pkg, "ignored", "invalid or unsafe name: only plain package names are accepted")
			continue
		# em vez do nome pip correto "google-auth-oauthlib". Extrai apenas o root
		# antes do primeiro ponto para filtro E para o pip install. (v3.2.0)
		pkg_install = pkg.split(".")[0] if "." in pkg else pkg
		# Filtra modulos do NVDA, stdlib e arquivos locais do addon (v2.0.0)
		pkg_root = pkg_install.replace("-", "_").lower()
		if pkg_root in _NVDA_MODULES_LOWER or pkg_root in _STDLIB_MODULES or pkg_root in local_roots:
			_logger.info(
				"[BUNDLE] Ignorado '%s': e modulo NVDA/stdlib/local do addon, "
				"nao precisa de pip install.", pkg
			)
			if on_package_progress:
				on_package_progress(pkg, "ignored", "module from NVDA, the standard library or the add-on itself: no pip needed")
			continue
		if pkg_install != pkg:
			_logger.info(
				"[BUNDLE] Nome de pacote normalizado: '%s' -> '%s' "
				"(submodule path removido).", pkg, pkg_install
			)
		safe_packages.append(pkg_install)
	if not safe_packages:
		return []

	# Verificacao PyPI antes do pip install (v3.8.0).
	# Pacote inexistente no PyPI (nome errado ou inventado) e descartado e
	# reportado ao chamador via on_package_progress.
	# _pypi_checker injetavel para testes sem rede (default: _package_exists_on_pypi).
	_checker = _pypi_checker if _pypi_checker is not None else _package_exists_on_pypi
	verified_packages: list[str] = []
	for pkg in safe_packages:
		if _checker(pkg):
			verified_packages.append(pkg)
		else:
			_logger.warning(
				"[BUNDLE] Pacote '%s' nao encontrado no PyPI — ignorado.", pkg
			)
			if on_package_progress:
				on_package_progress(pkg, "falha", f"not found on PyPI: {pkg}")
	safe_packages = verified_packages
	if not safe_packages:
		return []

	# Localiza a pasta do plugin dentro de globalPlugins/
	# Tenta primeiro pelo nome sanitizado, depois varre o que existir
	safe_name = re.sub(r"[^\w]", "_", addon_name)
	plugin_dir = os.path.join(addon_folder, "globalPlugins", safe_name)
	if not os.path.isdir(plugin_dir):
		# Varre globalPlugins/ e pega o primeiro subdiretorio
		gp = os.path.join(addon_folder, "globalPlugins")
		if os.path.isdir(gp):
			subdirs = [d for d in os.listdir(gp)
					   if os.path.isdir(os.path.join(gp, d))]
			if subdirs:
				plugin_dir = os.path.join(gp, subdirs[0])

	lib_dir = os.path.join(plugin_dir, "lib")
	os.makedirs(lib_dir, exist_ok=True)

	# python.exe, nunca pythonw.exe: o pythonw nao tem console e o pip trava com stdout em pipe.
	def _find_python() -> str:
		return find_python() or sys.executable

	python_exe = _find_python()
	_logger.info("[BUNDLE] Usando Python: %s", python_exe)

	installed = []
	for pkg in safe_packages:
		_logger.info("[BUNDLE] Instalando %s em lib/...", pkg)
		if on_package_progress:
			on_package_progress(pkg, "iniciando")
		# O Python que executa o builder pode ser diferente do runtime embarcado
		# no NVDA.  Fixamos explicitamente CPython 3.13 + Windows x64; usar o
		# ambiente do builder como fallback poderia instalar .pyd cp311 e gerar
		# um add-on que empacota normalmente, mas falha ao ser importado pelo NVDA.
		cmd_nvda_runtime = [
			python_exe, "-m", "pip", "install", pkg,
			"--target", lib_dir, "--no-compile", "--quiet",
			"--platform", _NVDA_WHEEL_PLATFORM,
			"--python-version", _NVDA_PYTHON_VERSION,
			"--implementation", "cp",
			"--abi", _NVDA_WHEEL_ABI,
			"--only-binary", ":all:",
		]
		try:
			result = subprocess.run(
				cmd_nvda_runtime, capture_output=True, text=True, timeout=120,
				stdin=subprocess.DEVNULL,  # o stdin do servidor e o protocolo MCP
				creationflags=CREATE_NO_WINDOW,  # pip abre console no Windows
				cwd=safe_cwd(),
				env=safe_python_env(),
			)
			if result.returncode == 0:
				installed.append(pkg)
				log_decision(_logger, "bundle_ok", f"pkg={pkg} lib={lib_dir}")
				if on_package_progress:
					on_package_progress(pkg, "ok")
			else:
				_logger.warning(
					"[AVISO] Falha ao bundlar %s para CPython 3.13 win_amd64: %s",
					pkg, result.stderr[:300],
				)
				if on_package_progress:
					on_package_progress(pkg, "falha", result.stderr[:300])
		except OSError as exc:
			# WinError 740 (requer elevacao) ou executavel nao encontrado
			_logger.warning("[AVISO] bundle pip falhou com OSError para %s: %s. "
							"Pacote precisara ser instalado manualmente.", pkg, exc)
			if on_package_progress:
				on_package_progress(pkg, "falha", str(exc)[:200])
		except subprocess.TimeoutExpired:
			_logger.warning("[AVISO] Timeout ao bundlar %s. "
							"Pacote precisara ser instalado manualmente.", pkg)
			if on_package_progress:
				on_package_progress(pkg, "falha", "timeout (120s)")

	_logger.info("[OK] %d/%d pacotes bundlados em %s", len(installed), len(packages), lib_dir)
	return installed


def package_addon(addon_folder: str, output_path: str | None = None) -> str:
	"""
	Empacota a pasta do addon em um arquivo .nvda-addon (zip renomeado).

	Estrutura correta dentro do ZIP (exigida pelo NVDA):
		manifest.ini
		globalPlugins/
		  nomeAddon/
			__init__.py

	O arcname e calculado relativo a addon_folder (nao ao seu pai),
	garantindo que os arquivos fiquem na raiz do ZIP sem prefixo de pasta.

	Args:
		addon_folder: Caminho da pasta com os arquivos do addon.
		output_path: Caminho de saida. Se None, salva ao lado da pasta.

	Returns:
		Caminho do arquivo .nvda-addon gerado.
	"""
	if not os.path.isdir(addon_folder):
		raise AddonBuilderError(f"[ERROR] Folder not found: {addon_folder}")

	# Ultima fronteira antes da distribuicao: fluxos baseados em artifact_dir
	# nao passam por save_addon_files(), portanto o manifesto precisa ser
	# normalizado aqui tambem. O pacote nunca pode depender de qual caminho da
	# interface foi usado para chegar ao empacotador.
	manifest_path = os.path.join(addon_folder, "manifest.ini")
	if os.path.isfile(manifest_path):
		try:
			with open(manifest_path, encoding="utf-8", errors="replace") as manifest_file:
				manifest_content = manifest_file.read()
			manifest_content = _sanitize_manifest(manifest_content)
			manifest_errors = _manifest_scalar_errors(manifest_content)
			if manifest_errors:
				raise AddonBuilderError("[ERROR] " + " | ".join(manifest_errors))
			with open(manifest_path, "w", encoding="utf-8", newline="\n") as manifest_file:
				manifest_file.write(manifest_content)
		except OSError as exc:
			raise AddonBuilderError(f"[ERROR] Failed to prepare manifest.ini: {exc}") from exc

	zip_path = output_path or (addon_folder.rstrip("/\\") + ".nvda-addon")

	with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
		ignored_dirs = {
			".git", ".factory", ".droid", ".pytest_cache", "__pycache__", "tests",
			"test",
		}
		for root, dirs, files in os.walk(addon_folder):
			dirs[:] = [directory for directory in dirs if directory not in ignored_dirs]
			for file in files:
				if file.endswith((".pyc", ".nvda-addon", ".zip")):
					continue
				full_path = os.path.join(root, file)
				# Base e addon_folder: arcname fica relativo ao conteudo da pasta,
				# sem incluir o nome da pasta no ZIP.
				# Exemplo: addon_folder/manifest.ini -> manifest.ini (raiz do ZIP)
				# Exemplo: addon_folder/globalPlugins/x/__init__.py -> globalPlugins/x/__init__.py
				arcname = os.path.relpath(full_path, addon_folder).replace("\\", "/")
				if _is_development_artifact(arcname):
					continue
				zf.write(full_path, arcname)

	_logger.info("[OK] Addon empacotado: %s", zip_path)
	return zip_path


# Simbolos removidos, descontinuados ou movidos para winBindings.* (NVDA 2026.1+), conforme
# user_docs/en/changes.md do NVDA (API Breaking Changes e Deprecations). "SM_" e prefixo.
_NVDA_WIN_LEGACY_SYMBOLS: dict[str, frozenset[str]] = {
	"winKernel": frozenset({
		"DUPLICATE_SAME_ACCESS", "GENERIC_READ", "GENERIC_WRITE", "PROCESS_QUERY_INFORMATION",
		"PROCESS_TERMINATE", "PROCESS_ALL_ACCESS", "PROCESS_VM_OPERATION", "PROCESS_VM_READ",
		"PROCESS_VM_WRITE", "PROCESS_INFORMATION", "STARTUPINFO", "STARTUPINFOW", "advapi32",
		"kernel32", "FILETIME", "SYSTEMTIME", "TIME_ZONE_INFORMATION",
	}),
	"winUser": frozenset({
		"GUITHREADINFO", "HWINEVENTHOOK", "WINEVENTPROC", "WNDCLASSEXW", "WNDPROC", "PAINTSTRUCT",
		"user32", "HardwareInput", "Input", "KeyBdInput", "MouseInput", "NMHdrStruct", "INPUT_MOUSE",
		"INPUT_KEYBOARD", "KEYEVENTF_KEYUP", "KEYEVENTF_UNICODE", "Input_I", "PUL",
	}),
	"winGDI": frozenset({"user32", "GdiplusStartupInput", "GdiplusStartupOutput"}),
	"wincon": frozenset({
		"COORD", "CONSOLE_SCREEN_BUFFER_INFO", "CONSOLE_SELECTION_INFO", "CHAR_INFO", "PHANDLER_ROUTINE",
	}),
}


def _is_legacy_win_symbol(module: str, symbol: str) -> bool:
	if module == "winUser" and symbol.startswith("SM_"):
		return True
	return symbol in _NVDA_WIN_LEGACY_SYMBOLS.get(module, frozenset())


def _plugin_dirs(addon_folder: str) -> list[str]:
	"""Pastas com codigo de ponto de entrada do addon, para as checagens por arquivo.

	globalPlugins/: cada pasta de plugin (e subpacotes). Demais pontos de entrada
	(appModules/, synthDrivers/, ...): a propria pasta (arquivos soltos) e subpacotes.
	Dependencias bundladas (lib/) e caches ficam de fora.
	"""
	found: list[str] = []
	for area in ENTRY_POINT_DIRS:
		area_dir = os.path.join(addon_folder, area)
		if not os.path.isdir(area_dir):
			continue
		for root, dirs, _files in os.walk(area_dir):
			dirs[:] = sorted(d for d in dirs if d not in ("lib", "__pycache__"))
			if root != area_dir or area != "globalPlugins":
				found.append(root)
	return found


# ------------------------------------------------------------------
# Validadores determinÃ­sticos auxiliares — E14..E19
# Cada funcao recebe o caminho da pasta do addon e retorna list[str]
# de problemas no formato "CODIGO: descricao".
# Chamadas por validate_addon_structure() antes do retorno final.
# nenhuma funcao executa o codigo do addon.
# ------------------------------------------------------------------


def _check_event_handlers(addon_folder: str) -> list[str]:
	"""
	E14 — NVDA-001: funcoes event_* com parametro nextHandler que nunca chamam nextHandler().

	Logica AST:
	- Para cada .py em globalPlugins/ (exceto lib/)
	- Encontra funcoes cujo nome comeca com "event_" E tem "nextHandler" nos parametros
	- Se o corpo da funcao nao contem uma chamada a nextHandler() -> reporta NVDA-001
	- Excecao: funcoes que so chamam super().event_*() sem nextHandler() ainda sao reportadas
	  porque o super() nao propaga o nextHandler para a cadeia de handlers.
	"""
	problems: list[str] = []

	for pdir_path in _plugin_dirs(addon_folder):
		for py_file in os.listdir(pdir_path):
			if not py_file.endswith(".py"):
				continue
			full_path = os.path.join(pdir_path, py_file)
			try:
				with open(full_path, encoding="utf-8", errors="replace") as fh:
					src = fh.read()
			except OSError:
				continue
			# Filtragem rapida antes de parsear AST
			if "event_" not in src or "nextHandler" not in src:
				continue
			try:
				tree = ast.parse(src, filename=py_file)
			except SyntaxError:
				continue
			for node in ast.walk(tree):
				if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
					continue
				if not node.name.startswith("event_"):
					continue
				# Verifica se nextHandler esta nos parametros da funcao
				param_names = [a.arg for a in node.args.args]
				if "nextHandler" not in param_names:
					continue
				# Verifica se nextHandler() e chamado em algum lugar do corpo
				_called = False
				for _child in ast.walk(node):
					if isinstance(_child, ast.Call):
						func = _child.func
						# nextHandler() — chamada direta
						if isinstance(func, ast.Name) and func.id == "nextHandler":
							_called = True
							break
				if not _called:
					problems.append(
						f"NVDA-001: {py_file}: line {node.lineno}: "
						f"function '{node.name}' takes a nextHandler parameter but never calls "
						f"nextHandler() — other handlers in the chain will not be notified."
						f"Add nextHandler() at the end of the function."
					)
	return problems


def _check_script_descriptions(addon_folder: str) -> list[str]:
	"""
	E15 — NVDA-008: funcoes decoradas com @script sem kwarg 'description'.

	Logica AST:
	- Para cada .py em globalPlugins/ (exceto lib/)
	- Encontra funcoes com decorator @script
	- Verifica se o decorator tem o kwarg 'description'
	- Se nao tiver -> reporta NVDA-008
	  Scripts sem description ficam invisiveis no dialogo de gestos de entrada do NVDA.
	"""
	problems: list[str] = []

	for pdir_path in _plugin_dirs(addon_folder):
		for py_file in os.listdir(pdir_path):
			if not py_file.endswith(".py"):
				continue
			full_path = os.path.join(pdir_path, py_file)
			try:
				with open(full_path, encoding="utf-8", errors="replace") as fh:
					src = fh.read()
			except OSError:
				continue
			if "@script" not in src:
				continue
			try:
				tree = ast.parse(src, filename=py_file)
			except SyntaxError:
				continue
			for node in ast.walk(tree):
				if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
					continue
				for deco in node.decorator_list:
					# @script(description=...) — decorator com argumentos
					if isinstance(deco, ast.Call):
						deco_name = ""
						if isinstance(deco.func, ast.Name):
							deco_name = deco.func.id
						elif isinstance(deco.func, ast.Attribute):
							deco_name = deco.func.attr
						if deco_name != "script":
							continue
						# Verifica se ha kwarg 'description'
						kwarg_names = [kw.arg for kw in deco.keywords]
						if "description" not in kwarg_names:
							problems.append(
								f"NVDA-008: {py_file}: line {node.lineno}: "
								f"@script on function '{node.name}' without a 'description' kwarg — "
								f"the script will be invisible in NVDA's Input Gestures dialog. "
								f"Add: @script(gesture='...', description=_('Description'))."
							)
					# @script sem parenteses — tambem invalido (nao ha como ter description)
					elif isinstance(deco, ast.Name) and deco.id == "script":
						problems.append(
							f"NVDA-008: {py_file}: line {node.lineno}: "
							f"@script without arguments on function '{node.name}' — "
							f"use @script(gesture='...', description=_('Description'))."
						)
	return problems


def _check_reserved_gestures(addon_folder: str) -> list[str]:
	"""
	E16 — NVDA-009: uso de gestures reservados pelo NVDA core.

	Logica regex/texto:
	- Para cada .py em globalPlugins/ (exceto lib/)
	- Busca strings que correspondam a gestures de _NVDA_CORE_GESTURES
	- Se encontrar -> reporta NVDA-009 com o gesture especifico
	  Redefinir gestures do core pode quebrar comandos globais do NVDA para o usuario.
	"""
	problems: list[str] = []

	# Regex que captura qualquer string entre aspas contendo "kb:nvda+"
	_gesture_re = re.compile(r'["\'](kb(?:\((?:desktop|laptop)\))?:[^"\']+)["\']', re.IGNORECASE)

	for pdir_path in _plugin_dirs(addon_folder):
		for py_file in os.listdir(pdir_path):
			if not py_file.endswith(".py"):
				continue
			full_path = os.path.join(pdir_path, py_file)
			try:
				with open(full_path, encoding="utf-8", errors="replace") as fh:
					src = fh.read()
			except OSError:
				continue
			for match in _gesture_re.finditer(src):
				gesture = match.group(1).lower()
				if _normalize_gesture(gesture) in _NVDA_CORE_GESTURES:
					# Calcula numero de linha da ocorrencia
					lineno = src[: match.start()].count("\n") + 1
					problems.append(
						f"NVDA-009: {py_file}: line {lineno}: "
						f"gesture '{gesture}' is reserved by NVDA core — "
						f"redefining this shortcut breaks global NVDA commands. "
						f"Choose a different gesture for this script."
					)
	return problems



def _check_dialog_accessibility(addon_folder: str) -> list[str]:
	"""E21 — WX-A11Y-004: Dialogos wx sem StdDialogButtonSizer ou tecla Escape.

	wx.Dialog sem StdDialogButtonSizer e sem handler de tecla Escape
	deixa usuarios de teclado presos no dialogo sem poder fecha-lo.
	Verifica via heuristica de texto (presenca de padroes).
	"""
	problems: list[str] = []

	for pdir_path in _plugin_dirs(addon_folder):
		for py_file in os.listdir(pdir_path):
			if not py_file.endswith(".py"):
				continue
			full_path = os.path.join(pdir_path, py_file)
			try:
				with open(full_path, encoding="utf-8", errors="replace") as fh:
					src = fh.read()
			except OSError:
				continue
			has_dialog = bool(re.search(
				r"class\s+\w+Dialog|wx\.Dialog\(",
				src, re.IGNORECASE,
			))
			if not has_dialog:
				continue
			has_sizer = "StdDialogButtonSizer" in src or "CreateButtonSizer" in src
			has_escape = bool(re.search(
				r"WXK_ESCAPE|wx\.ID_CANCEL|EVT_CHAR_HOOK.*ESCAPE|"
				r"EVT_KEY_DOWN.*ESCAPE|\.Bind\(.*EVT_CLOSE",
				src, re.IGNORECASE,
			))
			if not has_sizer and not has_escape:
				problems.append(
					f"WX-A11Y-004: {py_file}: "
					f"wx dialog without StdDialogButtonSizer or an "
					f"Escape key handler — keyboard users can get "
					f"stuck, unable to close it. Add "
					f"StdDialogButtonSizer or Bind(EVT_CHAR_HOOK) for Escape."
				)
	return problems

def _check_translatable_strings(addon_folder: str) -> list[str]:
	"""
	E17 — NVDA-019: chamadas a _() sem comentario '# Translators:' na linha anterior.

	Logica texto linha a linha:
	- Para cada .py em globalPlugins/ (exceto lib/)
	- Se uma linha contem _(" mas a linha ANTERIOR nao e um comentario '# Translators:'
	  (ou '# translators:' — case-insensitive)
	  -> reporta NVDA-019 com arquivo e numero da linha
	- Ignora linhas que sao comentarios ou estao em strings de documentacao (heuristica simples).
	  O comentario Translators: e obrigatorio para o Poedit extrair a string para traducao.
	"""
	problems: list[str] = []

	# Heuristica para detectar inicio de docstring multiline (nao perfeita, mas adequada)
	_docstring_re = re.compile(r'^\s*("""|\'\'\').*$')

	for pdir_path in _plugin_dirs(addon_folder):
		for py_file in os.listdir(pdir_path):
			if not py_file.endswith(".py"):
				continue
			full_path = os.path.join(pdir_path, py_file)
			try:
				with open(full_path, encoding="utf-8", errors="replace") as fh:
					lines = fh.readlines()
			except OSError:
				continue
			in_docstring = False
			for i, line in enumerate(lines):
				stripped = line.strip()
				# Alternancia de docstring (heuristica basica)
				if '"""' in stripped or "'''" in stripped:
					# Conta ocorrencias: numero impar significa que entramos/saimos
					triple_dq = stripped.count('"""')
					triple_sq = stripped.count("'''")
					if (triple_dq % 2 == 1) or (triple_sq % 2 == 1):
						in_docstring = not in_docstring
				if in_docstring:
					continue
				# Ignora linhas de comentario
				if stripped.startswith("#"):
					continue
				# Detecta _(" ou _(' na linha
				if '_("' not in line and "_('" not in line:
					continue
				# Verifica se a linha anterior e um comentario Translators:
				prev_line = lines[i - 1].strip() if i > 0 else ""
				if not (prev_line.startswith("#") and "translators:" in prev_line.lower()):
					problems.append(
						f"NVDA-019: {py_file}: line {i + 1}: "
						f"call to _() without '# Translators: ...' on the previous line — "
						f"Poedit will not extract this string for translation. "
						f"Add '# Translators: Short description' above the line."
					)
	return problems


def _linhas_cobertas_por_string(src: str) -> set[int]:
	"""Numeros de linha (1-based) que caem dentro de um token STRING.

	Fail-open: em erro de sintaxe devolve conjunto vazio. Um arquivo que nao
	tokeniza ja e reportado por outro degrau, melhor que por este -- nao cabe
	a esta funcao converter erro de sintaxe em falso NVDA-021.
	"""
	try:
		toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
	except (tokenize.TokenError, SyntaxError, IndentationError):
		return set()
	cobertas: set[int] = set()
	for tok in toks:
		if tok.type == tokenize.STRING:
			cobertas.update(range(tok.start[0], tok.end[0] + 1))
	return cobertas


def _check_indentation_style(addon_folder: str) -> list[str]:
	"""
	E18 — NVDA-021: uso de espacos em vez de TABs para indentacao.

	Logica texto:
	- Para cada .py em globalPlugins/ (exceto lib/)
	- Se uma linha comeca com 4 espacos em vez de TAB -> reporta NVDA-021
	- Apenas a primeira ocorrencia por arquivo e suficiente para alertar o desenvolvedor.
	  O NVDA e o padrÃ£o NVDA core usam TABs — misturar espacos e TABs causa IndentationError.
	"""
	problems: list[str] = []

	for pdir_path in _plugin_dirs(addon_folder):
		for py_file in os.listdir(pdir_path):
			if not py_file.endswith(".py"):
				continue
			full_path = os.path.join(pdir_path, py_file)
			try:
				with open(full_path, encoding="utf-8", errors="replace") as fh:
					lines = fh.readlines()
			except OSError:
				continue
			# 4.20.0 -- linhas cobertas por STRING nao sao indentacao.
			#
			# A checagem era puramente textual e acusava prosa dentro de docstring
			# que e texto dentro do docstring de CONTRATO. As 21 linhas com espaco
			# do arquivo estavam TODAS dentro de strings; a indentacao de codigo era
			# 100% TAB e o arquivo compilava. Portao reprovando codigo correto e a
			# classe de defeito mais cara deste projeto.
			#
			# Mesma consciencia de strings que normalizar_indentacao() ja usa para
			# CONVERTER -- so que aqui para ACUSAR: os dois lados do mesmo contrato
			# precisam concordar sobre o que e indentacao.
			linhas_em_string = _linhas_cobertas_por_string("".join(lines))
			for i, line in enumerate(lines):
				# Detecta linha que comeca com 4 ou mais espacos (nao TAB)
				# e nao e uma linha em branco ou comentario de nivel 0
				if line.startswith("    ") and not line.startswith("\t"):
					if (i + 1) in linhas_em_string:
						continue
					problems.append(
						f"NVDA-021: {py_file}: line {i + 1}: "
						f"space indentation detected — NVDA's coding standard uses TABs. Spaces work in an "
						f"add-on as long as a file does not mix both; this is a style note."
					)
					# Apenas primeira ocorrencia por arquivo
					break
	return problems



def _check_private_symbol_imports(addon_folder: str) -> list[str]:
	"""E20 — NVDA-026: imports de simbolos privados (_prefix) do NVDA.

	Simbolos com prefixo _ sao privados e podem mudar sem aviso
	entre versoes do NVDA. Importa-los quebra o addon em updates.

	Usa AST para detectar `from modulo import _simbolo` em qualquer
	arquivo .py do addon. Ignora imports relativos (`.modulo`),
	modulos do proprio addon e stdlib — foco apenas em modulos NVDA.
	"""
	problems: list[str] = []

	# Nomes de modulo que indicam origem NVDA (case-insensitive)
	_NVDA_MODULE_INDICATORS = frozenset({
		"scriptHandler", "globalCommands", "inputCore",
		"speech", "braille", "NVDAObjects", "appModuleHandler",
		"globalPluginHandler", "synthDriverHandler", "bdDetect",
		"gui", "config", "api", "ui", "winUser", "winKernel",
		"winGDI", "eventHandler", "logHandler", "addonHandler",
		"tones", "nvwave", "keyboardHandler", "mouseHandler",
		"textInfos", "controlTypes", "cursorManager",
		"reviewCursor", "vision", "comtypes",
	})

	for pdir_path in _plugin_dirs(addon_folder):
		for py_file in os.listdir(pdir_path):
			if not py_file.endswith(".py"):
				continue
			full_path = os.path.join(pdir_path, py_file)
			try:
				with open(full_path, encoding="utf-8", errors="replace") as fh:
					src = fh.read()
			except OSError:
				continue
			try:
				tree = ast.parse(src)
			except SyntaxError:
				continue
			for node in ast.walk(tree):
				if isinstance(node, ast.ImportFrom):
					if node.level is not None and node.level > 0:
						continue  # relative import, safe
					mod = (node.module or "").split(".")[0]
					if mod.lower() not in _NVDA_MODULE_INDICATORS:
						continue
					for alias in node.names:
						if alias.name.startswith("_"):
							problems.append(
								f"NVDA-026: {py_file} line {node.lineno}: "
								f"'{alias.name}' imported from NVDA module '{mod}' "
								f"— private symbol (_ prefix) — breaks with "
								f"NVDA updates. Use the public API."
							)
	return problems

def _check_wx_accessibility(addon_folder: str) -> list[str]:
	"""
	E19 — WX-A11Y-001/002/003: widgets wx sem atributos de acessibilidade.

	Logica regex/texto (nao AST completo — analise heuristica por presenca de padroes):

	WX-A11Y-001: arquivo usa wx.Button( mas nao tem label= nem .SetName( em
	  nenhum lugar -> widgets sem nome acessivel sao inutilizaveis por
	  real, fonte citada wxpython-specialist.agent.md exige label= no Button
	  como fix primario -- SetName() mantido como complemento, nao mais o
	  unico sinal aceito).

	WX-A11Y-003: arquivo usa EVT_LEFT_DOWN mas nao tem EVT_CHAR_HOOK nem EVT_KEY_DOWN
	  -> eventos apenas de mouse sem equivalente de teclado sao inacessiveis.

	Cada regra gera no maximo um problema por arquivo para evitar spam no relatorio.
	"""
	problems: list[str] = []

	for pdir_path in _plugin_dirs(addon_folder):
		for py_file in os.listdir(pdir_path):
			if not py_file.endswith(".py"):
				continue
			full_path = os.path.join(pdir_path, py_file)
			try:
				with open(full_path, encoding="utf-8", errors="replace") as fh:
					src = fh.read()
			except OSError:
				continue

			# WX-A11Y-001: wx.Button sem label= nem .SetName(
			if "wx.Button(" in src and "label=" not in src and ".SetName(" not in src:
				problems.append(
					f"WX-A11Y-001: {py_file}: "
					f"wx.Button() found without label= or .SetName() — "
					f"buttons without an accessible name are announced only as 'Button' "
					f"by screen readers. Primary fix (official source): "
					f"wx.Button(parent, label=_('Readable name'))."
				)

			# WX-A11Y-003: EVT_LEFT_DOWN sem equivalente de teclado
			if (
				"EVT_LEFT_DOWN" in src
				and "EVT_CHAR_HOOK" not in src
				and "EVT_KEY_DOWN" not in src
			):
				problems.append(
					f"WX-A11Y-003: {py_file}: "
					f"Bind(EVT_LEFT_DOWN) without a keyboard equivalent (EVT_CHAR_HOOK or EVT_KEY_DOWN) — "
					f"action reachable only by mouse. Add Bind(EVT_CHAR_HOOK, ...) "
					f"or Bind(EVT_KEY_DOWN, ...) for keyboard support."
				)
	return problems



def _check_all_nvda_fallbacks(addon_folder: str, manifest_fields: dict) -> list[str]:
	"""Fallback validation for ALL 33 NVDA rules without structural fallback."""
	problems: list[str] = []

	all_py: list[tuple[str, str]] = []
	for plugin_area in ["globalPlugins", "appModules", "synthDrivers", "brailleDisplayDrivers"]:
		area_dir = os.path.join(addon_folder, plugin_area)
		if not os.path.isdir(area_dir):
			continue
		for root, dirs, files in os.walk(area_dir):
			dirs[:] = [d for d in dirs if d != "lib"]
			for fname in files:
				if fname.endswith(".py"):
					full = os.path.join(root, fname)
					try:
						with open(full, encoding="utf-8", errors="replace") as fh:
							code = fh.read()
						all_py.append((os.path.relpath(full, addon_folder), code))
					except OSError:
						continue

	def _tree(source: str) -> ast.Module | None:
		try:
			return ast.parse(source)
		except SyntaxError:
			return None

	def _call_name(node: ast.Call) -> str:
		func = node.func
		if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
			return f"{func.value.id}.{func.attr}"
		if isinstance(func, ast.Attribute):
			return func.attr
		return func.id if isinstance(func, ast.Name) else ""

	# NVDA-002: apenas chamadas reais em módulo que participa da UI do NVDA.
	for rel, code in all_py:
		tree = _tree(code)
		calls = [_call_name(node) for node in ast.walk(tree) if isinstance(node, ast.Call)] if tree else []
		ui_module = "globalPluginHandler" in code or "appModuleHandler" in code
		if ui_module and "time.sleep" in calls and "threading" not in code:
			problems.append(f"NVDA-002: {rel}: time.sleep() blocks the main thread. Use threading.Thread + wx.CallAfter.")
		if ui_module and any(call in {"requests.get", "requests.post", "requests.put", "requests.delete"} for call in calls) and "threading" not in code:
			problems.append(f"NVDA-002: {rel}: synchronous HTTP blocks the main thread. Use threading.Thread.")

	# NVDA-005: Formato de versao
	version = manifest_fields.get("version", "")
	if version and not re.match(r"^\d+\.\d+(\.\d+)?$", version):
		problems.append(
			f"NVDA-005: manifest.ini: version='{version}' has an invalid format. "
			f"The Add-on Store accepts major.minor or major.minor.patch."
		)

	# NVDA-006: Monkey-patching
	for rel, code in all_py:
		tree = _tree(code)
		if tree is None or "extensionPoints" in code:
			continue
		imported_modules = {
			alias.asname or alias.name.split(".")[0]
			for node in tree.body if isinstance(node, ast.Import)
			for alias in node.names
		}
		patches = [
			node for node in ast.walk(tree) if isinstance(node, (ast.Assign, ast.AnnAssign))
			and isinstance(node.value, ast.Lambda)
		]
		for patch_node in patches:
			targets = patch_node.targets if isinstance(patch_node, ast.Assign) else [patch_node.target]
			if any(
				isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
				and target.value.id in imported_modules
				and not (target.value.id == "builtins" and target.attr == "_")
				for target in targets
			):
				problems.append(f"NVDA-006: {rel}: possible monkey-patching. Use extension points.")
				break

	# NVDA-010: UI update sem wx.CallAfter
	for rel, code in all_py:
		tree = _tree(code)
		calls = [_call_name(node) for node in ast.walk(tree) if isinstance(node, ast.Call)] if tree else []
		if "threading.Thread" in calls:
			if "ui.message" in calls and "wx.CallAfter" not in calls:
				problems.append(f"NVDA-010: {rel}: ui.message() in a thread without wx.CallAfter().")
			if "SetLabel" in calls and "wx.CallAfter" not in calls:
				problems.append(f"NVDA-010: {rel}: .SetLabel() in a thread without wx.CallAfter().")

	# NVDA-011: Driver sem check()
	for rel, code in all_py:
		tree = _tree(code)
		for class_node in ast.walk(tree) if tree else []:
			if not isinstance(class_node, ast.ClassDef):
				continue
			bases = {
				base.id if isinstance(base, ast.Name) else base.attr
				for base in class_node.bases if isinstance(base, (ast.Name, ast.Attribute))
			}
			if bases.intersection({"SynthDriver", "BrailleDisplayDriver"}) and not any(
				isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == "check"
				for item in class_node.body
			):
				problems.append(f"NVDA-011: {rel}: driver without a check() method.")
				break

	# NVDA-012: except: bare
	for rel, code in all_py:
		tree = _tree(code)
		if tree and any(isinstance(node, ast.ExceptHandler) and node.type is None for node in ast.walk(tree)):
			problems.append(f"NVDA-012: {rel}: bare except:. Specify the exception.")

	# NVDA-013: API version range
	min_nvda = manifest_fields.get("minimumNVDAVersion", "")
	if min_nvda and parse_version_tuple(min_nvda) < (2019, 3, 0):
		problems.append(f"NVDA-013: manifest.ini: minimumNVDAVersion={min_nvda} is below the minimum.")
	last_nvda = manifest_fields.get("lastTestedNVDAVersion", "")
	if min_nvda and last_nvda and parse_version_tuple(min_nvda) > parse_version_tuple(last_nvda):
		problems.append(
			f"NVDA-013: manifest.ini: minimumNVDAVersion={min_nvda} is greater than "
			f"lastTestedNVDAVersion={last_nvda}; the minimum must be less than or equal to the last tested version."
		)

	# NVDA-015: config.conf.spec ausente
	#
	# TINHAM configSpec.py. A checagem era por ARQUIVO, entao um addon bem
	# arquitetado -- spec num modulo proprio, consumo espalhado em
	# settings_panel.py, client.py, qa/service.py -- levava um aviso por
	# arquivo mandando 'Crie configSpec.py', arquivo que ja existia ao lado.
	#
	# addon MULTI-ARQUIVO (14 disparos em multi-arquivo, 0 em arquivo unico)
	# -- ou seja, punia exatamente a classe de addon que o projeto ja tem
	# mais dificuldade de fazer convergir.
	#
	# A spec e do ADDON, nao do arquivo: basta existir em UM lugar. A
	# verificacao passa a olhar o conjunto antes de reportar qualquer arquivo.
	_tem_config_spec = any(
		"config.conf.spec" in code or "configSpec" in code
		or os.path.basename(rel).lower() == "configspec.py"
		for rel, code in all_py
	)
	if not _tem_config_spec:
		for rel, code in all_py:
			# config.conf["audio"], ["speech"]... sao secoes do PROPRIO NVDA (configSpec.py dele):
			# ler delas nao pede spec do addon. So conta quem usa uma secao propria.
			own_sections = sorted({
				section for section in re.findall(r"config\.conf\[\s*['\"](\w+)['\"]", code)
				if section not in NVDA_CONFIG_SECTIONS
			})
			if own_sections:
				problems.append(
					f"NVDA-015: {rel}: uses its own config.conf section(s) {', '.join(own_sections)} "
					f"without config.conf.spec. Register the defaults with config.conf.spec[...]."
				)

	# NVDA-016: shouldWriteToDisk ausente
	for rel, code in all_py:
		tree = _tree(code)
		write_calls: list[ast.Call] = []
		for call_node in ast.walk(tree) if tree else []:
			if not isinstance(call_node, ast.Call) or _call_name(call_node) != "open":
				continue
			mode_node = call_node.args[1] if len(call_node.args) > 1 else next(
				(keyword.value for keyword in call_node.keywords if keyword.arg == "mode"), None,
			)
			if isinstance(mode_node, ast.Constant) and isinstance(mode_node.value, str) and any(
				flag in mode_node.value for flag in ("w", "a", "x", "+")
			):
				write_calls.append(call_node)
		# Escritas em diretório temporário/workspace de build e escritas já
		# submetidas ao callback humano não são persistência de configuração.
		guarded_or_ephemeral = any(
			marker in code for marker in (
				"shouldWriteToDisk", "tempfile", "workdir", "permission_callback",
			)
		)
		if write_calls and not guarded_or_ephemeral:
			problems.append(f"NVDA-016: {rel}: disk write without shouldWriteToDisk().")

	# NVDA-018: minimumNVDAVersion < 2019.3
	if min_nvda and parse_version_tuple(min_nvda) < (2019, 3, 0):
		problems.append(f"NVDA-018: manifest.ini: minimumNVDAVersion={min_nvda} < 2019.3.0.")

	# NVDA-020: Import re-export
	for rel, code in all_py:
		tree = _tree(code)
		if tree and any(
			isinstance(node, ast.ImportFrom) and node.module == "NVDAObjects"
			and any(alias.name == "IAccessible" for alias in node.names)
			for node in ast.walk(tree)
		):
			problems.append(f"NVDA-020: {rel}: from NVDAObjects import IAccessible. Use from NVDAObjects.IAccessible import IAccessible.")

	# NVDA-028 não é um erro de compatibilidade: Optional/Union continuam
	# suportados no Python do NVDA. Modernização de estilo pertence ao lint e
	# não pode invalidar um pacote funcional.

	# NVDA-029: CRLF
	for rel, code in all_py:
		if "\r\n" in code:
			problems.append(f"NVDA-029: {rel}: CRLF line endings. Use LF (\\n).")

	# NVDA-030: __init__ sem super().__init__(*args, **kwargs)
	for rel, code in all_py:
		tree = _tree(code)
		for cls in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)) if tree else []:
			if cls.name not in {"GlobalPlugin", "AppModule"}:
				continue
			initializer = next((node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == "__init__"), None)
			if initializer and not any(
				isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
				and node.func.attr == "__init__" and isinstance(node.func.value, ast.Call)
				and isinstance(node.func.value.func, ast.Name) and node.func.value.func.id == "super"
				for node in ast.walk(initializer)
			):
				problems.append(f"NVDA-030: {rel}: __init__ without super().__init__(*args, **kwargs).")
				break

	# NVDA-031: SynthDriver sem cancel()
	for rel, code in all_py:
		tree = _tree(code)
		for cls in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)) if tree else []:
			bases = {base.id if isinstance(base, ast.Name) else base.attr for base in cls.bases if isinstance(base, (ast.Name, ast.Attribute))}
			if "SynthDriver" in bases and not any(isinstance(node, ast.FunctionDef) and node.name == "cancel" for node in cls.body):
				problems.append(f"NVDA-031: {rel}: SynthDriver without cancel().")
				break

	# NVDA-032: Extension point sem unregister
	for rel, code in all_py:
		if ".register(" in code and ("extensionPoints" in code or "filter_speechSequence" in code):
			if ".unregister(" not in code:
				problems.append(f"NVDA-032: {rel}: .register() without .unregister() in terminate().")

	# NVDA-033: event_NVDAObject_init em GlobalPlugin
	for rel, code in all_py:
		tree = _tree(code)
		if tree and any(
			isinstance(cls, ast.ClassDef) and cls.name == "GlobalPlugin"
			and any(isinstance(node, ast.FunctionDef) and node.name == "event_NVDAObject_init" for node in cls.body)
			for cls in ast.walk(tree)
		):
			problems.append(f"NVDA-033: {rel}: event_NVDAObject_init in GlobalPlugin. It only works in AppModule.")

	# NVDA-034: AppModule self-voicing sem sleepMode
	for rel, code in all_py:
		if "class AppModule" in code and ("self.voicing" in code.lower() or "selfVoicing" in code):
			if "sleepMode" not in code:
				problems.append(f"NVDA-034: {rel}: self-voicing AppModule without sleepMode = True.")

	# NVDA-035: SynthDriver sem pause()
	for rel, code in all_py:
		tree = _tree(code)
		for cls in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)) if tree else []:
			bases = {base.id if isinstance(base, ast.Name) else base.attr for base in cls.bases if isinstance(base, (ast.Name, ast.Attribute))}
			if "SynthDriver" in bases and not any(isinstance(node, ast.FunctionDef) and node.name == "pause" for node in cls.body):
				problems.append(f"NVDA-035: {rel}: SynthDriver without pause().")
				break

	# NVDA-036: SynthDriver sem speak()
	for rel, code in all_py:
		tree = _tree(code)
		for cls in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)) if tree else []:
			bases = {base.id if isinstance(base, ast.Name) else base.attr for base in cls.bases if isinstance(base, (ast.Name, ast.Attribute))}
			if "SynthDriver" in bases and not any(isinstance(node, ast.FunctionDef) and node.name == "speak" for node in cls.body):
				problems.append(f"NVDA-036: {rel}: SynthDriver without speak().")
				break

	# NVDA-037: BrailleDisplayDriver sem campos obrigatorios
	for rel, code in all_py:
		tree = _tree(code)
		for cls in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)) if tree else []:
			bases = {base.id if isinstance(base, ast.Name) else base.attr for base in cls.bases if isinstance(base, (ast.Name, ast.Attribute))}
			if "BrailleDisplayDriver" not in bases:
				continue
			missing = []
			attributes = {target.id for node in cls.body if isinstance(node, (ast.Assign, ast.AnnAssign)) for target in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(target, ast.Name)}
			methods = {node.name for node in cls.body if isinstance(node, ast.FunctionDef)}
			if "numCols" not in attributes:
				missing.append("numCols")
			if "display" not in methods:
				missing.append("display()")
			if "isThreadSafe" not in attributes:
				missing.append("isThreadSafe")
			if missing:
				problems.append(f"NVDA-037: {rel}: BrailleDisplayDriver missing: {', '.join(missing)}.")
			break

	# NVDA-038: SynthDriver sem supportedNotifications
	for rel, code in all_py:
		tree = _tree(code)
		for cls in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)) if tree else []:
			bases = {base.id if isinstance(base, ast.Name) else base.attr for base in cls.bases if isinstance(base, (ast.Name, ast.Attribute))}
			attributes = {target.id for node in cls.body if isinstance(node, (ast.Assign, ast.AnnAssign)) for target in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(target, ast.Name)}
			if "SynthDriver" in bases and "supportedNotifications" not in attributes:
				problems.append(f"NVDA-038: {rel}: SynthDriver without supportedNotifications.")
				break

	# NVDA-039: AppModules duplicados
	app_modules_dir = os.path.join(addon_folder, "appModules")
	if os.path.isdir(app_modules_dir):
		app_py_files = [f for f in os.listdir(app_modules_dir) if f.endswith(".py")]
		if len(app_py_files) > 1:
			codes = {}
			for f in app_py_files:
				try:
					with open(os.path.join(app_modules_dir, f), encoding="utf-8", errors="replace") as fh:
						codes[f] = fh.read()
				except OSError:
					continue
			seen: dict[str, str] = {}
			for f, c in codes.items():
				body = re.sub(r"#.*", "", c)
				body = re.sub(r"\s+", " ", body).strip()
				if body in seen:
					problems.append(f"NVDA-039: appModules/: {f} and {seen[body]} are identical. Use registerExecutableWithAppModule().")
				else:
					seen[body] = f

	# NVDA-040: wwahost sem heranca correta
	for rel, code in all_py:
		if "wwahost" in rel.lower():
			if "class AppModule" in code and "nvdaBuiltin.appModules.wwahost" not in code:
				problems.append(f"NVDA-040: {rel}: wwahost AppModule does not inherit from nvdaBuiltin.appModules.wwahost.AppModule.")

	# NVDA-042 (ngettext para plural) nao e checado: nao ha como saber, so pelo texto, se um
	# placeholder como {drive} ou {count} e uma quantidade; a regra ficou so como orientacao.

	# NVDA-043: brailleTables sem [brailleTables] no manifest
	manifest_path = os.path.join(addon_folder, "manifest.ini")
	if os.path.isfile(manifest_path):
		try:
			with open(manifest_path, encoding="utf-8", errors="replace") as fh:
				mraw = fh.read()
			if os.path.isdir(os.path.join(addon_folder, "brailleTables")) and "[brailleTables]" not in mraw:
				problems.append("NVDA-043: brailleTables/ exists but manifest.ini has no [brailleTables].")
		except OSError:
			pass

	# NVDA-044: symbols-*.dic sem [symbolDictionaries]
	if os.path.isfile(manifest_path):
		try:
			with open(manifest_path, encoding="utf-8", errors="replace") as fh:
				mraw = fh.read()
			has_sym = False
			loc_dir = os.path.join(addon_folder, "locale")
			if os.path.isdir(loc_dir):
				for _root, _dirs, files in os.walk(loc_dir):
					if any(f.startswith("symbols-") and f.endswith(".dic") for f in files):
						has_sym = True
						break
			if has_sym and "[symbolDictionaries]" not in mraw:
				problems.append("NVDA-044: symbols-*.dic exists but manifest.ini has no [symbolDictionaries].")
		except OSError:
			pass

	# NVDA-045: gestures.ini sem [gestureRemaps]
	if os.path.isfile(manifest_path):
		try:
			with open(manifest_path, encoding="utf-8", errors="replace") as fh:
				mraw = fh.read()
			has_ges = False
			loc_dir = os.path.join(addon_folder, "locale")
			if os.path.isdir(loc_dir):
				for _root, _dirs, files in os.walk(loc_dir):
					if "gestures.ini" in files:
						has_ges = True
						break
			if has_ges and "[gestureRemaps]" not in mraw:
				problems.append("NVDA-045: gestures.ini exists but manifest.ini has no [gestureRemaps].")
		except OSError:
			pass

	# NVDA-046: speechDicts sem [speechDictionaries]
	if os.path.isfile(manifest_path):
		try:
			with open(manifest_path, encoding="utf-8", errors="replace") as fh:
				mraw = fh.read()
			if os.path.isdir(os.path.join(addon_folder, "speechDicts")) and "[speechDictionaries]" not in mraw:
				problems.append("NVDA-046: speechDicts/ exists but manifest.ini has no [speechDictionaries].")
		except OSError:
			pass

	# (test_e36, GeminiMultimodal): esta checagem so procurava "wx.MessageDialog"
	# -- codigo gerado usando "wx.MessageBox" (mesma violacao de acessibilidade,
	# API wx diferente) passava batido aqui, e a unica linha de defesa virava
	# convergir.
	for rel, code in all_py:
		tree = _tree(code)
		calls = [_call_name(node) for node in ast.walk(tree) if isinstance(node, ast.Call)] if tree else []
		if "wx.MessageDialog" in calls:
			problems.append(f"NVDA-049: {rel}: wx.MessageDialog is discouraged: gui.message.MessageDialog is the NVDA dialog API (it announces itself and handles focus).")
		if "wx.MessageBox" in calls:
			problems.append(f"NVDA-049: {rel}: wx.MessageBox is discouraged: gui.message.MessageDialog is the NVDA dialog API (it announces itself and handles focus).")

	# NVDA-050: NVDAObject overlay herda de base
	for rel, code in all_py:
		tree = _tree(code)
		if tree and any(
			isinstance(cls, ast.ClassDef)
			and any(isinstance(base, ast.Name) and base.id == "NVDAObject" for base in cls.bases)
			for cls in ast.walk(tree)
		):
			problems.append(f"NVDA-050: {rel}: overlay class inherits from the base NVDAObject. Use IAccessible/UIA/Window/JABObject.")

	# NVDA-052: simbolos de winUser/winKernel/winGDI/wincon removidos, descontinuados ou movidos
	# para winBindings (user_docs/en/changes.md do NVDA: API Breaking Changes e Deprecations).
	# So acusa o simbolo, nunca o modulo inteiro: winUser.getForegroundWindow() e
	# winKernel.LCIDToLocaleName() continuam validos.
	for rel, code in all_py:
		tree = _tree(code)
		if tree is None:
			continue
		for node in ast.walk(tree):
			module = symbol = ""
			if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
				module, symbol = node.value.id, node.attr
			elif isinstance(node, ast.ImportFrom) and node.module in _NVDA_WIN_LEGACY_SYMBOLS:
				for alias in node.names:
					if _is_legacy_win_symbol(node.module, alias.name):
						problems.append(
							f"NVDA-052: {rel}: line {node.lineno}: {node.module}.{alias.name} was "
							f"removed, deprecated or moved to winBindings (NVDA's changes.md)."
						)
				continue
			if module in _NVDA_WIN_LEGACY_SYMBOLS and _is_legacy_win_symbol(module, symbol):
				problems.append(
					f"NVDA-052: {rel}: line {getattr(node, 'lineno', 0)}: {module}.{symbol} was removed, "
					f"deprecated or moved to winBindings (NVDA's changes.md)."
				)

	# NVDA-053: SAPI 4/5 32-bit voices
	for rel, code in all_py:
		tree = _tree(code)
		if tree and any(
			isinstance(node, (ast.Assign, ast.AnnAssign))
			and isinstance(node.value, ast.Constant)
			and isinstance(node.value.value, str)
			and node.value.value.lower() == "sapi4"
			for node in ast.walk(tree)
		):
			problems.append(f"NVDA-053: {rel}: legacy sapi4 usage. Use sapi4_32 for 32-bit voices (no audio ducking support).")

	# NVDA-054: typing_extensions removida no NVDA 2026.1
	for rel, code in all_py:
		tree = _tree(code)
		if tree and any(
			(isinstance(node, ast.Import) and any(alias.name == "typing_extensions" for alias in node.names))
			or (isinstance(node, ast.ImportFrom) and node.module == "typing_extensions")
			for node in ast.walk(tree)
		):
			problems.append(f"NVDA-054: {rel}: typing_extensions usage. Remove it and use native Python 3.13 support in NVDA 2026.1+.")

	return problems

class _Assinatura:
	"""Assinatura de uma funcao/metodo do addon, no que interessa a NVDA-063."""

	__slots__ = ("nome", "arquivo", "linha", "posicionais", "kwonly",
				 "obrigatorios", "tem_varargs", "tem_kwargs")

	def __init__(self, nome, arquivo, linha, posicionais, kwonly,
				 obrigatorios, tem_varargs, tem_kwargs):
		self.nome = nome
		self.arquivo = arquivo
		self.linha = linha
		self.posicionais = posicionais
		self.kwonly = kwonly
		self.obrigatorios = obrigatorios
		self.tem_varargs = tem_varargs
		self.tem_kwargs = tem_kwargs

	@classmethod
	def de_funcao(cls, no, arquivo: str, metodo: bool) -> "_Assinatura":
		a = no.args
		posicionais = [arg.arg for arg in (a.posonlyargs + a.args)]
		if metodo and posicionais:
			# self/cls e preenchido pelo proprio Python na chamada ligada --
			# conta-lo faria toda chamada parecer faltar um argumento.
			posicionais = posicionais[1:]
		n_com_default = len(a.defaults)
		if n_com_default:
			obrigatorios = list(posicionais[: len(posicionais) - n_com_default])
		else:
			obrigatorios = list(posicionais)
		kwonly = [arg.arg for arg in a.kwonlyargs]
		# kw_defaults tem SEMPRE o mesmo tamanho de kwonlyargs (None onde
		# nao ha default) -- strict=True documenta e protege a invariante.
		for arg, padrao in zip(a.kwonlyargs, a.kw_defaults, strict=True):
			if padrao is None:
				obrigatorios.append(arg.arg)
		return cls(
			nome=no.name, arquivo=arquivo, linha=no.lineno,
			posicionais=posicionais, kwonly=kwonly, obrigatorios=obrigatorios,
			tem_varargs=a.vararg is not None, tem_kwargs=a.kwarg is not None,
		)

	@property
	def aceitos(self) -> set:
		return set(self.posicionais) | set(self.kwonly)


def _indexar_definicoes_do_addon(pdir_path: str) -> tuple[dict, dict]:
	"""Mapeia o que cada modulo do addon DEFINE.

	Devolve (classes, funcoes):
	  classes[modulo][Classe][metodo] = _Assinatura
	  funcoes[modulo][funcao]         = _Assinatura
	`modulo` e o nome do arquivo sem .py ("__init__" para o ponto de entrada).
	"""
	classes: dict = {}
	funcoes: dict = {}

	for py_file in sorted(os.listdir(pdir_path)):
		if not py_file.endswith(".py"):
			continue
		full_path = os.path.join(pdir_path, py_file)
		try:
			with open(full_path, encoding="utf-8", errors="replace") as fh:
				src = fh.read()
			tree = ast.parse(src, filename=py_file)
		except (OSError, SyntaxError):
			continue
		mod = py_file[: -len(".py")]
		classes.setdefault(mod, {})
		funcoes.setdefault(mod, {})
		for no in tree.body:
			if isinstance(no, ast.ClassDef):
				metodos: dict = {}
				for filho in no.body:
					if isinstance(filho, (ast.FunctionDef, ast.AsyncFunctionDef)):
						# @staticmethod nao tem self/cls implicito -- tratar como
						# "metodo" (que sempre descarta o 1o posicional) reprova
						# uma chamada self.metodo(x) valida em Python so porque
						# ela nao "sobra" um argumento pro parametro que na
						# corrigiu o proprio codigo, correto, pra calar um
						# falso positivo daqui.
						e_estatico = any(
							isinstance(d, ast.Name) and d.id == "staticmethod"
							for d in filho.decorator_list
						)
						if _decorador_muda_a_chamada(filho):
							continue
						metodos[filho.name] = _Assinatura.de_funcao(filho, py_file, metodo=not e_estatico)
				classes[mod][no.name] = metodos
			elif isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)):
				if _decorador_muda_a_chamada(no):
					continue
				funcoes[mod][no.name] = _Assinatura.de_funcao(no, py_file, metodo=False)
	return classes, funcoes


# Decoradores que NAO mudam a assinatura de chamada (ou que o NVDA documenta): o resto
# (property, cached_property, functools.wraps proprios...) faz o nome deixar de ser a
# funcao escrita, e conferir a chamada contra ela acusaria um addon correto.
_DECORADORES_QUE_PRESERVAM_A_CHAMADA = frozenset({"staticmethod", "classmethod", "script"})


def _reachable_python_files(addon_folder: str) -> set[str]:
	"""Arquivos .py que o NVDA carrega: os pontos de entrada e tudo que eles importam de forma relativa.

	Um import quebrado so impede o carregamento se o arquivo for alcancado a partir de um ponto de
	entrada (globalPlugins/<n>/__init__.py, appModules/<app>.py, synthDrivers/..., ...).
	"""
	reached: set[str] = set()
	queue: list[str] = []
	for area in ENTRY_POINT_DIRS:
		area_dir = os.path.join(addon_folder, area)
		if not os.path.isdir(area_dir):
			continue
		for entry in sorted(os.listdir(area_dir)):
			full = os.path.join(area_dir, entry)
			if area == "globalPlugins":
				full = os.path.join(full, "__init__.py")
			elif os.path.isdir(full):
				full = os.path.join(full, "__init__.py")
			if full.endswith(".py") and os.path.isfile(full):
				queue.append(full)
	while queue:
		current = queue.pop()
		key = os.path.normcase(current)
		if key in reached:
			continue
		reached.add(key)
		try:
			with open(current, encoding="utf-8", errors="replace") as handle:
				tree = ast.parse(handle.read())
		except (OSError, SyntaxError):
			continue
		base = os.path.dirname(current)
		for node in ast.walk(tree):
			if not isinstance(node, ast.ImportFrom) or node.level < 1:
				continue
			folder = base
			for _ in range(node.level - 1):
				folder = os.path.dirname(folder)
			targets = [node.module] if node.module else [alias.name for alias in node.names]
			for target in targets:
				path = os.path.join(folder, *target.split("."))
				for candidate in (path + ".py", os.path.join(path, "__init__.py")):
					if os.path.isfile(candidate):
						queue.append(candidate)
	return reached


def _relative_imports_at_load(code: str) -> list[str]:
	"""Modulos irmaos importados com `from .x import ...` quando o modulo CARREGA.

	Via AST: ignora o que so parece import (texto dentro de string ou docstring, como os exemplos
	de um guia) e o que fica dentro de funcoes e classes (import tardio nao impede o carregamento).
	"""
	try:
		tree = ast.parse(code)
	except SyntaxError:
		return []
	found: list[str] = []

	def visit(body: list[ast.stmt]) -> None:
		for stmt in body:
			if isinstance(stmt, ast.ImportFrom) and stmt.level == 1 and stmt.module:
				found.append(stmt.module.split(".")[0])
			elif isinstance(stmt, (ast.If, ast.For, ast.While, ast.With)):
				visit(stmt.body)
				visit(getattr(stmt, "orelse", []))
			elif isinstance(stmt, ast.Try):
				visit(stmt.body)
				for handler in stmt.handlers:
					visit(handler.body)
				visit(stmt.orelse)
				visit(stmt.finalbody)

	visit(tree.body)
	return found


def _expoe_classe_de_plugin(code: str) -> bool:
	"""O modulo define ou importa/atribui GlobalPlugin ou AppModule (o nome que o NVDA procura)."""
	nomes = {"GlobalPlugin", "AppModule"}
	try:
		arvore = ast.parse(code)
	except SyntaxError:
		return "class GlobalPlugin" in code or "class AppModule" in code
	for no in ast.walk(arvore):
		if isinstance(no, ast.ClassDef) and no.name in nomes:
			return True
		if isinstance(no, (ast.Import, ast.ImportFrom)):
			if any((alias.asname or alias.name.split(".")[-1]) in nomes for alias in no.names):
				return True
			if any(alias.name == "*" for alias in no.names) if isinstance(no, ast.ImportFrom) else False:
				return True  # `from .modulo import *`: o nome pode vir de la
		if isinstance(no, ast.Assign) and any(isinstance(t, ast.Name) and t.id in nomes for t in no.targets):
			return True
	return False


def _decorador_muda_a_chamada(no: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
	for decorador in no.decorator_list:
		alvo = decorador.func if isinstance(decorador, ast.Call) else decorador
		nome = alvo.id if isinstance(alvo, ast.Name) else alvo.attr if isinstance(alvo, ast.Attribute) else ""
		if nome not in _DECORADORES_QUE_PRESERVAM_A_CHAMADA:
			return True
	return False


def _conferir_chamada(chamada: ast.Call, alvo: _Assinatura, arquivo: str) -> list[str]:
	"""Compara UMA chamada com a definicao que ela realmente atinge."""
	# f(*args) ou f(**kwargs): o conteudo so existe em runtime. Calar e a
	if any(isinstance(a, ast.Starred) for a in chamada.args):
		return []
	if any(kw.arg is None for kw in chamada.keywords):
		return []

	problemas: list[str] = []
	onde = f"{alvo.arquivo}:{alvo.linha}"
	assinatura_txt = ", ".join(alvo.posicionais + alvo.kwonly) or "(none)"

	if not alvo.tem_kwargs:
		for kw in chamada.keywords:
			if kw.arg not in alvo.aceitos:
				problemas.append(
					f"NVDA-063: {arquivo}: line {chamada.lineno}: call to "
					f"{alvo.nome}() passes the argument '{kw.arg}', which the definition at "
					f"{onde} does not accept (parameters: {assinatura_txt}). The caller and the "
					f"definition disagree -- align both sides."
				)

	if not alvo.tem_varargs and len(chamada.args) > len(alvo.posicionais):
		problemas.append(
			f"NVDA-063: {arquivo}: line {chamada.lineno}: call to {alvo.nome}() passes "
			f"{len(chamada.args)} positional argument(s), and the definition at {onde} "
			f"accepts {len(alvo.posicionais)} (parameters: {assinatura_txt})."
		)

	if not problemas:
		fornecidos = set(alvo.posicionais[: len(chamada.args)])
		fornecidos |= {kw.arg for kw in chamada.keywords}
		faltando = [nome for nome in alvo.obrigatorios if nome not in fornecidos]
		if faltando:
			problemas.append(
				f"NVDA-063: {arquivo}: line {chamada.lineno}: call to {alvo.nome}() does not "
				f"pass the required argument(s) {', '.join(faltando)} demanded "
				f"by the definition at {onde} (parameters: {assinatura_txt})."
			)
	return problemas


def _check_cross_module_signatures(addon_folder: str) -> list[str]:
	"""
	E24 -- NVDA-063: chamador e definicao discordam ENTRE arquivos do addon.

	Todas as outras 62 regras olham UM arquivo por vez, e por isso nenhuma
	via o defeito que mais custou ate agora: cada arquivo perfeito sozinho,
	__init__.py chamava proofread(text, model, api_key, on_done, on_error)
	-- assinatura que ele mesmo declarava num comentario de contrato -- e
	openai_service.py definia proofread(self, text, callback). O addon
	carregava, registrava os atalhos, e morria de TypeError na primeira
	tecla, engolido pelo proprio except Exception do addon.

	So resolve chamada cujo alvo e INEQUIVOCO -- nas outras, cala:
	  A. modulo.Classe().metodo(...)  (modulo irmao via `from . import X`)
	  B. Classe().metodo(...)         (classe local ou `from .X import C`)
	  C. modulo.funcao(...)           (funcao de modulo irmao)
	  D. self.metodo(...)             (metodo definido na propria classe)

	Nunca adivinha o tipo de uma variavel: `obj = fabrica(); obj.metodo(x)`
	aponta, aponta com os dois lados na mensagem.

	le e parseia texto; nao importa nem executa nada do addon.
	"""
	problems: list[str] = []

	for pdir_path in _plugin_dirs(addon_folder):
		classes, funcoes = _indexar_definicoes_do_addon(pdir_path)
		if not classes and not funcoes:
			continue

		for py_file in sorted(os.listdir(pdir_path)):
			if not py_file.endswith(".py"):
				continue
			full_path = os.path.join(pdir_path, py_file)
			try:
				with open(full_path, encoding="utf-8", errors="replace") as fh:
					src = fh.read()
				tree = ast.parse(src, filename=py_file)
			except (OSError, SyntaxError):
				continue
			mod_atual = py_file[: -len(".py")]

			# O que os imports relativos ligam a que.
			modulos_irmaos: set = set()
			classe_por_nome: dict = {}
			for no in ast.walk(tree):
				if not isinstance(no, ast.ImportFrom) or not no.level:
					continue
				if no.module is None:
					for alias in no.names:
						if alias.name in classes:
							modulos_irmaos.add(alias.asname or alias.name)
				elif no.module in classes:
					for alias in no.names:
						if alias.name in classes.get(no.module, {}):
							classe_por_nome[alias.asname or alias.name] = (no.module, alias.name)
			for nome_classe in classes.get(mod_atual, {}):
				classe_por_nome.setdefault(nome_classe, (mod_atual, nome_classe))

			# self.metodo(...) precisa saber em que classe o codigo esta.
			classe_da_linha: dict = {}
			for no in tree.body:
				if isinstance(no, ast.ClassDef):
					fim = getattr(no, "end_lineno", no.lineno) or no.lineno
					for linha in range(no.lineno, fim + 1):
						classe_da_linha[linha] = no.name

			for no in ast.walk(tree):
				if not isinstance(no, ast.Call) or not isinstance(no.func, ast.Attribute):
					continue
				metodo = no.func.attr
				recept = no.func.value
				alvo = None

				if isinstance(recept, ast.Call):
					construtor = recept.func
					# A. modulo.Classe().metodo(...)
					if (
						isinstance(construtor, ast.Attribute)
						and isinstance(construtor.value, ast.Name)
						and construtor.value.id in modulos_irmaos
					):
						alvo = classes.get(construtor.value.id, {}).get(
							construtor.attr, {}
						).get(metodo)
					# B. Classe().metodo(...)
					elif isinstance(construtor, ast.Name) and construtor.id in classe_por_nome:
						mod_c, nome_c = classe_por_nome[construtor.id]
						alvo = classes.get(mod_c, {}).get(nome_c, {}).get(metodo)
				# C. modulo.funcao(...)
				elif isinstance(recept, ast.Name) and recept.id in modulos_irmaos:
					alvo = funcoes.get(recept.id, {}).get(metodo)
				# D. self.metodo(...)
				elif isinstance(recept, ast.Name) and recept.id == "self":
					nome_classe = classe_da_linha.get(no.lineno)
					if nome_classe:
						alvo = classes.get(mod_atual, {}).get(nome_classe, {}).get(metodo)

				if alvo is not None:
					problems.extend(_conferir_chamada(no, alvo, py_file))

	return problems


def validate_addon_structure(addon_folder: str) -> list[str]:
	"""
	Smoke test estrutural do addon gerado.

	Verifica sem executar codigo :
	- manifest.ini na raiz com campos obrigatorios
	- globalPlugins/ com arquivo Python
	- Classe GlobalPlugin presente
	- addonHandler.initTranslation() presente (NVDA-003)
	- terminate() presente (NVDA-004)
	- Pasta doc/ presente (userGuide.html)
	- event_* com nextHandler ignorado (NVDA-001) via _check_event_handlers()
	- @script sem description (NVDA-008) via _check_script_descriptions()
	- Gestures reservados do NVDA core (NVDA-009) via _check_reserved_gestures()
	- _() sem # Translators: comment (NVDA-019) via _check_translatable_strings()
	- Indentacao com espacos em vez de TABs (NVDA-021) via _check_indentation_style()
	- Chamador e definicao discordando entre arquivos (NVDA-063) via _check_cross_module_signatures()
	- Widgets wx sem acessibilidade (WX-A11Y-001/002/003) via _check_wx_accessibility()
	- Imports de simbolos privados (NVDA-026) via _check_private_symbol_imports()
	- Dialogos sem Escape/StdDialogButtonSizer (WX-A11Y-004) via _check_dialog_accessibility()

	Retorna lista de problemas (vazia = estrutura OK).
	Usado pelo servidor MCP (addon_validar, addon_gravar) para devolver os problemas ao Claude.
	analisa texto — nao importa nem executa nenhum modulo gerado.
	"""
	problems: list[str] = []

	if not os.path.isdir(addon_folder):
		return [f"STRUCTURE-000: Add-on folder not found: {addon_folder}"]

	manifest_fields: dict[str, str] = {}

	# 1. manifest.ini na raiz
	manifest_path = os.path.join(addon_folder, "manifest.ini")
	if not os.path.isfile(manifest_path):
		problems.append("STRUCTURE-001: manifest.ini missing at the add-on root.")
	else:
		try:
			with open(manifest_path, encoding="utf-8", errors="replace") as fh:
				manifest_content = fh.read()
			problems.extend(_manifest_scalar_errors(manifest_content))
			for line in manifest_content.splitlines():
				if "=" in line and not line.strip().startswith("#"):
					key, _, value = line.partition("=")
					manifest_fields[key.strip()] = value.strip().strip('"').strip("'")
			for campo in ["name", "author", "version", "minimumNVDAVersion", "lastTestedNVDAVersion"]:
				if campo not in manifest_content:
					problems.append(
						f"STRUCTURE-002: Field '{campo}' missing from manifest.ini."
					)
			min_nvda = manifest_fields.get("minimumNVDAVersion", "")
			last_tested = manifest_fields.get("lastTestedNVDAVersion", "")
			if min_nvda and parse_version_tuple(min_nvda) < parse_version_tuple(PROJECT_MIN_NVDA):
				problems.append(
					f"POLICY-001: minimumNVDAVersion = {min_nvda} is below the project's official baseline "
					f"({PROJECT_MIN_NVDA}). Remove legacy compatibility."
				)
			if last_tested and parse_version_tuple(last_tested) < parse_version_tuple(PROJECT_LAST_TESTED_NVDA):
				problems.append(
					f"POLICY-002: lastTestedNVDAVersion = {last_tested} is below the project's official baseline "
					f"({PROJECT_LAST_TESTED_NVDA}). Update the manifest."
				)
		except Exception as exc:
			problems.append(f"STRUCTURE-002: Error reading manifest.ini: {exc}")

	# 2. globalPlugins/ existe e tem Python
	gp_dir = os.path.join(addon_folder, "globalPlugins")
	if not os.path.isdir(gp_dir):
		# appModules/, synthDrivers/ etc. sao pontos de entrada validos sozinhos:
		# so reclama quando NENHUMA pasta de ponto de entrada existe.
		# Um addon pode ser so dados (voz, dicionario, tabela braille: ex. Acapela TTS Voices): se ha
		# conteudo alem de manifest/doc/locale, nao e erro nao ter codigo de entrada.
		_meta = {"manifest.ini", "doc", "locale", "readme.md", "readme.html", "license", "license.txt", "copying.txt"}
		_so_metadados = all(
			entry.lower() in _meta or entry.startswith(".") for entry in os.listdir(addon_folder)
		)
		if _so_metadados and not any(os.path.isdir(os.path.join(addon_folder, d)) for d in ENTRY_POINT_DIRS):
			problems.append(
				"STRUCTURE-003: globalPlugins/ folder missing (and no other "
				"entry-point folder: appModules/, synthDrivers/, brailleDisplayDrivers/)."
			)
	else:
		py_files: list[str] = []
		for root, dirs, files in os.walk(gp_dir):
			dirs[:] = [d for d in dirs if d != "lib"]  # ignora dependencias bundladas
			for fname in files:
				if fname.endswith(".py"):
					py_files.append(os.path.join(root, fname))
		# Quando existe globalPlugins/<Addon>/__init__.py, o __init__.py na raiz
		# e apenas marcador de pacote. O formato legado diretamente na raiz so
		# vale quando nao ha um subdiretorio de plugin real.
		plugin_subdirs_com_init = [
			d for d in os.listdir(gp_dir)
			if os.path.isdir(os.path.join(gp_dir, d))
			and os.path.isfile(os.path.join(gp_dir, d, "__init__.py"))
		]

		if not py_files:
			problems.append("STRUCTURE-004: No .py file found in globalPlugins/.")
		else:
			# B6: detecta multiplas pastas de plugin (cada uma com __init__.py)
			if len(plugin_subdirs_com_init) > 1:
				nomes = ", ".join(plugin_subdirs_com_init)
				problems.append(
					f"STRUCTURE-007: Multiple plugin folders with __init__.py: {nomes}. "
					f"NVDA would load two GlobalPlugin classes at the same time — shortcut conflict. "
					f"Merge the code into a single globalPlugins/UniqueName/ folder."
				)


		# STRUCTURE-008: Pasta de plugin sem __init__.py — NVDA nunca carrega.
		# Detecta subpastas de globalPlugins/ que tem .py mas nao tem __init__.py.
		# Root cause: MediaTranscriber gerou module_1.py sem __init__.py —
		# o addon foi instalado mas nunca carregou (sem menu, sem atalhos).
		for _sub in os.listdir(gp_dir):
			_sub_path = os.path.join(gp_dir, _sub)
			if not os.path.isdir(_sub_path):
				continue
			_has_init = os.path.isfile(os.path.join(_sub_path, "__init__.py"))
			_has_other_py = any(
				f.endswith(".py") and f != "__init__.py"
				for f in os.listdir(_sub_path)
			)
			if _has_other_py and not _has_init:
				problems.append(
					f"STRUCTURE-008: Folder globalPlugins/{_sub}/ has .py files "
					f"but no __init__.py. NVDA only loads __init__.py as the "
					f"GlobalPlugin — module_1.py, services and other modules are "
					f"ignored. Rename the main file to __init__.py or "
					f"create __init__.py with from .module_1 import *."
				)

		for py_path in py_files:
			fname = os.path.basename(py_path)
			try:
				with open(py_path, encoding="utf-8", errors="replace") as fh:
					code = fh.read()
			except Exception as exc:
				_logger.debug("[DEBUG] Ignorando arquivo problematico: %s", exc)
				continue

			# STRUCTURE-005, NVDA-003, NVDA-004: obrigatorios APENAS no __init__.py
			# PRINCIPAL do addon (globalPlugins/<AddonName>/__init__.py), nao em
			# QUALQUER __init__.py da arvore. Modulos de suporte (gmail_service.py,
			# settings_panel.py, ai_runner.py, summarizer_service.py, etc.) nao sao
			# GlobalPlugins — nunca terao GlobalPlugin, initTranslation nem
			# terminate. Checar nesses arquivos gera falsos positivos que
			# confundem o usuario sem indicar nenhum problema real.
			#
			# AssistenteLeituraGemini): `fname == "__init__.py"` sozinho bate em
			# QUALQUER __init__.py da arvore (via os.walk em py_files acima),
			# nao so o principal -- um addon com subpacotes legitimos
			# (busca_web/__init__.py, resumo/__init__.py, perguntas/__init__.py,
			# historico/__init__.py) gerou 5 falsos positivos identicos de
			# STRUCTURE-005/NVDA-003/NVDA-004 (1 por __init__.py de subpacote),
			# mesmo com o __init__.py principal 100% correto (GlobalPlugin,
			# initTranslation, terminate, tudo presente). Mesma classe de causa
			# raiz do bug ja corrigido pra STRUCTURE-009 (subpacotes nao eram
			# reconhecidos la tambem). Fix: so aplica essas 3 regras quando o
			# __init__.py esta em globalPlugins/ diretamente (fixture de teste
			# simplificada, sem subpasta do addon -- ainda coberto por
			# retrocompatibilidade) OU um nivel DIRETO abaixo (o normal:
			# globalPlugins/<AddonName>/__init__.py). NUNCA 2+ niveis abaixo
			# (globalPlugins/<AddonName>/<subpacote>/__init__.py), que e
			# exatamente o padrao que causava o falso positivo.
			_py_dir = os.path.normpath(os.path.dirname(py_path))
			_gp_dir_norm = os.path.normpath(gp_dir)
			_e_init_principal = fname == "__init__.py" and (
				(_py_dir == _gp_dir_norm and not plugin_subdirs_com_init)
				or os.path.dirname(_py_dir) == _gp_dir_norm
			)
			# NVDA-003 em MODULO AUXILIAR: gettext sem inicializacao.
			#
			# A regra sempre disse "modulo que usa gettext sem chamar
			# addonHandler.initTranslation()", mas a implementacao so olhava o
			# __init__.py principal. Um settings_panel.py que chama _("Chave de
			# API") sem initTranslation() levanta NameError na hora em que o
			# usuario abre o painel -- e o addon parece simplesmente nao ter
			# configuracao.
			#
			# Nao da para deixar isso pro ruff: code_sandbox declara `_` e os
			# irmaos como builtins justamente para nao acusar F821 no addon
			# inteiro (senao todo addon correto seria reprovado). Silenciado
			# ali, o defeito tem que ser visto aqui.
			#
			_usa_gettext = chama_gettext(code)
			if (
				not _e_init_principal
				and _usa_gettext
				and not chama_init_translation(code)
				and "import gettext" not in code
			):
				problems.append(
					f"NVDA-003: {fname}: uses gettext (_(), ngettext...) without calling "
					f"addonHandler.initTranslation(). The strings of this module are looked up in NVDA's "
					f"own translations, not in the add-on's locale/ files."
				)

			if _e_init_principal:
				# O NVDA procura o NOME GlobalPlugin/AppModule no modulo: definido aqui ou importado
				# de um irmao (ponto de entrada fino, como no addon AbsoluteWindows) e a mesma coisa.
				if not _expoe_classe_de_plugin(code):
					problems.append(
						f"STRUCTURE-005: {fname}: GlobalPlugin or AppModule class missing."
					)
				# initTranslation so e exigido de quem usa gettext (o proprio _ depende dele).
				if _usa_gettext and not chama_init_translation(code) and "import gettext" not in code:
					problems.append(
						f"NVDA-003: {fname}: uses gettext (_(), ngettext...) but addonHandler.initTranslation() "
						f"is never called: its strings are looked up in NVDA's translations, not in the "
						f"add-on's locale/ files."
					)
				if "def terminate" not in code:
					problems.append(
						f"NVDA-004: {fname}: terminate() method missing."
					)

	# STRUCTURE-009: imports relativos sem modulo correspondente.
	# Para cada pasta de plugin, verifica se todos os `from .modulo import`
	# tem um .py correspondente na mesma pasta.
	# Causa raiz do bug do GmailSummarizer: gmail_service.py importava
	# gmail_oauth.py que nunca foi gerado — NVDA silenciava o erro e
	# o plugin inteiro deixava de ser carregado.
	_alcancaveis = _reachable_python_files(addon_folder)
	for pdir_path in _plugin_dirs(addon_folder):
		pdir = os.path.relpath(pdir_path, addon_folder).replace(os.sep, "/")
		module_names = {
			f[:-3]
			for f in os.listdir(pdir_path)
			if f.endswith(".py")
		}
		# Subpacotes (pasta/__init__.py) tambem satisfazem `from .X import Y` --
		# e url/ como subpacotes legitimos, e o check antigo (so .py solto)
		# gerava 3 falsos positivos de STRUCTURE-009 num addon estruturalmente correto.
		module_names |= {
			d
			for d in os.listdir(pdir_path)
			if os.path.isdir(os.path.join(pdir_path, d))
			and os.path.isfile(os.path.join(pdir_path, d, "__init__.py"))
		}
		for py_file in os.listdir(pdir_path):
			if not py_file.endswith(".py"):
				continue
			# So um modulo que o NVDA realmente carrega pode impedir o carregamento: pasta de dados ou
			# codigo copiado e nunca importado (ex.: uma copia do fonte do NVDA) nao conta.
			if os.path.normcase(os.path.join(pdir_path, py_file)) not in _alcancaveis:
				continue
			try:
				with open(
					os.path.join(pdir_path, py_file),
					encoding="utf-8", errors="replace",
				) as _fh:
					_src = _fh.read()
			except Exception as exc:
				_logger.debug("[DEBUG] Ignorando arquivo problematico: %s", exc)
				continue
			for mod in _relative_imports_at_load(_src):
				if mod not in module_names:
					problems.append(
						f"STRUCTURE-009: {py_file}: "
						f"'from .{mod} import ...' but {mod}.py "
						f"was not found in {pdir}/. "
						f"The missing module prevents NVDA from loading the add-on."
					)

	# NVDA-022: imports 3rd party em nivel de modulo em arquivos de servico.
	# Import em nivel de modulo em gmail_service.py, summarizer_service.py, etc.
	# faz __init__.py crashar silenciosamente se lib/ estiver incompleta.
	# O NVDA nao loga o erro — o addon inteiro deixa de carregar, incluindo o
	# settings panel. Somente arquivos que NAO sao __init__.py sao verificados.
	bundled_roots = _bundled_lib_roots(addon_folder) | set(_NVDA_RUNTIME_PACKAGES_LOWER)
	for pdir_path in _plugin_dirs(addon_folder):
		pdir = os.path.relpath(pdir_path, addon_folder).replace(os.sep, "/")
		local_module_names: set[str] = {
			f[:-3].lower()
			for f in os.listdir(pdir_path)
			if f.endswith(".py")
		}
		for py_file in os.listdir(pdir_path):
			if not py_file.endswith(".py") or py_file == "__init__.py":
				continue
			try:
				with open(
					os.path.join(pdir_path, py_file),
					encoding="utf-8", errors="replace",
				) as _fh2:
					_src2 = _fh2.read()
			except Exception as exc:
				_logger.debug("[DEBUG] Ignorando arquivo problematico: %s", exc)
				continue
			try:
				_tree = ast.parse(_src2)
			except SyntaxError:
				continue
			# Verifica apenas imports em nivel de modulo (filhos diretos do Module).
			for _node in _tree.body:
				if isinstance(_node, ast.Import):
					for _alias in _node.names:
						_root = _alias.name.split(".")[0].lower()
						if not _is_known_module(_root, bundled_roots) and _root not in local_module_names:
							problems.append(
								f"NVDA-022: {py_file}: "
								f"import '{_alias.name}' at module level \u2014 "
								f"if not bundled in lib/, it prevents the whole add-on from loading "
								f"(the settings panel never appears). "
								f"Move it inside the method: 'import {_alias.name}' "
								f"inside def my_method(self)."
							)
				elif isinstance(_node, ast.ImportFrom):
					# Ignora imports relativos (from .modulo import ...)
					if _node.module and _node.level == 0:
						_root = _node.module.split(".")[0].lower()
						if not _is_known_module(_root, bundled_roots) and _root not in local_module_names:
							problems.append(
								f"NVDA-022: {py_file}: "
								f"import '{_node.module}' at module level \u2014 "
								f"if not bundled in lib/, it prevents the whole add-on from loading "
								f"(the settings panel never appears). "
								f"Move it inside the method: "
								f"'from {_node.module} import ...' "
								f"inside def my_method(self)."
							)

			# NVDA-023: type annotation que referencia tipo importado de forma lazy.
			# Em Python 3.x sem 'from __future__ import annotations', annotations sao
			# avaliadas eagerly. Se o tipo so existe no escopo lazy (dentro de metodo),
			# Python levanta NameError ao definir a funcao, impedindo o carregamento do modulo.
			# Root cause confirmado: gmail_oauth.py, def get_credentials() -> Credentials:
			_module_level_names_023: set[str] = set()
			for _n in _tree.body:
				if isinstance(_n, ast.Import):
					for _a in _n.names:
						_module_level_names_023.add(_a.asname or _a.name.split(".")[0])
				elif isinstance(_n, ast.ImportFrom):
					for _a in _n.names:
						_module_level_names_023.add(_a.asname or _a.name)
				elif isinstance(_n, (
					ast.FunctionDef,
					ast.AsyncFunctionDef,
					ast.ClassDef,
				)):
					_module_level_names_023.add(_n.name)
				elif isinstance(_n, ast.Assign):
					for _t in _n.targets:
						if isinstance(_t, ast.Name):
							_module_level_names_023.add(_t.id)
			# Coleta nomes importados de forma lazy (dentro de corpos de funcao).
			# _out recebido por parametro (nao por closure) -- este loop roda por
			# arquivo/pasta, e uma closure sobre _lazy_imported_023 seria
			# revalidada a cada iteracao, arriscando capturar a instancia errada
			# de set() num refactor futuro que adie a chamada.
			def _collect_lazy(_parent: ast.AST, _out: set[str]) -> None:
				for _child in ast.walk(_parent):
					if isinstance(_child, (
						ast.FunctionDef,
						ast.AsyncFunctionDef,
					)):
						for _st in _child.body:
							if isinstance(_st, ast.Import):
								for _al in _st.names:
									_out.add(_al.asname or _al.name.split(".")[0])
							elif isinstance(_st, ast.ImportFrom) and _st.level == 0:
								for _al in _st.names:
									_out.add(_al.asname or _al.name)
			_lazy_imported_023: set[str] = set()
			_collect_lazy(_tree, _lazy_imported_023)
			# Verifica annotations de funcoes que referenciam nomes lazy como bare Name
			for _fn in ast.walk(_tree):
				if not isinstance(_fn, (
					ast.FunctionDef,
					ast.AsyncFunctionDef,
				)):
					continue
				_anns_to_check = [_fn.returns] + [
					_a.annotation
					for _a in (
						_fn.args.args
						+ _fn.args.posonlyargs
						+ _fn.args.kwonlyargs
					)
				]
				for _ann in _anns_to_check:
					if (
						isinstance(_ann, ast.Name)
						and _ann.id in _lazy_imported_023
						and _ann.id not in _module_level_names_023
					):
						problems.append(
							f"NVDA-023: {py_file}: function '{_fn.name}' uses "
							f"'{_ann.id}' as a type annotation but that type only "
							f"exists in a lazy import (inside a method) \u2014 "
							f"NameError when loading the module, the add-on does not load. "
							f"Fix: -> \"{_ann.id}\" (string literal / forward reference)."
						)



	# NVDA-024: categoryClasses.append() sem guard — verifica TODOS os .py (incluindo __init__.py)
	# append() incondicional causa painel duplicado no NVDA Settings ao recarregar addon.
	for _pdir_path_024 in _plugin_dirs(addon_folder):
		for _pyf_024 in os.listdir(_pdir_path_024):
			if not _pyf_024.endswith(".py"):
				continue
			try:
				with open(
					os.path.join(_pdir_path_024, _pyf_024),
					encoding="utf-8", errors="replace",
				) as _fh_024:
					_src_024 = _fh_024.read()
			except OSError:
				continue
			try:
				_tree_024 = ast.parse(_src_024, filename=_pyf_024)
			except SyntaxError:
				continue
			for _node_024 in ast.walk(_tree_024):
				if not isinstance(_node_024, ast.Expr):
					continue
				call = _node_024.value
				if not isinstance(call, ast.Call):
					continue
				func = call.func
				if not (
					isinstance(func, ast.Attribute)
					and func.attr == "append"
					and isinstance(func.value, ast.Attribute)
					and func.value.attr == "categoryClasses"
					and isinstance(func.value.value, ast.Name)
					and func.value.value.id == "NVDASettingsDialog"
				):
					continue
				# Ha um append em NVDASettingsDialog.categoryClasses.
				# Verifica se existe um if com 'not in' guard englobando o append.
				_append_line = _node_024.lineno
				_guarded = False
				for _if_node in ast.walk(_tree_024):
					if not isinstance(_if_node, ast.If):
						continue
					for _stmt in _if_node.body:
						if _stmt.lineno == _append_line:
							_test = _if_node.test
							if (
								isinstance(_test, ast.Compare)
								and any(isinstance(op, ast.NotIn) for op in _test.ops)
							):
								_guarded = True
							break
					if _guarded:
						break
				if not _guarded:
					_panel_name = ""
					if call.args and isinstance(call.args[0], ast.Name):
						_panel_name = call.args[0].id
					problems.append(
						f"NVDA-024: {_pyf_024}: line {_append_line}: "
						f"NVDASettingsDialog.categoryClasses.append({_panel_name}) "
						f"without the guard 'if {_panel_name} not in NVDASettingsDialog.categoryClasses' "
						f"— duplicate panel in the Settings tab if the add-on is reloaded without a successful terminate()."
					)

	# NVDA-025: config.conf com secao generica — colisao entre addons
	# Detecta config.conf["X"] onde X eh um placeholder conhecido ou nao corresponde
	# ao addonId declarado no manifest.ini.
	# Extrai addonId do manifest (robusto a manifests sem secao header).
	_manifest_path_025 = os.path.join(addon_folder, "manifest.ini")
	_addon_id_025: str | None = None
	if os.path.isfile(_manifest_path_025):
		try:
			_cp_025 = configparser.ConfigParser()
			_cp_025.read(_manifest_path_025, encoding="utf-8")
			if _cp_025.has_option("add-on", "addonid"):
				_addon_id_025 = _cp_025.get("add-on", "addonid").strip()
			elif _cp_025.has_option("DEFAULT", "addonid"):
				_addon_id_025 = _cp_025.get("DEFAULT", "addonid").strip()
		except Exception:
			# Fallback: parse manual com regex para manifests sem secao header
			try:
				_raw_025 = open(_manifest_path_025, encoding="utf-8", errors="replace").read()
				_m_025 = re.search(r"(?i)addonId\s*=\s*(\S+)", _raw_025)
				if _m_025:
					_addon_id_025 = _m_025.group(1).strip()
			except OSError:
				pass
	_KNOWN_PLACEHOLDERS_025 = {"meuAddon", "addonIdReal", "myAddon", "myaddon"}
	# Itera todos os .py de todas as pastas de plugin (includes __init__.py)
	for _pdir_path_025 in _plugin_dirs(addon_folder):
		for _pyf_025 in os.listdir(_pdir_path_025):
			if not _pyf_025.endswith(".py"):
				continue
			_full_025 = os.path.join(_pdir_path_025, _pyf_025)
			try:
				with open(_full_025, encoding="utf-8", errors="replace") as _fh_025:
					_src_025 = _fh_025.read()
			except OSError:
				continue
			if "config.conf" not in _src_025:
				continue
			try:
				_tree_025 = ast.parse(_src_025, filename=_pyf_025)
			except SyntaxError:
				continue
			for _node_025 in ast.walk(_tree_025):
				# Detecta config.conf["secao"] ou config.conf["secao"]["chave"]
				# AST: Subscript(value=Attribute(value=Name("config"), attr="conf"), slice=Constant("secao"))
				if not isinstance(_node_025, ast.Subscript):
					continue
				_val_025 = _node_025.value
				if not (
					isinstance(_val_025, ast.Attribute)
					and _val_025.attr == "conf"
					and isinstance(_val_025.value, ast.Name)
					and _val_025.value.id == "config"
				):
					continue
				_slice_025 = _node_025.slice
				_section_025: str | None = None
				if isinstance(_slice_025, ast.Constant) and isinstance(_slice_025.value, str):
					_section_025 = _slice_025.value
				if _section_025 is None:
					continue
				# Placeholder generico conhecido
				if _section_025 in _KNOWN_PLACEHOLDERS_025:
					problems.append(
						f"NVDA-025: {_pyf_025}: line {_node_025.lineno}: "
						f"config.conf[\"{_section_025}\"] uses a generic placeholder \u2014 "
						f"replace it with the real addonId from manifest.ini to avoid collisions "
						f"with other add-ons generated by NVDAStudio."
					)
				# Secao que difere do addonId real
				elif (
					_addon_id_025 is not None
					and _section_025.lower() != _addon_id_025.lower()
					and _section_025 not in {"nvdastudio"}
				):
					problems.append(
						f"NVDA-025: {_pyf_025}: line {_node_025.lineno}: "
						f"config.conf[\"{_section_025}\"] differs from the addonId "
						f"\"{_addon_id_025}\" in manifest.ini \u2014 "
						f"use config.conf[\"{_addon_id_025}\"] to avoid collisions between add-ons."
					)

	# 3. doc/ existe
	doc_dir = os.path.join(addon_folder, "doc")
	if not os.path.isdir(doc_dir):
		problems.append(
			"STRUCTURE-006: doc/ folder missing — userGuide.html not generated."
		)

	# 4. Arquivos .pyd (binarios compilados) em lib/ — discriminacao por arquitetura.
	# Regra NVDA-017 (skill nvda-addon-dev §22): o problema sao binarios 32-bit
	# incompativeis com NVDA 2026.1+ (Python 3.13 64-bit), nao binarios 64-bit.
	#
	# v4.0.0 (skill tool-design + lint-and-validate): inspecao PE real via struct.
	# Antes: heuristica de nome (win_amd64 no fname) — FALSO POSITIVO confirmado para
	# binarios com nome fixo (_rust.pyd, _upb._message.pyd) que sao 64-bit reais.
	# Apos: le os magic bytes do cabecalho PE (offset 0x3C + 4 bytes para IMAGE_FILE_HEADER).
	# MACHINE_AMD64 (0x8664) â†’ OK; MACHINE_I386 (0x14C) â†’ CRITICO; outros â†’ AVISO.
	#
	# Fallback: se leitura falhar (arquivo vazio, nao-PE, permissao), reporta como AVISO.
	_MACHINE_AMD64 = 0x8664   # x64 — compativel com NVDA 2026.1+ (Python 3.13 64-bit)
	_MACHINE_I386  = 0x014C   # x86 — CRITICO: incompativel com NVDA 2026.1+

	def _pyd_machine(path: str) -> int | None:
		"""Le o campo Machine do IMAGE_FILE_HEADER de um PE. Retorna None se falhar."""
		try:
			with open(path, "rb") as _pf:
				# Cabecalho DOS: magic MZ (0x5A4D), offset 0x3C aponta para PE signature
				_dos = _pf.read(0x40)
				if len(_dos) < 0x40 or _dos[:2] != b"MZ":
					return None
				_pe_offset = struct.unpack_from("<I", _dos, 0x3C)[0]
				_pf.seek(_pe_offset)
				_pe_sig = _pf.read(4)
				if _pe_sig != b"PE\x00\x00":
					return None
				# IMAGE_FILE_HEADER: Machine (2 bytes) imediatamente apos a assinatura PE
				_machine_bytes = _pf.read(2)
				if len(_machine_bytes) < 2:
					return None
				return struct.unpack_from("<H", _machine_bytes)[0]
		except OSError:
			return None

	pyd_criticos:  list[str] = []  # win32 confirmado via PE
	pyd_abi_criticos: list[str] = []  # extensao compilada para CPython diferente de 3.13
	pyd_avisos:    list[str] = []  # leitura PE falhou ou arquitetura desconhecida
	for root, _dirs, files in os.walk(addon_folder):
		for fname in files:
			if not fname.lower().endswith(".pyd"):
				continue
			_fpath = os.path.join(root, fname)
			_rel = os.path.relpath(_fpath, addon_folder)
			_abi_match = re.search(r"\.cp(\d{2,3})(?:-|\.)", fname, re.IGNORECASE)
			if _abi_match and _abi_match.group(1) != _NVDA_PYTHON_VERSION:
				pyd_abi_criticos.append(_rel)
				continue
			_machine = _pyd_machine(_fpath)
			if _machine == _MACHINE_AMD64:
				# 64-bit real — OK para baseline 2026.1+ (Python 3.13 64-bit)
				continue
			if _machine == _MACHINE_I386:
				pyd_criticos.append(_rel)
			else:
				# None = leitura falhou (arquivo vazio, nao-PE, permissao), ou arquitetura exotica.
				# Fallback: se o nome contem win_amd64, trata como 64-bit OK (heuristica segura).
				if "win_amd64" in fname.lower():
					continue
				pyd_avisos.append(_rel)
	# Antes do NVDA 2026.1 o NVDA era 32-bit (Python 3.11): binarios x86 e cp311 sao CORRETOS para
	# um addon que ainda suporta essas versoes (ex.: VisionAssistant, minimumNVDAVersion 2025.1,
	# traz lib/x86 e lib/x64). So acusa quando o minimo declarado e 2026.1 ou mais novo.
	if parse_version_tuple(manifest_fields.get("minimumNVDAVersion", "")) < (2026, 1, 0):
		pyd_criticos, pyd_abi_criticos, pyd_avisos = [], [], []
	if pyd_criticos:
		exemplos = ", ".join(pyd_criticos[:3])
		problems.append(
			f"NVDA-017: {len(pyd_criticos)} 32-bit (x86) .pyd file(s) confirmed "
			f"by PE inspection: {exemplos}. "
			f"Incompatible with NVDA 2026.1+ (Python 3.13 64-bit). "
			f"Install with --no-binary or use a win_amd64 wheel."
		)
	if pyd_abi_criticos:
		exemplos = ", ".join(pyd_abi_criticos[:3])
		problems.append(
			f"NVDA-017: {len(pyd_abi_criticos)} .pyd file(s) compiled for a "
			f"Python ABI other than CPython 3.13: {exemplos}. "
			f"Incompatible with NVDA 2026.1+. Use cp313-win_amd64 or abi3-win_amd64 wheels."
		)
	if pyd_avisos:
		exemplos = ", ".join(pyd_avisos[:3])
		problems.append(
			f"NVDA-017: {len(pyd_avisos)} .pyd file(s) with unidentified architecture "
			f"(PE header could not be read): {exemplos}. "
			f"Check that they are 64-bit binaries compatible with Python 3.13 x64. "
			f"If not, reinstall with --no-binary to get a win_amd64 wheel."
		)

	# E14 — NVDA-001: event_* com nextHandler ignorado
	problems.extend(_check_event_handlers(addon_folder))

	# E15 — NVDA-008: @script sem description
	problems.extend(_check_script_descriptions(addon_folder))

	# E16 — NVDA-009: gestures reservados do NVDA core
	problems.extend(_check_reserved_gestures(addon_folder))

	# E17 — NVDA-019: _() sem # Translators: comment
	problems.extend(_check_translatable_strings(addon_folder))

	# E24 — NVDA-063: chamador e definicao discordam entre arquivos
	problems.extend(_check_cross_module_signatures(addon_folder))

	# E18 — NVDA-021: indentacao com espacos em vez de TABs
	problems.extend(_check_indentation_style(addon_folder))

	# E19 — WX-A11Y-001/002/003: widgets wx sem acessibilidade
	problems.extend(_check_private_symbol_imports(addon_folder))
	problems.extend(_check_dialog_accessibility(addon_folder))
	problems.extend(_check_wx_accessibility(addon_folder))

	# NVDA-047: url no manifest.ini deve comecar com https:// (Add-on Store rejeita http://)
	# Regex usa [ \t]* (sem newlines) para nao pular para a linha seguinte quando url
	# esta vazio. Bug historico: '\s*' consumia '\r\n' e capturava 'version = 1.0.0'
	_manifest_047 = os.path.join(addon_folder, "manifest.ini")
	if os.path.isfile(_manifest_047):
		try:
			_raw_047 = open(_manifest_047, encoding="utf-8", errors="replace").read()
			_m_047 = re.search(r"(?im)^url[ \t]*=[ \t]*(.*)$", _raw_047)
			if _m_047:
				_url_047 = _m_047.group(1).strip().strip('"').strip("'")  # aspas sao sintaxe, nao parte da URL
				if not _url_047:
					problems.append(
						"NVDA-047: manifest.ini: the 'url' field is empty. "
						"The NVDA Add-on Store rejects empty URLs. "
						"Set url = https://... to a valid address."
					)
				elif not _url_047.lower().startswith("https://"):
					problems.append(
						f"NVDA-047: manifest.ini: url '{_url_047}' does not start with https://. "
						f"The NVDA Add-on Store rejects URLs without HTTPS. "
						f"Change it to: url = https://..."
					)
		except OSError:
			pass

	# NVDA-048: wxPython NUNCA deve ser bundlado — NVDA ja fornece wxPython
	# Detecta qualquer entrada wx* em lib/ (diretorio ou arquivo)
	_lib_dir_048 = os.path.join(addon_folder, "lib")
	if os.path.isdir(_lib_dir_048):
		for _entry_048 in os.listdir(_lib_dir_048):
			if _entry_048.lower().startswith("wx"):
				problems.append(
					f"NVDA-048: lib/{_entry_048}: wxPython bundled by mistake. "
					f"NVDA already ships wxPython — bundling it causes version conflicts "
					f"and unpredictable failures. Remove lib/{_entry_048} from the add-on."
				)
				break

	# E20 — ALL 33 NVDA fallbacks (NVDA-002, 005, 006, 010-016, 018, 020, 027-046, 049-050)
	problems.extend(_check_all_nvda_fallbacks(addon_folder, manifest_fields))

	if problems:
		_logger.warning("[AVISO] validate_addon_structure: %d problemas: %s",
						len(problems), problems[:3])
	else:
		_logger.info("[OK] validate_addon_structure: estrutura correta.")

	return problems


def fix_addon_structure(addon_folder: str) -> list[str]:
	"""
	Corrige STRUCTURE-007: funde multiplas pastas de plugin em uma unica.

	skill: tool-design — "error messages must enable recovery".
	skill: nvda-addon-dev §1 — estrutura obrigatoria: UMA pasta globalPlugins/<nome>/.

	Cenarios cobertos:
	   Antes: so detectava mas nao fundia. Agora: funde usando o canonico do manifest.

	Logica de escolha do nome canonico (prioridade):
	1. Nome declarado no manifest.ini do addon (campo name=) — source of truth
	2. Pasta que tem class GlobalPlugin no __init__.py
	3. Primeira pasta em ordem alfabetica (fallback)

	Etapas:
	1. Lista TODOS os subdiretorios de globalPlugins/ (com ou sem __init__.py)
	2. Se <= 1: retorna [] (nada a corrigir)
	3. Escolhe nome canonico pela prioridade acima
	4. Move todos os arquivos .py de pastas extras para o canonico
	5. Remove as pastas extras

	Retorna lista de acoes aplicadas (vazia = nenhuma correcao necessaria).
	apenas reorganiza arquivos existentes — nao executa codigo.
	"""
	actions: list[str] = []
	gp_dir = os.path.join(addon_folder, "globalPlugins")
	if not os.path.isdir(gp_dir):
		return actions

	# Lista TODOS os subdirs de globalPlugins/ — inclui pastas sem __init__.py
	all_plugin_dirs = sorted([
		d for d in os.listdir(gp_dir)
		if os.path.isdir(os.path.join(gp_dir, d))
	])
	if len(all_plugin_dirs) <= 1:
		return actions

	# Prioridade 1: nome do campo name= no manifest.ini
	canonical: str | None = None
	manifest_path = os.path.join(addon_folder, "manifest.ini")
	if os.path.isfile(manifest_path):
		try:
			with open(manifest_path, encoding="utf-8", errors="replace") as fh:
				for line in fh:
					m = re.match(r"^\s*name\s*=\s*(.+)$", line)
					if m:
						manifest_name = m.group(1).strip().strip('"').strip("'")
						# Procura pasta que case (case-insensitive) com o nome do manifest
						for d in all_plugin_dirs:
							if d.lower() == manifest_name.lower():
								canonical = d
								break
						if not canonical:
							# Nenhuma pasta tem nome exato — cria com nome do manifest
							canonical = manifest_name
						break
		except Exception as exc:
			_logger.warning("[FIX-007] falha ao ler manifest.ini: %s", exc)

	# Prioridade 2: pasta que tem class GlobalPlugin no __init__.py
	if not canonical:
		for d in all_plugin_dirs:
			init_path = os.path.join(gp_dir, d, "__init__.py")
			if os.path.isfile(init_path):
				try:
					with open(init_path, encoding="utf-8", errors="replace") as fh:
						if "class GlobalPlugin" in fh.read():
							canonical = d
							break
				except Exception as exc:
					_logger.debug("[DEBUG] Ignorando arquivo problematico: %s", exc)
					continue

	# Prioridade 3: primeira em ordem alfabetica
	if not canonical:
		canonical = all_plugin_dirs[0]

	canonical_path = os.path.join(gp_dir, canonical)
	os.makedirs(canonical_path, exist_ok=True)

	actions.append(
		f"STRUCTURE-007: {len(all_plugin_dirs)} folders detected "
		f"({', '.join(all_plugin_dirs)}). Canonical: {canonical}."
	)
	log_decision(_logger, "fix_addon_structure",
				 f"canonico={canonical} extras={[d for d in all_plugin_dirs if d != canonical]}")

	for extra in all_plugin_dirs:
		if extra == canonical:
			continue
		extra_path = os.path.join(gp_dir, extra)
		for fname in os.listdir(extra_path):
			if not fname.endswith(".py"):
				continue
			src = os.path.join(extra_path, fname)
			dst = os.path.join(canonical_path, fname)
			if os.path.exists(dst):
				# Ja existe — preserva o do canonico (tem GlobalPlugin), descarta o extra
				actions.append(f"  SKIP {fname} (already exists in {canonical})")
				_logger.info("[FIX-007] skip %s (ja existe em %s)", fname, canonical)
			else:
				shutil.move(src, dst)
				actions.append(f"  MOVE {extra}/{fname} -> {canonical}/{fname}")
				_logger.info("[FIX-007] movido %s/%s -> %s/%s",
							 extra, fname, canonical, fname)
		try:
			shutil.rmtree(extra_path)
			actions.append(f"  REMOVED {extra}/")
			_logger.info("[FIX-007] pasta removida: %s", extra_path)
		except Exception as exc:
			_logger.warning("[FIX-007] falha ao remover %s: %s", extra_path, exc)

	_logger.info("[OK] fix_addon_structure: %d acoes aplicadas.", len(actions))
	return actions


_STORE_CHANNELS = ("stable", "beta", "dev")
_STORE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_STORE_ADDON_VERSION_RE = re.compile(r"^\d+\.\d+(?:\.\d+)?$")
# Same pattern as NVDA's source/addonAPIVersion.py (ADDON_API_VERSION_REGEX).
_NVDA_API_VERSION_RE = re.compile(r"^(0|\d{4})\.(\d)(?:\.(\d))?$")
_STORE_FORM_URL = "https://github.com/nvaccess/addon-datastore/issues/new"
_STORE_GUIDE_URL = "https://github.com/nvaccess/addon-datastore/blob/master/docs/submitters/submissionGuide.md"
_GPL2_URL = "https://www.gnu.org/licenses/gpl-2.0.html"


def _manifest_value(raw: str) -> str:
	"""Value of a manifest.ini line without the surrounding quotes ConfigObj accepts."""
	value = raw.strip()
	for quote in ('"""', "'''", '"', "'"):
		if len(value) >= 2 * len(quote) and value.startswith(quote) and value.endswith(quote):
			return value[len(quote) : -len(quote)].strip()
	return value


def generate_store_submission(
	nvda_addon_path: str,
	source_url: str = "",
	download_url: str = "",
	channel: str = "stable",
	license_name: str = "GPL v2",
) -> dict:
	"""
	Prepara a submissao ao NVDA Add-on Store pelo fluxo oficial (nvaccess/addon-datastore).

	Fonte: docs/submitters/submissionGuide.md e .github/ISSUE_TEMPLATE/registerAddon.yml.
	A submissao e um formulario de issue do GitHub (Download URL, Source URL, Publisher,
	Channel, License Name, License URL); o SHA256 e o JSON de metadados sao gerados pelo
	proprio datastore a partir do .nvda-addon baixado. Aqui calculamos o que a pessoa
	precisa para preencher o formulario, conferimos as regras de validacao oficiais e
	devolvemos o formulario ja preenchido (form_url). Quem envia e a pessoa.

	Tambem grava ao lado do pacote um JSON de metadados (esquema jsonMetadata.md), so
	como registro local: o datastore nao o recebe.

	Apenas le e processa arquivos, nao executa codigo. Levanta AddonBuilderError se o
	arquivo nao existir, nao tiver manifest.ini ou se o canal for invalido.
	"""
	if channel not in _STORE_CHANNELS:
		raise AddonBuilderError(
			f"[ERROR] generate_store_submission: channel must be one of {', '.join(_STORE_CHANNELS)}, got {channel!r}"
		)
	if not os.path.isfile(nvda_addon_path):
		raise AddonBuilderError(
			f"[ERROR] generate_store_submission: file not found: {nvda_addon_path}"
		)

	sha256_hash = hashlib.sha256()
	with open(nvda_addon_path, "rb") as fh:
		for chunk in iter(lambda: fh.read(65536), b""):
			sha256_hash.update(chunk)
	sha256 = sha256_hash.hexdigest()
	_logger.info("[OK] SHA256 calculado: %s", sha256[:16] + "...")

	manifest_data: dict[str, str] = {}
	try:
		with zipfile.ZipFile(nvda_addon_path, "r") as zf:
			manifest_content = zf.read("manifest.ini").decode("utf-8", errors="replace")
			for line in manifest_content.splitlines():
				if "=" in line and not line.strip().startswith("#"):
					key, _, value = line.partition("=")
					manifest_data[key.strip()] = _manifest_value(value)
	except KeyError:
		raise AddonBuilderError(
			"[ERROR] generate_store_submission: manifest.ini not found in the .nvda-addon"
		)
	except Exception as exc:
		raise AddonBuilderError(
			f"[ERROR] generate_store_submission: failed to read manifest.ini: {exc}"
		)

	addon_name    = manifest_data.get("name", "")
	addon_summary = manifest_data.get("summary", addon_name)
	addon_desc    = manifest_data.get("description", addon_summary)
	addon_version = manifest_data.get("version", "0.0.0")
	addon_author  = manifest_data.get("author", "")
	manifest_url  = manifest_data.get("url", "")
	min_nvda      = manifest_data.get("minimumNVDAVersion", PROJECT_MIN_NVDA)
	last_tested   = manifest_data.get("lastTestedNVDAVersion", PROJECT_LAST_TESTED_NVDA)

	if not addon_name:
		raise AddonBuilderError(
			"[ERROR] generate_store_submission: 'name' field missing from manifest.ini"
		)

	def _parse_version(ver_str: str) -> dict:
		"""Converte '1.2.3' em {major:1, minor:2, patch:3}; parte ausente vira 0."""
		parts = str(ver_str).replace("-", ".").split(".")
		try:
			major = int(parts[0]) if len(parts) > 0 else 0
			minor = int(parts[1]) if len(parts) > 1 else 0
			patch = int(parts[2]) if len(parts) > 2 else 0
		except (ValueError, IndexError):
			major, minor, patch = 0, 0, 0
		return {"major": major, "minor": minor, "patch": patch}

	# Regras de validacao oficiais (submissionGuide.md), conferidas aqui antes de enviar.
	problems: list[str] = []
	if not _STORE_NAME_RE.match(addon_name):
		problems.append(
			f"manifest name {addon_name!r} must have only letters, numbers, underscores and hyphens"
		)
	if not _STORE_ADDON_VERSION_RE.match(addon_version):
		problems.append(f"manifest version {addon_version!r} must be major.minor or major.minor.patch")
	for field, value in (("minimumNVDAVersion", min_nvda), ("lastTestedNVDAVersion", last_tested)):
		if not _NVDA_API_VERSION_RE.match(value):
			problems.append(f"manifest {field} {value!r} is not an NVDA API version (YYYY.N or YYYY.N.P)")
	if not addon_author.split("<")[0].strip():
		problems.append("manifest author is empty: the form needs a Publisher")
	for label, value in (("manifest url", manifest_url), ("source URL", source_url), ("download URL", download_url)):
		if value and not value.startswith("https://"):
			problems.append(f"{label} must start with https://")
	if not download_url:
		problems.append("download URL missing: host the .nvda-addon (for example in a GitHub release) and pass its direct link")
	elif not download_url.endswith(".nvda-addon"):
		problems.append("download URL must end with .nvda-addon")
	if not (source_url or manifest_url):
		problems.append("source URL missing: the form requires a link to review the source code")

	# O addonId e o campo name do manifest, sem transformacao (jsonMetadata.md).
	addon_id = addon_name
	publisher = addon_author.split("<")[0].strip()
	final_source = source_url or manifest_url
	license_url = _GPL2_URL if license_name == "GPL v2" else ""

	form_fields = {
		"download-url": download_url,
		"source-url":   final_source,
		"publisher":    publisher,
		"channel":      channel,
		"license-name": license_name,
		"license-url":  license_url,
	}
	form_url = _STORE_FORM_URL + "?" + urllib.parse.urlencode(
		{"template": "registerAddon.yml", **{k: v for k, v in form_fields.items() if v}}
	)

	metadata = {
		"addonId":             addon_id,
		"channel":             channel,
		"addonVersionNumber":  _parse_version(addon_version),
		"addonVersionName":    addon_version,
		"displayName":         addon_summary,
		"publisher":           publisher,
		"description":         addon_desc,
		"homepage":            manifest_url,
		"minNVDAVersion":      _parse_version(min_nvda),
		"lastTestedVersion":   _parse_version(last_tested),
		"URL":                 download_url,
		"sha256":              sha256,
		"sourceURL":           final_source,
		"license":             license_name,
		"licenseURL":          license_url,
	}

	json_path = nvda_addon_path.replace(".nvda-addon", "_store_submission.json")
	try:
		with open(json_path, "w", encoding="utf-8") as json_fh:
			json.dump(metadata, json_fh, indent=2, ensure_ascii=False)
		_logger.info("[OK] Store submission JSON salvo: %s", json_path)
	except Exception as exc:
		raise AddonBuilderError(
			f"[ERROR] generate_store_submission: failed to save JSON: {exc}"
		)

	log_decision(_logger, "store_submission_gerado",
				 f"addon={addon_id} version={addon_version} sha256={sha256[:16]} problems={len(problems)}")

	return {
		"json_path": json_path,
		"sha256":    sha256,
		"ready":     not problems,
		"problems":  problems,
		"issue_form": form_fields,
		"form_url":  form_url,
		"guide_url": _STORE_GUIDE_URL,
		"next_steps": [
			"Host the .nvda-addon at a permanent https direct-download link (a GitHub release is recommended) and pass it as download_url.",
			"Open form_url, check the pre-filled fields and submit the Add-on registration issue yourself: the server never sends it.",
			"First submission of an add-on needs manual approval (up to 2 weeks); later versions do not.",
			"Confirm minimumNVDAVersion and lastTestedNVDAVersion are listed in nvdaAPIVersions.json (nvaccess/addon-datastore-transform): this tool checks only the format.",
			"If lastTestedNVDAVersion is a beta or alpha NVDA release, the channel must be beta or dev.",
		],
		"missing_fields": [k for k in ("homepage", "URL", "sourceURL", "licenseURL") if not metadata[k]],
		"metadata":  metadata,
	}
