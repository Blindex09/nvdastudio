"""Automatic complexity, model, reasoning effort, and web search routing."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

TIER_LIGHT = "light"
TIER_STANDARD = "standard"
TIER_COMPLEX = "complex"

CLAUDE_MODELS = {
	TIER_LIGHT: "haiku",
	TIER_STANDARD: "sonnet",
	TIER_COMPLEX: "opus",
}

CODEX_DEFAULT_MODELS = {
	TIER_LIGHT: "gpt-6-luna",
	TIER_STANDARD: "gpt-6.2-sol",
	TIER_COMPLEX: "gpt-6.2-astra",
}

CODEX_FAMILY_BY_TIER = {
	TIER_LIGHT: "luna",
	TIER_STANDARD: "sol",
	TIER_COMPLEX: "astra",
}

OLLAMA_CLOUD_MODELS = {
	TIER_LIGHT: "glm-5.3-flash:cloud",
	TIER_STANDARD: "glm-5.3:cloud",
	TIER_COMPLEX: "kimi-k3.1-pro:cloud",
}

EFFORT_BY_TIER = {
	TIER_LIGHT: "low",
	TIER_STANDARD: "medium",
	TIER_COMPLEX: "high",
}

_TIER_RANK = {
	TIER_LIGHT: 0,
	TIER_STANDARD: 1,
	TIER_COMPLEX: 2,
}

_WEB_CUES = (
	"http://",
	"https://",
	"www.",
	"github.com",
	"nvaccess.org",
	"pypi.org",
	"pesquis",
	"busque na web",
	"buscar na web",
	"procure na web",
	"na internet",
	"online",
	"documentação online",
	"documentacao online",
	"versão mais recente",
	"versao mais recente",
	"novidades do nvda",
	"api externa",
	"api rest",
	"endpoint",
	"pypi",
	"web search",
	"search the web",
	"look up",
	"latest",
	"site ",
)

_COMPLEX_CUES = (
	"arquitetura",
	"refator",
	"reescrev",
	"migra",
	"múltiplos módulos",
	"multiplos modulos",
	"vários módulos",
	"varios modulos",
	"sistema completo",
	"complemento complexo",
	"addon complexo",
	"causa raiz",
	"travando",
	"travamento",
	"crash",
	"congel",
	"concorrência",
	"thread",
	"async",
	"uia",
	"msaa",
	"win32",
	"ctypes",
	"comtypes",
	"oleacc",
	"iaccessible",
	"hook",
	"overlay",
	"synthdriver",
	"brailledisplaydriver",
	"auditoria",
	"revisão completa",
	"revisao completa",
	"análise profunda",
	"analise profunda",
	"investigue a fundo",
	"depure",
	"debug",
)

_ATTACH_COMPLEX_CUES = (
	"corrig",
	"bug",
	"erro",
	"auditor",
	"acessibilidade",
	"refator",
	"revis",
	"melhor",
	"otimiz",
	"atualiz",
	"compatibilidade",
)

_CODING_VERBS = (
	"crie",
	"criar",
	"implemente",
	"implementar",
	"escreva",
	"escrever",
	"adicione",
	"adicionar",
	"corrija",
	"corrigir",
	"conserte",
	"edite",
	"editar",
	"altere",
	"alterar",
	"remova",
	"remover",
	"empacote",
	"empacotar",
	"compile",
	"compilar",
	"instale",
	"instalar",
	"ajuste",
	"ajustar",
	"teste",
	"testar",
)


@dataclass(frozen=True)
class RouteDecision:
	"""Chosen model, reasoning effort, and web search policy for one turn."""

	tier: str
	model: str
	fallback_model: str
	effort: str
	enable_web_search: bool
	codex_web_search: str


def needs_web_search(prompt: str) -> bool:
	"""Returns True only when the user prompt indicates external web lookup is needed."""
	lower = (prompt or "").lower()
	return any(cue in lower for cue in _WEB_CUES)


def classify_complexity(prompt: str, *, has_attachments: bool = False) -> str:
	"""Classifies task complexity as 'light', 'standard', or 'complex'."""
	stripped = (prompt or "").strip()
	lower = stripped.lower()

	if any(cue in lower for cue in _COMPLEX_CUES):
		return TIER_COMPLEX
	if has_attachments and any(cue in lower for cue in _ATTACH_COMPLEX_CUES):
		return TIER_COMPLEX
	if len(stripped) >= 500 or stripped.count("\n") >= 8:
		return TIER_COMPLEX

	if (
		not has_attachments
		and len(stripped) <= 180
		and stripped.count("\n") <= 2
		and not any(verb in lower for verb in _CODING_VERBS)
	):
		return TIER_LIGHT

	return TIER_STANDARD


def _resolve_codex_model(tier: str, cache_path: Path | None = None) -> str:
	"""Resolves a visible Codex model slug for the given tier using Codex cache if present."""
	preferred = CODEX_DEFAULT_MODELS[tier]
	target_path = cache_path if cache_path is not None else (Path.home() / ".codex" / "models_cache.json")
	try:
		raw = target_path.read_text(encoding="utf-8")
		data = json.loads(raw)
	except (OSError, ValueError):
		return preferred

	models_raw = data.get("models") if isinstance(data, dict) else data
	if not isinstance(models_raw, list):
		return preferred

	visible: list[tuple[int, str]] = []
	for item in models_raw:
		if not isinstance(item, dict):
			continue
		if item.get("visibility") != "list":
			continue
		slug = item.get("slug")
		if not isinstance(slug, str) or not slug.strip():
			continue
		prio = item.get("priority")
		order = prio if isinstance(prio, int) else 999
		visible.append((order, slug.strip()))

	if not visible:
		return preferred

	visible.sort(key=lambda pair: pair[0])
	slugs = [slug for _, slug in visible]
	if preferred in slugs:
		return preferred

	family = CODEX_FAMILY_BY_TIER.get(tier, "")
	if family:
		for slug in slugs:
			if family in slug.lower():
				return slug
	return ""


def route_turn(
	provider: str,
	prompt: str,
	*,
	has_attachments: bool = False,
	codex_cache_path: Path | None = None,
	min_tier: str = "",
) -> RouteDecision:
	"""Routes a turn to an appropriate model, thinking effort, and web search mode."""
	tier = classify_complexity(prompt, has_attachments=has_attachments)
	if min_tier in _TIER_RANK and _TIER_RANK[min_tier] > _TIER_RANK[tier]:
		tier = min_tier
	web = needs_web_search(prompt)
	effort = EFFORT_BY_TIER[tier]
	codex_web = "live" if web else "disabled"

	normalized = (provider or "").strip().lower()
	if normalized == "claude":
		model = CLAUDE_MODELS[tier]
		fallback = "sonnet" if model != "sonnet" else ""
		return RouteDecision(
			tier=tier,
			model=model,
			fallback_model=fallback,
			effort=effort,
			enable_web_search=web,
			codex_web_search=codex_web,
		)

	if normalized == "ollama":
		return RouteDecision(
			tier=tier,
			model=OLLAMA_CLOUD_MODELS[tier],
			fallback_model="",
			effort=effort,
			enable_web_search=web,
			codex_web_search=codex_web,
		)

	codex_model = _resolve_codex_model(tier, cache_path=codex_cache_path)
	return RouteDecision(
		tier=tier,
		model=codex_model,
		fallback_model="",
		effort=effort,
		enable_web_search=web,
		codex_web_search=codex_web,
	)
