"""Sasha 419 · THE LUXURY READER, for Julia: AgAPI's offseason.deltas (DESIGN §3.1), the ONE source of every figure she says.

Read with Sasha's own key (§3.1 (b); KANOE 13:29) through the one route (agapi_route's pinned family "offseason", live) and the one
transport (agapi_route.post). Typed by the vendored contract (kanoe_contract): the op by OP, the request's fields and levels by
OffseasonDeltasIn. A failed call (not configured, timeout, non-200, unknown_operation until CR 229) is UNREAD — never "nothing measured".
"""
from __future__ import annotations

import typing
from typing import Any, Dict, List, Mapping

import kanoe_contract as KC

FAMILY = "offseason"
TIMEOUT_S = 10.0
#: Phase 1 (Sasha 419): no live "check my dates" — the stay level (one stay, check_in + nights) is not offered to Julia yet
PHASE1_LEVELS = ("destination", "hotel")
#: P201 · W-6 step 10 · the flight levels (F-5, AgAPI 1.142.0): read by Sasha's WhatsApp answer (products/luxury/flights.py). Julia's own
#: tool keeps PHASE1_LEVELS until SF-2.
ROUTE_LEVELS = ("route", "route_midweek")
#: Sasha 433 · a key or id the reader does not hold is REFUSED by name (DESIGN §3.1, AgAPI 1.125.0) — a fact about the place, never "unread"
REFUSED_RULES = ("unknown_key", "not_in_destination")


def _hints() -> Dict[str, Any]:
    return typing.get_type_hints(KC.OffseasonDeltasIn)


def level_reads(level: str) -> Dict[str, List[str]]:
    """Sasha 433 · what a level reads — AgAPI's own table, published in the package (RULES[...].level_reads, generated from the reader's
    LEVEL_READS), never copied here. A field a level does not read is refused by AgAPI (not_at_level), so it is never sent."""
    return KC.RULES[KC.OP.OFFSEASON_DELTAS]["level_reads"][level]


#: Sasha 432 · the place as the person named it — resolved by THIS code against AgAPI's complete list (resolve()), never by the model
#: reading a list. Not a field of AgAPI's request: request_body() never sends it.
NAMED = "destination"


def tool_input_schema() -> Dict[str, Any]:
    """The tool's input, FROM the published request type: its levels (Phase 1's) and its fields (the stay-only ones held back),
    plus the place as the person named it (NAMED, Sasha 432)."""
    h = _hints()
    levels = [lv for lv in typing.get_args(h["level"]) if lv in PHASE1_LEVELS]
    props: Dict[str, Any] = {"level": {"type": "string", "enum": levels}, NAMED: {"type": "string"}}
    for lv in levels:   # Sasha 433 · the fields Phase 1's levels read, from AgAPI's published table
        for name in (*level_reads(lv)["required"], *level_reads(lv)["optional"]):
            if name in h:
                props[name] = {"type": "string"}
    return {"type": "object", "properties": props, "required": ["level"]}


def request_body(args: Mapping[str, Any], levels: tuple = PHASE1_LEVELS) -> Dict[str, Any]:
    """The model's tool input → the request AgAPI reads: only the fields ITS LEVEL reads (AgAPI's published level_reads), strings only.
    `levels`: the levels this caller may read (Julia: PHASE1_LEVELS; the flight answer: ROUTE_LEVELS)."""
    level = args.get("level")
    body: Dict[str, Any] = {"level": level if level in levels else levels[0]}
    reads = level_reads(body["level"])
    for k in (*reads["required"], *reads["optional"]):
        v = args.get(k)
        if isinstance(v, str) and v.strip():
            body[k] = v.strip()
    return body


async def deltas(args: Mapping[str, Any], levels: tuple = PHASE1_LEVELS) -> Dict[str, Any]:
    """{"ok": True, "result": the reader's answer} or {"ok": False, "why": a code}. Nothing else is ever returned."""
    from agapi import agapi_route as AR
    url, key = await AR.client_for(FAMILY)
    if not key:
        return {"ok": False, "why": "not_configured"}
    env = await AR.post(url, key, KC.OP.OFFSEASON_DELTAS, request_body(args, levels), TIMEOUT_S)   # Sasha 427 · the package builds the request
    res = env.get("result") if isinstance(env, dict) and env.get("ok") else None
    err = ((env or {}).get("error") or {}) if isinstance(env, dict) else {}
    det = err.get("details") if isinstance(err.get("details"), Mapping) else {}
    if err.get("code") == KC.ERR.INVALID_INPUT and det.get("rule") in REFUSED_RULES:
        # Sasha 433 · AgAPI does not hold this key or hotel: the site's 404, said — never "unread", never "not measured"
        field = str(det.get("path") or "").lstrip("/")
        return {"ok": True, "result": {"not_held": {"field": field, "value": request_body(args, levels).get(field), "rule": det["rule"]}}}
    if not isinstance(res, dict) or not isinstance(res.get("items"), list):
        return {"ok": False, "why": str(err.get("code") or "unreadable")}
    return {"ok": True, "result": res}



def _plain(name: Any) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode().casefold()
    return " ".join("".join(ch if ch.isalnum() else " " for ch in t).split())


async def read(args: Mapping[str, Any], levels: tuple = PHASE1_LEVELS) -> Dict[str, Any]:
    """Sasha 432 · WHAT JULIA'S TOOL READS — whole, from AgAPI, never a partial list (US 2314 J3: the list was cut at 60,000 characters
    — 30 of 88 destinations — and she denied #40 Ras Al Khaimah and #44 Mauritius, both measured).
      · a place NAMED: this code reads AgAPI's complete destination list, finds the place by its name (or key), and reads THAT
        destination (or its hotels) from AgAPI by its key. What she gets is AgAPI's answer for that place, nothing else;
      · a name AgAPI's complete list does not hold: {"not_a_destination": the name, "destinations": every name AgAPI lists, ranked}
        — never "not measured": only an item whose kind is not_measured says that;
      · no place: the ranked list, whole.
    → {"ok": True, "result": ...} or {"ok": False, "why": a code} (unread)."""
    named = args.get(NAMED)
    if not (isinstance(named, str) and named.strip()):
        return await deltas(args, levels)
    every = await deltas({"level": "destination"})   # the complete destination list: the one place names are resolved
    if not every["ok"]:
        return every
    want = _plain(named)
    hit = next((i for i in every["result"]["items"] if isinstance(i, Mapping) and want in (_plain(i.get("destination_name")),
                                                                                          _plain(i.get("destination_key")))), None)
    if hit is None:
        return {"ok": True, "result": {"not_a_destination": named.strip(),
                                       "destinations": [i.get("destination_name") for i in every["result"]["items"] if isinstance(i, Mapping)]}}
    return await deltas({**{k: v for k, v in args.items() if k != NAMED}, "destination_key": hit["destination_key"]}, levels)


def has_observation(i: Mapping[str, Any]) -> bool:
    """The site's <Claim> rule (DESIGN §4, R5), for speech: a gap needs both sides observed; a closure its own window's side."""
    ids, at = i.get("observation_ids"), i.get("measured_at")
    if not isinstance(ids, Mapping) or not isinstance(at, Mapping):
        return False
    if i.get("kind") == "gap":
        return bool(ids.get("high")) and bool(ids.get("low")) and bool(at.get("high")) and bool(at.get("low"))
    c = i.get("closure")
    if i.get("kind") == "closure" and isinstance(c, Mapping) and c.get("window") in ("high", "low"):
        return bool(ids.get(c["window"])) and bool(at.get(c["window"]))
    return False


def items(outputs: List[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    return [i for o in outputs for i in (o.get("items") or []) if isinstance(i, Mapping)]


__all__ = ["FAMILY", "PHASE1_LEVELS", "ROUTE_LEVELS", "NAMED", "REFUSED_RULES", "level_reads", "tool_input_schema", "request_body", "deltas", "read", "has_observation", "items"]
