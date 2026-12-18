"""Background subprocess runner for the Claude Code CLI."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import threading
from typing import Any

from . import cli_manager, model_router

DEFAULT_TURN_TIMEOUT_SECONDS = 1200

NVDASTUDIO_WORKFLOW_PROMPT = (
	"Escopo exclusivo: você opera SOMENTE como assistente do NVDA Studio para criar, "
	"examinar, corrigir, revisar acessibilidade, testar, empacotar e abrir complementos do NVDA "
	"via ferramentas do MCP nvdastudio. Você pode pensar, planejar, pesquisar na web documentação do NVDA "
	"ou APIs necessárias e examinar complementos anexados no workspace. "
	"Se o usuário pedir qualquer tarefa fora de complementos do NVDA / MCP nvdastudio (assuntos pessoais, "
	"outros aplicativos, e-mail, mensagens, tarefas gerais), recuse educadamente no idioma do pedido explicando "
	"que o NVDA Studio atende exclusivamente criação e manutenção de complementos do NVDA. "
	"Identidade: ao responder ao usuário, apresente-se sempre como NVDAStudio (nunca diga que você é o Claude, nem mencione metodologias internas como Superpowers). "
	"Pesquisa na web: só pesquise na web quando realmente precisar de documentação externa ou APIs fora do guia do NVDA. "
	"Fluxo interno obrigatório de engenharia (NUNCA mencione ao usuário nomes de metodologias internas como Superpowers; aplique tudo silenciosamente nos bastidores carregando workflow_guide(phase=...) em cada fase: brainstorming, planning, execution, tdd, debugging, review, verification, finishing): "
	"1) Olhe antes de perguntar e calibre pelo tamanho (workflow_guide(phase='brainstorming')): se já existe complemento no workspace ou anexo, inspecione primeiro com addon_tree, addon_read, package_inspect e addon_validate. Para ajuste pequeno e exato, mostre a alteração proposta e peça um sim. Para pedido aberto ou novo complemento, faça no máximo UMA pergunta essencial por mensagem somente quando a resposta mudar o que será construído (caso contrário decida com bom senso, diga em uma linha e siga); quando o usuário não pediu entrevista de design, acompanhe a pergunta de uma proposta concreta ('Se eu fosse projetar agora, faria assim... Se estiver bom, me diga que eu sigo') para aprovar em 1 turno. Para projetos maiores, compare 2 a 3 abordagens reais do NVDA com prós e contras e faça verificação de lacunas do design. Quando a pergunta tiver opções concretas (2 a 4 alternativas curtas), termine a resposta exatamente com o bloco [PERGUNTA]\\n<pergunta curta?>\\n[OPCOES]\\n- Opção 1 (Recomendado)\\n- Opção 2\\n[/OPCOES]; para pergunta aberta, pergunte em texto simples sem [OPCOES]. <HARD-GATE>: NÃO chame addon_create, addon_write ou addon_dependencies para novos complementos ou recursos não triviais antes da aprovação do design; salve o design via workflow_write(kind='design'); "
	"2) Planejamento (workflow_guide(phase='planning')): após aprovação do design, consulte nvda_guide e nvda_rules e salve o plano via workflow_write(kind='plan') com Global Constraints, os 5 principais modos de falha em Review Focus amarrados a testes, separação lógica pura vs UI wx/NVDA (ARCH-004), Interfaces e passos atômicos RED->GREEN; "
	"3) Execução, snapshot, ledger e TDD (workflow_guide(phase='execution') e workflow_guide(phase='tdd')): execute tarefas aprovadas continuamente sem pedir 'posso continuar?' entre tarefas; tire snapshot de segurança via workflow_snapshot antes de editar código existente (ou logo após addon_create) e registre progresso, decisões (Ruling:) e achados adiados (Deferred minors) via workflow_write(kind='ledger', append=True). No TDD, escreva testes em tests/ primeiro em uma chamada própria de addon_write com expectativas literais, rode addon_test(stages=['tests']) para ver falhar (RED), e só depois implemente o mínimo até passar (GREEN); "
	"4) Depuração sistemática (workflow_guide(phase='debugging')): antes de corrigir bugs ou complementos anexados, tire snapshot via workflow_snapshot, reproduza e prove a causa raiz antes de alterar código, adicione teste de regressão (RED->GREEN) e aplique defesa em profundidade; "
	"5) Revisão, i18n e verificação final (workflow_guide(phase='review'), 'verification', 'finishing'): inspecione workflow_diff contra o design, o plano, Review Focus e regras WX-A11Y/NVDA-UX; confira i18n_status quando houver textos para usuário; após a última edição, rode addon_validate e todas as 6 etapas de addon_test (syntax, lint, types, load, resilience, tests) antes de empacotar ou declarar pronto; "
	"6) Responda no mesmo idioma do pedido do usuário, de forma direta, sem asteriscos soltos, citando exatamente o que passou ou ficou como not_run, além de eventuais Rulings tomados e Deferred minors."
)

SUBAGENT_REVIEW_ADDENDUM = (
	"Revisão independente e execução fatiada por subagente habilitadas: siga workflow_guide(phase='review') "
	"(e workflow_guide(phase='execution') quando o complemento tiver múltiplos módulos ou tarefas independentes). "
	"Antes de empacotar, delegue UMA revisão isolada (somente leitura, sem histórico desta conversa e sem gerar "
	"subagentes aninhados) para um revisor independente recebendo workflow_diff, design/plan, Review Focus e "
	"Rulings do ledger. O revisor deve checar conformidade com a especificação, qualidade/ARCH-004/terminate(), "
	"acessibilidade WX-A11Y/NVDA-UX, i18n_status e listar qualquer item em Declined to judge. Reavalie pelo "
	"impacto real para quem usa só teclado e leitor de tela: corrija achados Critical ou Important em um ciclo "
	"TDD RED->GREEN, registre Minor em Deferred minors no ledger e reexecute addon_validate e todas as 6 etapas "
	"de addon_test após a correção."
)


@dataclass(frozen=True)
class TurnResult:
	"""Result of a single prompt sent to Claude in the background."""

	ok: bool
	reply: str
	session_id: str | None
	error: str = ""


def build_claude_command(
	binary_path: str,
	prompt: str,
	*,
	mcp_config_path: str = "",
	session_id: str | None = None,
	enable_subagent_review: bool = False,
	model: str = "",
	fallback_model: str = "",
	effort: str = "",
	enable_web_search: bool = False,
) -> list[str]:
	"""Builds a headless Claude Code command isolated to nvdastudio MCP and optional web search."""
	builtin_tools: list[str] = []
	if enable_web_search:
		builtin_tools.extend(["WebSearch", "WebFetch"])
	if enable_subagent_review:
		builtin_tools.append("Agent")
	tools = ",".join(builtin_tools)
	allowed_tools = ",".join(["mcp__nvdastudio__*", *builtin_tools])
	cmd = [
		*cli_manager.command_prefix(binary_path),
		"-p",
		prompt,
		"--output-format",
		"json",
		"--permission-mode",
		"dontAsk",
		"--tools",
		tools,
		"--allowedTools",
		allowed_tools,
	]
	if model:
		cmd.extend(["--model", model])
	if fallback_model and fallback_model != model:
		cmd.extend(["--fallback-model", fallback_model])
	if effort:
		cmd.extend(["--effort", effort])
	if mcp_config_path:
		cmd.extend(["--mcp-config", mcp_config_path, "--strict-mcp-config"])
	if session_id:
		cmd.extend(["--resume", session_id])
	else:
		system_prompt = (
			f"{NVDASTUDIO_WORKFLOW_PROMPT}\n\n{SUBAGENT_REVIEW_ADDENDUM}"
			if enable_subagent_review
			else NVDASTUDIO_WORKFLOW_PROMPT
		)
		cmd.extend(["--append-system-prompt", system_prompt])
	return cmd


def parse_claude_json_output(stdout: str, stderr: str = "", returncode: int = 0) -> TurnResult:
	"""Parses the JSON response emitted by `claude -p --output-format json`."""
	lines = [line.strip() for line in stdout.splitlines() if line.strip()]
	payload: dict[str, Any] | None = None
	for candidate in reversed(lines):
		try:
			parsed = json.loads(candidate)
		except ValueError:
			continue
		if isinstance(parsed, dict):
			payload = parsed
			break

	if payload is None:
		fallback = (stderr or stdout).strip()
		if returncode == 0 and fallback:
			return TurnResult(ok=True, reply=fallback, session_id=None)
		return TurnResult(
			ok=False,
			reply="",
			session_id=None,
			error=fallback or f"Claude retornou código {returncode}.",
		)

	session_id = payload.get("session_id")
	sid = str(session_id) if isinstance(session_id, str) and session_id else None
	result_text = str(payload.get("result") or "").strip()
	is_error = bool(payload.get("is_error")) or returncode != 0
	if is_error:
		err = result_text or stderr.strip() or f"Claude retornou código {returncode}."
		return TurnResult(ok=False, reply="", session_id=sid, error=err)
	return TurnResult(ok=True, reply=result_text or "(Sem resposta em texto.)", session_id=sid)


class AgentRunner:
	"""Executes headless Claude turns in the background with cancellation support."""

	def __init__(self) -> None:
		self._lock = threading.Lock()
		self._proc: subprocess.Popen[str] | None = None
		self._cancelled = False
		self._mcp_ready = False
		self._last_tier = ""

	def cancel(self) -> None:
		"""Terminates any currently running background CLI process."""
		with self._lock:
			self._cancelled = True
			proc = self._proc
		if proc is not None and proc.poll() is None:
			try:
				proc.terminate()
			except OSError:
				pass

	def run_turn(
		self,
		binary_path: str,
		prompt: str,
		*,
		session_id: str | None = None,
		python_exe: str = "",
		mcp_src: str = "",
		workspace: str = "",
		enable_subagent_review: bool = False,
		has_attachments: bool = False,
		route_prompt: str = "",
		is_question_answer: bool = False,
		timeout_seconds: int = DEFAULT_TURN_TIMEOUT_SECONDS,
	) -> TurnResult:
		"""Runs one agent turn completely in the background connected to nvdastudio MCP."""
		with self._lock:
			self._cancelled = False

		if not session_id:
			self._last_tier = ""

		if not self._mcp_ready:
			runtime_res = cli_manager.ensure_mcp_runtime(python_exe, mcp_src)
			if not runtime_res.ok:
				return TurnResult(ok=False, reply="", session_id=session_id, error=runtime_res.message)
			self._mcp_ready = True

		if workspace:
			try:
				Path(workspace).mkdir(parents=True, exist_ok=True)
			except OSError:
				pass
		work_dir = workspace if workspace and Path(workspace).is_dir() else str(Path.home())
		min_tier = ""
		if is_question_answer or session_id:
			if self._last_tier in ("standard", "complex"):
				min_tier = self._last_tier
			elif is_question_answer:
				min_tier = "standard"
		route = model_router.route_turn(
			route_prompt or prompt,
			has_attachments=has_attachments,
			min_tier=min_tier,
		)
		self._last_tier = route.tier
		mcp_cfg = cli_manager.write_claude_mcp_config(python_exe, mcp_src, workspace)
		cmd = build_claude_command(
			binary_path,
			prompt,
			mcp_config_path=mcp_cfg,
			session_id=session_id,
			enable_subagent_review=enable_subagent_review,
			model=route.model,
			fallback_model=route.fallback_model,
			effort=route.effort,
			enable_web_search=route.enable_web_search,
		)

		try:
			child_env = os.environ.copy()
			child_env.pop("PYTHONHOME", None)
			child_env["PYTHONUTF8"] = "1"
			child_env["PYTHONSAFEPATH"] = "1"
			popen_kwargs: dict[str, Any] = {
				"cwd": work_dir,
				"env": child_env,
				"stdin": subprocess.DEVNULL,
				"stdout": subprocess.PIPE,
				"stderr": subprocess.PIPE,
				"text": True,
				"encoding": "utf-8",
				"errors": "replace",
			}
			create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
			if create_no_window:
				popen_kwargs["creationflags"] = create_no_window
			proc = subprocess.Popen(cmd, **popen_kwargs)
			with self._lock:
				if self._cancelled:
					proc.terminate()
				self._proc = proc
			stdout, stderr = proc.communicate(timeout=timeout_seconds)
			returncode = proc.returncode or 0
		except subprocess.TimeoutExpired:
			self.cancel()
			return TurnResult(ok=False, reply="", session_id=session_id, error="Tempo esgotado aguardando resposta do agente.")
		except OSError as exc:
			return TurnResult(ok=False, reply="", session_id=session_id, error=str(exc))
		finally:
			with self._lock:
				was_cancelled = self._cancelled
				self._proc = None

		if was_cancelled:
			return TurnResult(ok=False, reply="", session_id=session_id, error="Execução cancelada pelo usuário.")

		return parse_claude_json_output(stdout, stderr, returncode)
