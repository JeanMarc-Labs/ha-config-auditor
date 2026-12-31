#!/usr/bin/env python3
"""Find translation keys that nothing references any more.

The panel reads its strings through ``t('config.foo')``, which resolves to
``panel.config.foo`` in the ``locale/`` files. Keys accumulate: a feature is
dropped, its strings stay behind in all 13 files. This walks
``locale/en.json``, the ``panel`` subtree and the sections the server and the
cards read, and reports every key that appears in no source file.

``translations/`` is left out: Home Assistant itself reads it, so absence from
our sources proves nothing there.

A key counts as referenced when any of four traces appears in the sources: its
full dotted path, its last segment as a bare word, its parent path, or the
beginning of its last segment in a string that goes on with a value. The last
two cover keys assembled at runtime — ``compliance.js`` writes
``t(`diag_prompts.proposed.${proposedKey}`)``, and ``yaml_writer.py`` writes
``f"rejected_{domain}"``. Together they make the report deliberately
conservative: anything it flags has no literal trace at all.

Usage::

    python scripts/check_translation_keys.py            # report, exit 1 if any
    python scripts/check_translation_keys.py --list     # report, always exit 0
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INTEGRATION = REPO_ROOT / "custom_components" / "config_auditor"
LOCALE = INTEGRATION / "locale"

# Directories under the integration that hold no code referencing a panel key.
SKIP_DIRS = {"tests", "translations", "locale", "fonts", "data", "brand", "__pycache__"}


def iter_keys(node: dict, prefix: str = "") -> list[str]:
    """Return every leaf path in ``node``, dotted, relative to ``prefix``."""
    out: list[str] = []
    for key, value in node.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out.extend(iter_keys(value, path))
        else:
            out.append(path)
    return out


def source_files() -> list[Path]:
    """Every file that can plausibly name a translation key."""
    # The panel sources, plus the two standalone Lovelace cards that live
    # beside the built bundle. haca-panel*.js is that bundle — skipping it
    # keeps the corpus from counting src/ twice.
    files = [
        p for p in (INTEGRATION / "www").rglob("*.js")
        if not p.name.startswith("haca-panel.")
    ]
    for py in INTEGRATION.rglob("*.py"):
        if any(part in SKIP_DIRS for part in py.relative_to(INTEGRATION).parts):
            continue
        files.append(py)
    return sorted(files)


def find_dead_keys() -> tuple[list[str], int, int]:
    """Return (dead keys, total keys, files scanned)."""
    en = json.loads((LOCALE / "en.json").read_text(encoding="utf-8"))
    keys = iter_keys(en)

    files = source_files()
    corpus = "\n".join(p.read_text(encoding="utf-8") for p in files)
    # Two passes over the 4 MB corpus, rather than re-scanning it once per key:
    # every dotted path (quoted or not, so a template literal counts) and every
    # bare identifier.
    dotted = set(re.findall(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+", corpus))
    words = set(re.findall(r"[A-Za-z_]\w*", corpus))
    begun = tuple(set(re.findall(r"""["'`.](\w+_)\$?\{""", corpus)))

    dead = []
    for key in keys:
        path = key.removeprefix("panel.")  # as t() is given it
        parent, _, segment = path.rpartition(".")
        if path in dotted or segment in words or parent in dotted or segment.startswith(begun):
            continue
        dead.append(key)
    return sorted(dead), len(keys), len(files)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--list", action="store_true",
        help="report and exit 0 (for the one-off cleanup, not for CI)",
    )
    args = parser.parse_args()

    dead, total, scanned = find_dead_keys()
    print(f"{total} keys in locale/en.json, {scanned} source files scanned")
    if not dead:
        print("No dead keys.")
        return 0

    print(f"\n{len(dead)} key(s) referenced nowhere "
          f"(~{len(dead) * 13} strings across the 13 language files):\n")
    for key in dead:
        print(f"  {key}")
    return 0 if args.list else 1


if __name__ == "__main__":
    sys.exit(main())
