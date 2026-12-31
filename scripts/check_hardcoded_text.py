#!/usr/bin/env python3
"""Find text the panel shows without translating it.

``check_untranslated.py`` compares the locale files with one another, so it
cannot see a sentence written straight into ``www/src/*.js``: "Tout supprimer",
"⚠ Maintenant" and half of the optimizer were French for everyone until 1.9.1.

Every string literal is read with a small tokeniser, ``${…}`` taken out, and
what remains between two tags, or in a ``title=``, ``placeholder=``,
``aria-label=`` or ``alt=``, must hold no word outside of ALLOWED. The content
of ``<code>``, ``<pre>`` and ``<style>`` is code. A French accent is looked for
in every other literal too, unless it is the fallback of a key.

Usage::

    python scripts/check_hardcoded_text.py      # report, exit 1 if any
"""
from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from pathlib import Path

SOURCES = (Path(__file__).resolve().parent.parent
           / "custom_components" / "config_auditor" / "www" / "src")

# The same in every language: names, formats and units.
ALLOWED = frozenset("""
    HACA Home Assistant Config Auditor MCP Agent Windows macOS Linux Bearer Authorization
    CSV MD SVG PNG JSON YAML KB MB ID R²
""".split())

_WORD = re.compile(r"[^\W\d_]{2,}")
_NOT_A_WORD = re.compile(r"&\w+;|\S*[/_]\S*")  # an entity, a path, an identifier
_ACCENT = re.compile(r"[àâçéèêëîïôùûÀÂÇÉÈÊ]")
_TEXT_ATTRIBUTE = re.compile(r"\b(?:title|placeholder|aria-label|alt)=\\?[\"']([^\"'<>]*)")
_CODE = re.compile(r"<(style|code|pre)\b.*?(?:</\1>|$)|<!--.*?-->", re.S)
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


def find_hardcoded_text(sources: Path = SOURCES) -> list[str]:
    """`file:line: text` for every text that is not translated."""
    out = []
    for path in sorted(sources.glob("*.js")):
        source = path.read_text(encoding="utf-8")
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


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    found = find_hardcoded_text()
    if not found:
        print("No text of the panel is written in its code.")
        return 0
    print(f"{len(found)} text(s) shown without translation:\n")
    for line in found:
        print(f"  {line}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
