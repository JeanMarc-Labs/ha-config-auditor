#!/usr/bin/env python3
"""Find text shown to the user without translating it.

``check_untranslated.py`` compares the locale files with one another, so it
cannot see a sentence written straight into the code: "Tout supprimer",
"⚠ Maintenant" and half of the optimizer were French for everyone until 1.9.1,
the two cards and most error messages of the server were English.

In the panel and the cards, every string literal is read with a small tokeniser, ``${…}`` taken out, and
what remains between two tags, or in a ``title=``, ``placeholder=``,
``aria-label=`` or ``alt=``, must hold no word outside of ALLOWED. The content
of ``<code>``, ``<pre>`` and ``<style>`` is code. A French accent is looked for
in every other literal too, unless it is the fallback of a key.

In Python, a sentence must not be the value of a name the panel or a
notification shows (SHOWN), nor an argument of ``send_error``. What answers AI
agents (``mcp_server``, ``llm_api.py``) stays in English.

Usage::

    python scripts/check_hardcoded_text.py      # report, exit 1 if any
"""
from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterator
from pathlib import Path

INTEGRATION = Path(__file__).resolve().parent.parent / "custom_components" / "config_auditor"
WWW = INTEGRATION / "www"

# Python names whose value ends up in front of the user.
SHOWN = frozenset("""
    message error errors recommendation description title summary detail details warning warnings
    note reason label hint extra suggestion explanation response reply impact notification
""".split())
FOR_AGENTS = ("mcp_server", "llm_api.py", "tests")

# The same in every language: names, formats and units.
ALLOWED = frozenset("""
    HACA Home Assistant Config Auditor MCP Agent Windows macOS Linux Bearer Authorization
    CSV MD SVG PNG JSON YAML ID R²
""".split())

_WORD = re.compile(r"[^\W\d_]{2,}")
_NOT_A_WORD = re.compile(r"&\w+;|\S*[/_]\S*")  # an entity, a path, an identifier
_ACCENT = re.compile(r"[àâçéèêëîïôùûÀÂÇÉÈÊ]")
_TEXT_ATTRIBUTE = re.compile(r"\b(?:title|placeholder|aria-label|alt)=\\?[\"']([^\"'<>]*)")
_CODE = re.compile(r"<(style|code|pre)\b.*?(?:</\1>|$)|<!--.*?-->", re.S)
# The translations that scripts/write_card_texts.py puts in the cards.
_CARD_TEXTS = re.compile(r"// <texts>\n.*?// </texts>\n", re.S)
# `_t('key', 'fallback')` and `key: 'a.b', fallback: '…'` in mcp_panel.js.
_FALLBACK = re.compile(r"""(?:['"][\w.]+['"]\s*,|fallback:)\s*$""")


def literals(source: str) -> list[tuple[int, str]]:
    """(offset, text) of every literal; ``${…}`` becomes a space, its own literals come apart."""
    found: list[tuple[int, str]] = []

    def quoted(at: int, quote: str) -> int:
        """Read the literal that opens at *at*; return where it ends."""
        text, i = [], at + 1
        while source[i] != quote:
            if source[i] == "\\":
                text.append(" " if source[i + 1] in "nt" else source[i + 1])
                i += 2
            elif quote == "`" and source.startswith("${", i):
                i = code(i + 2, nested=True)
                text.append(" ")
            else:
                text.append(source[i])
                i += 1
        found.append((at, "".join(text)))
        return i + 1

    def code(i: int, *, nested: bool = False) -> int:
        last = ""  # what a `/` follows tells a division from a regular expression
        while i < len(source):
            char = source[i]
            if nested and char == "}":
                return i + 1
            if char == "{":
                i, last = code(i + 1, nested=True), "}"
            elif source.startswith("//", i):
                i = source.find("\n", i) % (len(source) + 1)
            elif source.startswith("/*", i):
                i = source.index("*/", i) + 2
            elif char == "/" and last in "(,=:[!&|?{};+>":
                i, last = i + _REGEX.match(source, i).end() - i, ")"
            elif char in "'\"`":
                i, last = quoted(i, char), ")"
            else:
                if not char.isspace():
                    last = "=" if source[max(0, i - 5):i + 1] == "return" else char
                i += 1
        return i

    code(0)
    return sorted(found)


_REGEX = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\\\[])+/")


def shown(text: str) -> Iterator[str]:
    """The parts of a literal of HTML that a user reads."""
    yield from _TEXT_ATTRIBUTE.findall(text)
    first = re.search(r"[<>]", text)
    if first is None or ("<" not in text and "{" in text):  # a sentence, or a style sheet
        return
    if first[0] == ">":  # opens inside a tag
        text = text[first.end():]
    last = text.rfind("<")
    if last >= 0 and ">" not in text[last:]:  # closes inside one
        text = text[:last]
    yield from re.split(r"<[^>]*>", text)


def panel_sources() -> list[Path]:
    return sorted([*(WWW / "src").glob("*.js"), *WWW.glob("haca-*-card.js")])


def find_hardcoded_text(sources: list[Path] | None = None) -> list[str]:
    """`file:line: text` for every text of the panel and the cards that is not translated."""
    out = []
    for path in panel_sources() if sources is None else sources:
        source = _CARD_TEXTS.sub(lambda found: "\n" * found[0].count("\n"), path.read_text(encoding="utf-8"))
        for at, text in literals(source):
            text = _CODE.sub(" ", text)
            bad = [
                part for part in shown(text)
                if set(_WORD.findall(_NOT_A_WORD.sub(" ", part))) - ALLOWED
            ]
            if not bad and _ACCENT.search(text) and not _FALLBACK.search(source[max(0, at - 60):at]):
                bad = [text]
            line = source.count("\n", 0, at) + 1
            out += [f"{path.name}:{line}: {' '.join(part.split())[:100]}" for part in bad]
    return out


def _written(node: ast.AST) -> Iterator[str]:
    """The texts an expression can give, the values of an f-string left out."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.JoinedStr):
        yield "".join(part.value if isinstance(part, ast.Constant) else " " for part in node.values)
    elif isinstance(node, ast.BinOp):
        yield from _written(node.left)
        yield from _written(node.right)
    elif isinstance(node, ast.IfExp):
        yield from _written(node.body)
        yield from _written(node.orelse)
    elif isinstance(node, ast.BoolOp):
        for value in node.values:
            yield from _written(value)
    elif isinstance(node, (ast.List, ast.Tuple)):
        for element in node.elts:
            yield from _written(element)


def _shown_values(node: ast.AST) -> Iterator[ast.AST]:
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values, strict=True):
            if isinstance(key, ast.Constant) and key.value in SHOWN:
                yield value
    elif isinstance(node, ast.Call):
        yield from (keyword.value for keyword in node.keywords if keyword.arg in SHOWN)
        if isinstance(node.func, ast.Attribute) and node.func.attr == "send_error":
            yield from node.args[2:]
    elif isinstance(node, ast.Assign):
        for target in node.targets:
            name = target.slice if isinstance(target, ast.Subscript) else target
            if getattr(name, "id", None) in SHOWN or getattr(name, "value", None) in SHOWN:
                yield node.value


def find_python_sentences(sources: list[Path] | None = None) -> list[str]:
    """`file:line: text` for every sentence the server sends as it is written."""
    if sources is None:
        sources = [
            path for path in sorted(INTEGRATION.rglob("*.py"))
            if path.relative_to(INTEGRATION).parts[0] not in FOR_AGENTS
        ]
    return [
        f"{path.name}:{value.lineno}: {' '.join(text.split())[:100]}"
        for path in sources
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        for value in _shown_values(node)
        for text in _written(value)
        if re.search(r"[^\W\d_]{2,}\W* \W*[^\W\d_]{2,}", text)
    ]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    found = find_hardcoded_text() + find_python_sentences()
    if not found:
        print("No text shown to the user is written in the code.")
        return 0
    print(f"{len(found)} text(s) shown without translation:\n")
    for line in found:
        print(f"  {line}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
