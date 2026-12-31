#!/usr/bin/env python3
"""Write the translated texts of the Lovelace cards into their files.

A card is shown to every user, and the text command of the panel answers
administrators only, so a card carries its own texts. They stay with the
others, in the ``card`` section of ``locale/<lang>.json``; ``www/build.sh``
runs this to copy the keys each card uses between its ``<texts>`` marks.

Usage::

    python scripts/write_card_texts.py          # write the cards
    python scripts/write_card_texts.py --check  # exit 1 if one is out of date
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

INTEGRATION = Path(__file__).resolve().parent.parent / "custom_components" / "config_auditor"

_BLOCK = re.compile(r"(// <texts>\n).*?(// </texts>\n)", re.S)
_KEY = re.compile(r"""\b_t\(\s*"(\w+)\"""")


def with_texts(source: str, texts: dict[str, dict[str, str]]) -> str:
    """The source of a card, holding the texts of the keys it uses."""
    keys = sorted(set(_KEY.findall(source)))
    lines = [
        f"  {json.dumps(lang)}: "
        + json.dumps({key: card[key] for key in keys}, ensure_ascii=False) + ",\n"
        for lang, card in sorted(texts.items())
    ]
    block = "const TEXTS = {\n" + "".join(lines) + "};\n"
    written, count = _BLOCK.subn(lambda found: found[1] + block + found[2], source)
    if count != 1:
        raise ValueError(f"{count} <texts> block(s), one expected")
    return written


def main(check: bool = False) -> int:
    texts = {
        path.stem: json.loads(path.read_text(encoding="utf-8"))["card"]
        for path in (INTEGRATION / "locale").glob("*.json")
    }
    stale = []
    for path in sorted((INTEGRATION / "www").glob("haca-*-card.js")):
        source = path.read_text(encoding="utf-8")
        written = with_texts(source, texts)
        if written != source:
            stale.append(path.name)
            if not check:
                path.write_text(written, encoding="utf-8", newline="\n")
    if check and stale:
        print(f"Out of date, run www/build.sh: {', '.join(stale)}")
        return 1
    print(f"Card texts written: {', '.join(stale)}" if stale else "Card texts are up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main(check="--check" in sys.argv[1:]))
