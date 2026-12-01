"""Sasha 434 · THE SITE'S OWN SENTENCES, said by Julia — so she says what the site says (Tyler 1 Dec: one source for the count line and the
"not measured yet" wording).

The words are the site's file (luxuryoffseason lib/said.json), vendored byte for byte by scripts/vendor_luxury_said.py into site_said/ —
never typed here. Which sentence a read gets is the site's own rule, read from the SAME reader answer the site renders:
  · a list (app/page.tsx's destinations, app/d/[key]'s hotels): its not_measured items are counted, never listed — ONE count line (Q86);
  · one destination read by its key (app/d/[key]): a not_measured item is its name, then EMPTY;
  · a destination list with no items: EMPTY; a hotel list with no items: nothing (the site shows no hotels section).
"""
from __future__ import annotations

import json
import pathlib
from typing import Any, List, Mapping, Optional

from . import reader as R

HERE = pathlib.Path(__file__).parent / "site_said"
SAID = json.loads((HERE / "said.json").read_text(encoding="utf-8"))


def unread(lang: str) -> str:
    return SAID["unread"][lang]


def empty(lang: str) -> str:
    return SAID["empty"][lang]


def count_line(unmeasured: int, of: str, lang: str) -> Optional[str]:
    """The site's countLine(): none when nothing is unmeasured."""
    if unmeasured <= 0:
        return None
    return SAID["count_line"][of]["one" if unmeasured == 1 else "other"][lang].replace("{n}", str(unmeasured))


def site_says(args: Mapping[str, Any], result: Mapping[str, Any], lang: str) -> List[str]:
    """The sentences the site prints for THIS read of the reader (args: Julia's tool input; result: the reader's answer). A not_held or
    not_a_destination answer has no items: the site has no sentence of these for it (its own 404), so none."""
    items = result.get("items") if isinstance(result, Mapping) else None
    if not isinstance(items, list):
        return []
    unmeasured = sum(1 for i in items if isinstance(i, Mapping) and i.get("kind") == "not_measured")
    if result.get("level") == "hotel":
        line = count_line(unmeasured, "hotels", lang)
        return [line] if line else []
    if not items:
        return [empty(lang)]
    if any(isinstance(args.get(k), str) and args[k].strip() for k in (R.NAMED, "destination_key")):   # one place, by its key
        return [empty(lang)] if unmeasured else []
    line = count_line(unmeasured, "destinations", lang)
    return [line] if line else []


__all__ = ["SAID", "unread", "empty", "count_line", "site_says"]
