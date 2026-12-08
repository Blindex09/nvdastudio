"""Automatic complexity, Claude model, reasoning effort, and web search routing."""

from __future__ import annotations

from dataclasses import dataclass

TIER_LIGHT = "light"
TIER_STANDARD = "standard"
TIER_COMPLEX = "complex"

CLAUDE_MODELS = {
	TIER_LIGHT: "haiku",
	TIER_STANDARD: "sonnet",
	TIER_COMPLEX: "opus",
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


def route_turn(
	prompt: str,
	*,
	has_attachments: bool = False,
	min_tier: str = "",
) -> RouteDecision:
	"""Routes a turn to a Claude model, thinking effort, and web search mode."""
	tier = classify_complexity(prompt, has_attachments=has_attachments)
	if min_tier in _TIER_RANK and _TIER_RANK[min_tier] > _TIER_RANK[tier]:
		tier = min_tier
	model = CLAUDE_MODELS[tier]
	return RouteDecision(
		tier=tier,
		model=model,
		fallback_model="sonnet" if model != "sonnet" else "",
		effort=EFFORT_BY_TIER[tier],
		enable_web_search=needs_web_search(prompt),
	)
