"""P201 · W-6 step 10 · THE FLIGHT ANSWER on WhatsApp: "how much cheaper is business class from Madrid to Dubai in the quiet season?"

Read: AgAPI's offseason.deltas at its `route` and `route_midweek` levels (F-5, 1.142.0), through the ONE luxury reader (reader.read: the
place as the person named it, resolved against AgAPI's complete destination list, never by the model). Said: DESIGN §4.2's sentences,
which are the site's file (lib/said.json, vendored byte for byte: said.SAID["flight"]) — a percentage, the windows and the measured dates,
NEVER a fare amount (the item carries none). Each phrase is picked by ONE field of the item; nothing is decided here.
  · a gap with both sides observed (the site's <Claim> rule, reader.has_observation) → its §4.2 sentence (+ the first-class basis clause;
    + flight near decay when the reader says near_decay);
  · not_recent → "Not measured recently."; not_measured → nothing (§4.2, Q99);
  · no measured flight at all → §3.1 (c)'s no-data words, said.json's EMPTY — true until Tyler's TAAP
    sitting gives MAD→DXB reviewed rows;
  · a failed read → said.json's UNREAD, never "nothing measured".
Beta scope (one route): the routes are AgAPI's job list (offseason_job.routes) — today MAD→DXB only. No route, city or code is held here.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List, Mapping, Optional

from . import reader as R, said as SAY

log = logging.getLogger(__name__)
F = SAY.SAID["flight"]
LANG = "en"   # §4.2 is English only (EU writes the Spanish before Julia's SF-2)
_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _w(*path: str) -> str:
    node: Any = F
    for p in path:
        node = node[p]
    return node[LANG]


def _date(iso: str) -> str:
    d = date.fromisoformat(str(iso)[:10])
    return f"{d.day} {_MON[d.month - 1]} {d.year}"


def _measured(at: Mapping[str, str]) -> str:
    x, y = _date(at["high"]), _date(at["low"])   # the site's measuredOn(): one date, or both
    return x if x == y else f"{x} and {y}"


def _window(w: Optional[Mapping[str, Any]]) -> Optional[str]:
    """Q88a · a window in words is its parts' labels, as given ("June and July"; "February, July–August and December")."""
    labels = [p.get("label") for p in ((w or {}).get("parts") or []) if p.get("label")]
    if not labels:
        return None
    return labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]


def _place(label: Optional[str], iata: Optional[str]) -> Optional[str]:
    """'Madrid (MAD)' — the label AgAPI's list holds, with its code; a code alone where the list holds no label (never mapped here)."""
    if label and iata:
        return f"{label} ({iata})"
    return label or iata or None


def _to(route: Mapping[str, Any]) -> Optional[str]:
    airport = _place((route.get("airport") or {}).get("label"), (route.get("airport") or {}).get("iata"))
    if route.get("gateway"):   # Q45 · "to ⟨Courchevel 1850⟩, flying into ⟨Geneva (GVA)⟩"
        dest = (route.get("destination") or {}).get("label")
        return _w("gateway").format(destination=dest, airport=airport) if dest and airport else None
    dest = (route.get("destination") or {}).get("label")
    iata = (route.get("airport") or {}).get("iata")
    return _place(dest, iata)


def sentence(level: str, i: Mapping[str, Any]) -> Optional[str]:
    """§4.2's sentence for ONE gap item, or None (no observation on a side, or a field §4.2 needs that the item doesn't carry)."""
    if i.get("kind") != "gap" or i.get("gap_basis") != "lowest_fare" or not R.has_observation(i):
        return None
    f, rt, w = i.get("fare") or {}, i.get("route") or {}, i.get("windows") or {}
    cabin = F["cabin"].get(str(f.get("cabin")), {}).get(LANG)
    stops = F["stops"].get(str(f.get("stops_class")), {}).get(LANG)
    frm = _place((rt.get("origin") or {}).get("label"), (rt.get("origin") or {}).get("iata"))
    to = _to(rt)
    common = {"cabin": cabin, "from": frm, "to": to, "gap": i.get("gap_percent"), "stops": stops, "adults": f.get("adults"),
              "days": f.get("trip_days"), "measured": _measured(i["measured_at"])}
    if level == "route":
        vals = {**common, "low": _window(w.get("low")), "high": _window(w.get("high")), "weekday": f.get("depart_weekday")}
    else:
        wd = f.get("weekdays") or {}
        vals = {**common, "window": _window(w.get("low")), "midweek": wd.get("midweek"), "weekend": wd.get("weekend")}
    if any(v is None for v in vals.values()):
        log.warning("[flights] a %s gap lacks a field §4.2 needs: %s", level, sorted(k for k, v in vals.items() if v is None))
        return None
    said = _w(level).format(Cabin=cabin[:1].upper() + cabin[1:], **vals)
    if f.get("cabin") == "first":
        said += " " + _w("first_basis")
    fr = i.get("freshness") or {}
    if fr.get("state") == "near_decay":
        said += " " + _w("near_decay").format(n=fr.get("age_days"))
    return said


def says(level: str, items: List[Mapping[str, Any]], cabin: Optional[str] = None) -> List[str]:
    """The reader's order is the order (§3.1). `cabin`: the cabin they asked about (Q89: each cabin is its own line, never blended)."""
    out: List[str] = []
    for i in items:
        if cabin and (i.get("fare") or {}).get("cabin") not in (cabin, None):
            continue
        if i.get("kind") == "not_recent":
            out.append(_w("not_recent"))
        elif i.get("kind") == "gap":
            s = sentence(level, i)
            if s:
                out.append(s)
        # not_measured (and a closure, which flights don't have): nothing (§4.2, Q99)
    return out


async def flight_offseason(ctx, a: dict) -> dict:
    cabin = a.get("cabin") if a.get("cabin") in F["cabin"] else None
    lines: List[str] = []
    for level in R.ROUTE_LEVELS:
        r = await R.read({"level": level, R.NAMED: a.get("destination") or ""}, R.ROUTE_LEVELS)
        if not r.get("ok"):
            log.warning("[flights] offseason.deltas %s not read: %s", level, r.get("why"))
            return {"status": "unread", "say": SAY.unread(LANG)}
        lines += says(level, list((r.get("result") or {}).get("items") or []), cabin)
    if not lines:   # nothing measured for this route yet (true until the TAAP sitting's reviewed rows): §3.1 (c)'s words
        return {"status": "none", "say": SAY.empty(LANG)}
    return {"status": "measured", "say": " ".join(lines)}


_OUT = {"type": "object", "properties": {"status": {"type": "string"}, "say": {"type": "string"}}}


def tools() -> List[dict]:
    from agapi.v0 import _t
    return [_t("flight_offseason", "Magellan", flight_offseason,
               "How much lower fares on a route start in the quiet season than the busy one, and leaving midweek instead of the "
               "weekend — measured percentages and dates, never a fare. Use when they ask how much cheaper flying somewhere is off-season. "
               "Say its `say` word for word.",
               {"destination": {"type": "string", "description": "the place they named, as they said it"},
                "cabin": {"type": "string", "enum": sorted(F["cabin"]), "description": "the cabin they asked about, if they said one"}},
               [], _OUT, [], surfaces=("wa",))]   # P239 · W-6 step 10 is the WhatsApp answer (this module's scope); read by agapi.v0.offered_on


__all__ = ["flight_offseason", "sentence", "says", "tools"]
