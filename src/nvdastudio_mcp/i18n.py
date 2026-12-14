"""Translation support for NVDA add-ons: facts and file mechanics only.

The harness extracts what the add-on asks to translate, reports what is still
missing, writes the translations Claude supplies (checking that the format
placeholders survive) and compiles the .mo file NVDA loads. Deciding what a
sentence should say in the target language is Claude's job, never done here.
"""

import ast
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

LOCALE_FILE = "nvda"
_SKIP_DIRS = {"__pycache__", ".git", "lib", "locale", "tests", "test", "doc"}
# call name -> (index of context arg, index of message arg, index of plural arg), None = absent
_GETTEXT_CALLS: dict[str, tuple[int | None, int, int | None]] = {
    "_": (None, 0, None),
    "gettext": (None, 0, None),
    "N_": (None, 0, None),
    "ngettext": (None, 0, 1),
    "pgettext": (0, 1, None),
    "npgettext": (0, 1, 2),
}
# Calls whose arguments NVDA shows or speaks; used only to point at literals that bypass gettext.
_UI_CALLS = frozenset(
    {
        "message", "browseableMessage", "MessageBox", "StaticText", "Button", "CheckBox", "RadioBox",
        "SetLabel", "SetTitle", "SetToolTip", "SetHelpText", "speakMessage", "Append", "AppendItem",
        "AppendSubMenu", "AppendCheckItem", "addItem", "addLabeledControl", "SetStatusText",
    }
)
_UI_KEYWORDS = frozenset({"label", "title", "message", "caption", "description", "tooltip", "helpString"})
_PLACEHOLDER = re.compile(r"%(?:\([^)]+\))?[#0\-+]*\d*(?:\.\d+)?[sdifrxXeEgGc%]|\{[^{}]*\}")
_ACCELERATOR = re.compile(r"&(?!&)(\w)")


class I18nError(Exception):
    """Invalid translation request (bad language code, missing file, wrong placeholders)."""


@dataclass
class Message:
    msgid: str
    msgctxt: str | None = None
    msgid_plural: str | None = None
    msgstr: list[str] = field(default_factory=lambda: [""])
    refs: list[str] = field(default_factory=list)
    fuzzy: bool = False

    @property
    def key(self) -> str:
        return (self.msgctxt + "\x04" if self.msgctxt is not None else "") + self.msgid


def check_language(language: str) -> str:
    if not re.fullmatch(r"[a-z]{2,3}(_[A-Za-z0-9]{2,4})?", language):
        raise I18nError(f"invalid language code: {language!r} (use for example pt_BR)")
    return language


def _confined(addon_dir: Path, path: Path) -> Path:
    """Refuses a path whose real location (symlinks resolved) leaves the add-on folder."""
    root = addon_dir.resolve()
    if not path.resolve().is_relative_to(root):
        raise I18nError(f"path leaves the add-on folder: {path.name}")
    return path


def po_path(addon_dir: Path, language: str) -> Path:
    return _confined(addon_dir, addon_dir / "locale" / check_language(language) / "LC_MESSAGES" / f"{LOCALE_FILE}.po")


def _literal(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _literal(node.left), _literal(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def python_files(addon_dir: Path) -> list[Path]:
    return sorted(
        p
        for p in addon_dir.rglob("*.py")
        if not any(part in _SKIP_DIRS for part in p.relative_to(addon_dir).parts)
    )


def _parse(path: Path) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8-sig"))
    except (SyntaxError, ValueError, OSError):
        return None


def extract_messages(addon_dir: Path) -> list[Message]:
    """Every string the add-on passes to _(), ngettext(), pgettext()... (static literals only)."""
    found: dict[str, Message] = {}
    for path in python_files(addon_dir):
        tree = _parse(path)
        if tree is None:
            continue
        rel = path.relative_to(addon_dir).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            spec = _GETTEXT_CALLS.get(_call_name(node))
            if spec is None:
                continue
            ctx_i, id_i, pl_i = spec
            args = node.args
            if len(args) <= max(i for i in (ctx_i, id_i, pl_i) if i is not None):
                continue
            msgid = _literal(args[id_i])
            if not msgid:
                continue
            msgctxt = _literal(args[ctx_i]) if ctx_i is not None else None
            plural = _literal(args[pl_i]) if pl_i is not None else None
            message = Message(msgid, msgctxt, plural, [""] * (2 if plural else 1))
            entry = found.setdefault(message.key, message)
            entry.refs.append(f"{rel}:{node.lineno}")
    return list(found.values())


def _defines_underscore(tree: ast.Module) -> bool:
    """True when `_` is bound at module level (NVDA's initTranslation sets it on the module)."""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "_":
            return True
        if isinstance(node, (ast.Import, ast.ImportFrom)) and any((a.asname or a.name) == "_" for a in node.names):
            return True
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if any(isinstance(t, ast.Name) and t.id == "_" for t in targets):
            return True
    return False


def modules_without_translation_setup(addon_dir: Path) -> list[str]:
    """Modules that call _() but never call initTranslation() nor define `_` themselves."""
    modules = []
    for path in python_files(addon_dir):
        tree = _parse(path)
        if tree is None:
            continue
        uses = False
        ready = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = _call_name(node)
                uses = uses or name in _GETTEXT_CALLS
                ready = ready or name == "initTranslation"
        ready = ready or _defines_underscore(tree)
        if uses and not ready:
            modules.append(path.relative_to(addon_dir).as_posix())
    return modules


def untranslated_literals(addon_dir: Path) -> list[dict[str, object]]:
    """Literals passed to NVDA/wx calls that show or speak text without going through gettext.

    This is a position fact (where the literal sits in the call), not a judgement:
    Claude decides which ones are user-facing text.
    """
    result: list[dict[str, object]] = []
    for path in python_files(addon_dir):
        tree = _parse(path)
        if tree is None:
            continue
        rel = path.relative_to(addon_dir).as_posix()
        wrapped: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _call_name(node) in _GETTEXT_CALLS:
                wrapped.update(id(inner) for inner in ast.walk(node))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or id(node) in wrapped:
                continue
            candidates: list[ast.AST] = []
            if _call_name(node) in _UI_CALLS:
                candidates.extend(node.args)
            candidates.extend(k.value for k in node.keywords if k.arg in _UI_KEYWORDS)
            for candidate in candidates:
                for inner in ast.walk(candidate):
                    if (
                        isinstance(inner, ast.Constant)
                        and isinstance(inner.value, str)
                        and id(inner) not in wrapped
                        and re.search(r"[^\W\d_]{3,}", inner.value)
                    ):
                        result.append({"file": rel, "line": inner.lineno, "text": inner.value[:120]})
    return result


# ---------------------------------------------------------------------------
# .po files
# ---------------------------------------------------------------------------


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")


def _unquote(token: str) -> str:
    token = token.strip()
    if len(token) < 2 or not (token.startswith('"') and token.endswith('"')):
        raise I18nError(f"malformed .po line: {token[:60]!r}")
    return re.sub(r'\\(["\\nrt])', lambda m: {"n": "\n", "r": "\r", "t": "\t"}.get(m.group(1), m.group(1)), token[1:-1])


def parse_po(text: str) -> tuple[dict[str, str], list[Message]]:
    """Returns (header fields, messages). Obsolete (#~) entries are dropped."""
    messages: list[Message] = []
    current: Message | None = None
    field_name = ""
    index = 0
    fuzzy_next = False
    refs: list[str] = []

    def flush() -> None:
        nonlocal current
        if current is not None:
            messages.append(current)
        current = None

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush()
            field_name = ""
            continue
        if line.startswith("#~"):
            continue
        if line.startswith("#,"):
            fuzzy_next = fuzzy_next or "fuzzy" in line
            continue
        if line.startswith("#:"):
            refs = line[2:].split()
            continue
        if line.startswith("#"):
            continue
        if line.startswith("msgctxt "):
            flush()
            current = Message("", msgctxt=_unquote(line[8:]), refs=refs, fuzzy=fuzzy_next)
            refs, fuzzy_next, field_name = [], False, "msgctxt"
        elif line.startswith("msgid_plural "):
            if current is None:
                raise I18nError("msgid_plural without msgid")
            current.msgid_plural = _unquote(line[13:])
            current.msgstr = ["", ""]
            field_name = "msgid_plural"
        elif line.startswith("msgid "):
            if current is None or field_name not in ("", "msgctxt"):
                flush()
                current = Message("", refs=refs, fuzzy=fuzzy_next)
                refs, fuzzy_next = [], False
            current.msgid = _unquote(line[6:])
            field_name = "msgid"
        elif line.startswith("msgstr"):
            if current is None:
                raise I18nError("msgstr without msgid")
            match = re.match(r"msgstr(?:\[(\d+)\])?\s+(.*)", line)
            if match is None:
                raise I18nError(f"malformed .po line: {line[:60]!r}")
            index = int(match.group(1) or 0)
            while len(current.msgstr) <= index:
                current.msgstr.append("")
            current.msgstr[index] = _unquote(match.group(2))
            field_name = "msgstr"
        elif line.startswith('"'):
            if current is None:
                continue
            chunk = _unquote(line)
            if field_name == "msgctxt":
                current.msgctxt = (current.msgctxt or "") + chunk
            elif field_name == "msgid":
                current.msgid += chunk
            elif field_name == "msgid_plural":
                current.msgid_plural = (current.msgid_plural or "") + chunk
            elif field_name == "msgstr":
                current.msgstr[index] += chunk
    flush()
    header: dict[str, str] = {}
    body: list[Message] = []
    for message in messages:
        if message.msgid == "" and message.msgctxt is None:
            for part in message.msgstr[0].split("\n"):
                name, sep, value = part.partition(":")
                if sep:
                    header[name.strip()] = value.strip()
        else:
            body.append(message)
    return header, body


def _header_text(language: str, project: str) -> str:
    return (
        f"Project-Id-Version: {project}\n"
        f"Language: {language}\n"
        "MIME-Version: 1.0\n"
        "Content-Type: text/plain; charset=UTF-8\n"
        "Content-Transfer-Encoding: 8bit\n"
        "Plural-Forms: nplurals=2; plural=(n > 1);\n"
    )


def format_po(language: str, project: str, messages: list[Message], header_text: str = "") -> str:
    out = ['msgid ""', f'msgstr "{_escape(header_text or _header_text(language, project))}"', ""]
    for m in messages:
        if m.refs:
            out.append("#: " + " ".join(m.refs[:4]))
        if m.fuzzy:
            out.append("#, fuzzy")
        if m.msgctxt is not None:
            out.append(f'msgctxt "{_escape(m.msgctxt)}"')
        out.append(f'msgid "{_escape(m.msgid)}"')
        if m.msgid_plural is not None:
            out.append(f'msgid_plural "{_escape(m.msgid_plural)}"')
            for i, s in enumerate(m.msgstr):
                out.append(f'msgstr[{i}] "{_escape(s)}"')
        else:
            out.append(f'msgstr "{_escape(m.msgstr[0])}"')
        out.append("")
    return "\n".join(out)


def _read_po(path: Path) -> tuple[dict[str, str], list[Message]]:
    if not path.is_file():
        return {}, []
    return parse_po(path.read_text(encoding="utf-8-sig"))


def sync_po(addon_dir: Path, language: str) -> dict[str, object]:
    """Creates or updates locale/<language>/LC_MESSAGES/nvda.po from the code.

    Translations already in the file are kept; new strings are added empty; strings
    the code no longer uses are dropped.
    """
    path = po_path(addon_dir, language)
    header, old = _read_po(path)
    previous = {m.key: m for m in old}
    merged: list[Message] = []
    added = 0
    for message in extract_messages(addon_dir):
        kept = previous.get(message.key)
        if kept is not None:
            kept.refs = message.refs
            kept.msgid_plural = message.msgid_plural or kept.msgid_plural
            merged.append(kept)
        else:
            merged.append(message)
            added += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    header_text = "".join(f"{k}: {v}\n" for k, v in header.items())
    path.write_text(
        format_po(language, addon_dir.name, merged, header_text), encoding="utf-8", newline="\n"
    )
    removed = len(previous) - (len(merged) - added)
    return {"po": path.relative_to(addon_dir).as_posix(), "total": len(merged), "added": added, "removed": removed}


def placeholders(text: str) -> list[str]:
    return sorted(_PLACEHOLDER.findall(text))


def check_translation(source: str, translated: str) -> str | None:
    """Reason the translation is unsafe to ship, or None."""
    if placeholders(source) != placeholders(translated):
        return f"placeholders differ: {placeholders(source)} vs {placeholders(translated)}"
    if source.count("\n") != translated.count("\n"):
        return "different number of line breaks"
    if "&" in source and "&" not in translated and _ACCELERATOR.search(source):
        return "the source has a menu accelerator (&) and the translation lost it"
    return None


def pending_messages(addon_dir: Path, language: str, offset: int = 0, limit: int = 100) -> dict[str, object]:
    _, messages = _read_po(po_path(addon_dir, language))
    pending = [m for m in messages if not all(m.msgstr) or m.fuzzy]
    page = pending[offset : offset + limit]
    return {
        "total_pending": len(pending),
        "offset": offset,
        "messages": [
            {
                "key": m.key,
                "msgid": m.msgid,
                "msgid_plural": m.msgid_plural,
                "context": m.msgctxt,
                "where": m.refs[:2],
            }
            for m in page
        ],
    }


def apply_translations(
    addon_dir: Path, language: str, translations: dict[str, str | list[str]]
) -> dict[str, object]:
    """Writes the supplied translations into the .po (keys come from pending_messages) and builds the .mo."""
    path = po_path(addon_dir, language)
    header, messages = _read_po(path)
    if not messages and not path.is_file():
        raise I18nError("no .po file yet: run i18n_extract first")
    by_key = {m.key: m for m in messages}
    applied = 0
    rejected: list[dict[str, str]] = []
    unknown: list[str] = []
    for key, value in translations.items():
        message = by_key.get(key)
        if message is None:
            unknown.append(key)
            continue
        values = value if isinstance(value, list) else [value]
        if message.msgid_plural is not None and len(values) == 1:
            values = values * 2
        sources = [message.msgid, message.msgid_plural or message.msgid]
        problem = None
        if not values or any(not str(v).strip() for v in values):
            rejected.append({"key": key, "reason": "empty translation"})
            continue
        for i, text in enumerate(values):
            problem = check_translation(sources[min(i, 1)], text)
            if problem:
                break
        if problem:
            rejected.append({"key": key, "reason": problem})
            continue
        message.msgstr = list(values)
        message.fuzzy = False
        applied += 1
    header_text = "".join(f"{k}: {v}\n" for k, v in header.items())
    path.write_text(
        format_po(language, addon_dir.name, messages, header_text), encoding="utf-8", newline="\n"
    )
    mo = compile_mo(addon_dir, language)
    return {"applied": applied, "rejected": rejected, "unknown_keys": unknown, **mo}


# ---------------------------------------------------------------------------
# .mo files
# ---------------------------------------------------------------------------


def compile_mo(addon_dir: Path, language: str) -> dict[str, object]:
    """Compiles nvda.po to nvda.mo next to it; untranslated and fuzzy entries are left out."""
    path = po_path(addon_dir, language)
    header, messages = _read_po(path)
    catalog: dict[bytes, bytes] = {}
    header_text = "".join(f"{k}: {v}\n" for k, v in header.items()) or _header_text(language, addon_dir.name)
    catalog[b""] = header_text.encode("utf-8")
    for m in messages:
        if m.fuzzy or not all(m.msgstr):
            continue
        key = m.msgid + ("\0" + m.msgid_plural if m.msgid_plural is not None else "")
        if m.msgctxt is not None:
            key = m.msgctxt + "\x04" + key
        catalog[key.encode("utf-8")] = "\0".join(m.msgstr).encode("utf-8")
    keys = sorted(catalog)
    ids = strs = b""
    offsets = []
    for k in keys:
        offsets.append((len(ids), len(k), len(strs), len(catalog[k])))
        ids += k + b"\0"
        strs += catalog[k] + b"\0"
    key_start = 28 + 16 * len(keys)
    value_start = key_start + len(ids)
    key_table: list[int] = []
    value_table: list[int] = []
    for id_off, id_len, str_off, str_len in offsets:
        key_table += [id_len, id_off + key_start]
        value_table += [str_len, str_off + value_start]
    blob = struct.pack("Iiiiiii", 0x950412DE, 0, len(keys), 28, 28 + 8 * len(keys), 0, 0)
    blob += struct.pack(f"{len(key_table)}i", *key_table) + struct.pack(f"{len(value_table)}i", *value_table)
    blob += ids + strs
    mo_path = path.with_suffix(".mo")
    mo_path.write_bytes(blob)
    return {"mo": mo_path.relative_to(addon_dir).as_posix(), "mo_entries": len(keys) - 1}


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------


def manifest_translation_path(addon_dir: Path, language: str) -> Path:
    return _confined(addon_dir, addon_dir / "locale" / check_language(language) / "manifest.ini")


def status(addon_dir: Path, language: str) -> dict[str, object]:
    path = po_path(addon_dir, language)
    _, messages = _read_po(path)
    in_code = extract_messages(addon_dir)
    known = {m.key for m in messages}
    translated = [m for m in messages if all(m.msgstr) and not m.fuzzy]
    mo = path.with_suffix(".mo")
    return {
        "language": language,
        "po_exists": path.is_file(),
        "mo_exists": mo.is_file(),
        "strings_in_code": len(in_code),
        "strings_not_in_po": sum(1 for m in in_code if m.key not in known),
        "translated": len(translated),
        "pending": len(messages) - len(translated),
        "manifest_translated": manifest_translation_path(addon_dir, language).is_file(),
        "modules_without_translation_setup": modules_without_translation_setup(addon_dir),
        "literals_outside_gettext": len(untranslated_literals(addon_dir)),
    }
