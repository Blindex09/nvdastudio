"""Parser for single clarifying questions and selectable options in agent replies."""

from __future__ import annotations

from dataclasses import dataclass
import re

_OPCOES_BLOCK_RE = re.compile(
	r"\[OP[CÇ][OÕ]ES\]\s*(?P<body>.*?)\s*\[/OP[CÇ][OÕ]ES\]",
	re.IGNORECASE | re.DOTALL,
)
_PERGUNTA_TAG_RE = re.compile(r"\[PERGUNTA\]\s*", re.IGNORECASE)
_MARKER_RE = re.compile(r"^\s*(?:[-*•]+|\d+[.)]|[A-Za-z][.)])\s+")
_MAX_OPTIONS = 5


@dataclass(frozen=True)
class ParsedQuestion:
	"""Structured result extracted from an assistant reply."""

	clean_reply: str
	question: str
	options: tuple[str, ...]


def _clean_option_text(line: str) -> str:
	"""Strips list markers and simple markdown wrappers from one option line."""
	cleaned = _MARKER_RE.sub("", line.strip())
	cleaned = cleaned.replace("**", "").replace("`", "")
	cleaned = " ".join(cleaned.split())
	return cleaned.strip()


def _extract_last_question(text: str) -> str:
	"""Returns the last question sentence ending with '?' from a block of text."""
	lines = [line.strip() for line in text.splitlines() if line.strip()]
	for line in reversed(lines):
		candidate = _PERGUNTA_TAG_RE.sub("", line).strip()
		if "?" in candidate:
			return candidate.rstrip(":").strip()
	return lines[-1].rstrip(":").strip() if lines else ""


def _parse_trailing_list_question(text: str) -> ParsedQuestion | None:
	"""Detects a trailing plain-text question followed by 2-4 concise options."""
	lines = text.splitlines()
	end = len(lines) - 1
	while end >= 0 and not lines[end].strip():
		end -= 1
	if end < 0:
		return None

	idx = end
	raw_items: list[str] = []
	while idx >= 0 and lines[idx].strip():
		line = lines[idx]
		if not _MARKER_RE.match(line):
			break
		cleaned = _clean_option_text(line)
		if not cleaned or len(cleaned) > 120:
			return None
		raw_items.append(cleaned)
		idx -= 1

	if not (2 <= len(raw_items) <= 4):
		return None

	while idx >= 0 and not lines[idx].strip():
		idx -= 1
	if idx < 0:
		return None

	question_line = _PERGUNTA_TAG_RE.sub("", lines[idx].strip()).strip()
	if not question_line.endswith("?"):
		return None

	options = tuple(dict.fromkeys(reversed(raw_items)))
	if len(options) < 2:
		return None

	return ParsedQuestion(
		clean_reply=text.strip(),
		question=question_line,
		options=options,
	)


def parse_reply_question(reply: str) -> ParsedQuestion:
	"""Extracts an essential question and selectable options from an assistant reply."""
	raw = (reply or "").strip()
	if not raw:
		return ParsedQuestion(clean_reply="", question="", options=())

	match = _OPCOES_BLOCK_RE.search(raw)
	if match is not None:
		before = raw[:match.start()].rstrip()
		after = raw[match.end():].strip()
		raw_options = [
			_clean_option_text(line)
			for line in match.group("body").splitlines()
			if line.strip()
		]
		unique_options = tuple(dict.fromkeys(opt for opt in raw_options if opt))[:_MAX_OPTIONS]

		clean_before = _PERGUNTA_TAG_RE.sub("", before).strip()
		parts = [part for part in (clean_before, after) if part]
		if len(unique_options) < 2:
			clean_reply = "\n\n".join(parts) if parts else raw
			return ParsedQuestion(clean_reply=clean_reply, question="", options=())

		question = _extract_last_question(before)
		options_lines = "\n".join(f"- {opt}" for opt in unique_options)
		clean_parts = [clean_before, options_lines]
		if after:
			clean_parts.append(after)
		clean_reply = "\n\n".join(part for part in clean_parts if part)
		return ParsedQuestion(
			clean_reply=clean_reply,
			question=question,
			options=unique_options,
		)

	heuristic = _parse_trailing_list_question(raw)
	if heuristic is not None:
		return heuristic

	clean_text = _PERGUNTA_TAG_RE.sub("", raw).strip()
	return ParsedQuestion(clean_reply=clean_text, question="", options=())
