"""T-1 · THE TRIP PLANNER'S DOOR — a general trip request ("cheapest five-star vacation in Asia in December") → AgAPI's trips.best
(docs/TRIP-PLANNER-BUILD-PLAN.md, Applied-Diligence; EU row 2365; Tyler accepted Q104–Q114, 2 Dec 2026). Sasha only PASSES THE PERSON'S
WORDS: AgAPI resolves them (T-2) and plans (T-3/T-4). One tool, plan_trip [Magellan].

What Sasha holds, and what she never does:
  · the op's fields, required list and goal values come from the vendored contract (kanoe_contract.TripsBestIn / REQUIRED) — never typed
    here. Stars and cabin are NOT inputs: five-star and business come from the profile (the contract says so), so they are not extracted.
  · `when` is their words ("December", "now", "next week") — AgAPI turns them into the Sunday (Q113, config.PLANNER.min_lead_days).
  · `region` is their words for an OPEN question ("Asia", "South America", "anywhere") — AgAPI resolves it from the seed (T-0).
  · `destination` is a NAMED place, exactly as they said it ("Bali", "Dubai") — searched live by TAAP. Destination OR region, never both.
  · `origin` exactly as they said it — a city or a code ("Madrid", "Tokyo", "MAD"); Sasha never converts it (Tyler, US row 2369: no
    allowlist — TAAP decides at read time). Never guessed (Q112): missing → asked ONCE through the one pending-question record
    (s2_memory.step_pending, as Sasha 437's retry); missing again → no second question.
  · AgAPI's result `refused` (rule origin_not_found / destination_not_found, with the words TAAP didn't resolve) → asked again ONCE,
    through the same record; refused again → said, never a guess.
  · NO region, destination or airport list lives in Sasha (tests/test_t1_trip_planner.py's ratchet).
  · Every price said is AgAPI's own field (amount_minor + currency, with its measured_at), formatted only. The total is AgAPI's `total`
    (two separate bookings, Q114) — never a sum made here. No itinerary → no price.
  · T-5 · AgAPI still reading (status checking / nothing_read_yet): the act is WRITTEN DOWN first ({act_id, end_user} in the account's
    memory, kind WAITING — Sasha 183: a watcher held only in memory dies with a deploy), then trips.answer {act_id, end_user} is read on
    an interval (ANSWER_EVERY_S; no time is promised) until ready or refused, and the answer is said on the person's door through the
    ONE outcome send (booking_signer/channel.tell). trips.best is never called again for a result (the same key only replays it).
"""
from __future__ import annotations

import hashlib
import json
import logging
import typing
from typing import Any, Dict, List, Optional

import kanoe_contract as KC
from kanoe_contract import ERR, OP

log = logging.getLogger("agapi.trip_planner")

TOOL = "plan_trip"
TIMEOUT_S = 30.0
_IN = typing.get_type_hints(KC.TripsBestIn)                       # the op's own fields, from the contract
GOALS = list(typing.get_args(_IN["goal"]))                       # cheapest · biggest_discount · best_value (Q110)
REQUIRED = [f for f in KC.REQUIRED["TripsBestIn"] if f != "end_user"]   # what the person must have said (the end user is ours)

#: the one question per missing field — asked once (Q112); `goal` is in the contract's required list, so it can be asked too
ASK = {"origin": "Where would you fly from?",
       "when": "When would you like to go — a month, or now?",
       "goal": "Should I look for the cheapest, the biggest discount, or the best value?"}
#: AgAPI's result refused (TAAP didn't resolve their words) → the field to ask again, once
NOT_FOUND = {"origin_not_found": "origin", "destination_not_found": "destination"}
AGAIN = {"origin": "I couldn't find “{said}” as a place to fly from. Which city or airport do you mean?",
         "destination": "I couldn't find “{said}” as a place to go. Which place do you mean?"}
FIELD_WORDS = {"destination": "where you'd like to go", "origin": "the airport you'd fly from", "when": "when you'd like to go", "goal": "what to look for"}
GOAL_WORDS = {"cheapest": "the cheapest", "biggest_discount": "the biggest discount", "best_value": "the best value"}
REFUNDABLE = {"yes": "free cancellation", "no": "non-refundable", "unknown": "cancellation terms not read"}
#: P121 · every answer that plans nothing ends on ITS OWN next step, so the model has nothing to fill: plan_trip's `say` is said by
#: code and the turn ends on it (voice.SAID_AS_GIVEN) — no place she offers, no tool she calls after it (found live, P119: "Bangkok,
#: Tokyo or Bali … popular in March", then get_total / get_trip). The one table of those words:
NOT_BUILT = ("The trip planner isn't switched on yet, so nothing was checked. I've noted what you asked for the team; "
             "once it's on, ask me again and I'll plan it from your words.")
#: AgAPI's typed refusals at the call carry their OWN next step ("…name a place there and I'll check it live", "Say a month … or
#: \"now\"", agapi_service/trips.py): said as given, never a second copy of the step here
CALL_REFUSALS = ("region_not_measured", "date_phrase")
NOT_SENT = {"no_end_user": "The trip planner doesn't know you yet, so nothing was checked. Ask me again in a minute.",
            "unreachable": "I couldn't reach the trip planner, so nothing was checked. Ask me again in a minute.",
            "not_taken": "The trip planner couldn't take that, so nothing was checked."}

_DESCRIPTION = (
    "A general trip request — 'cheapest five-star vacation in Asia in December', 'best hotel + flight anywhere right now', 'biggest "
    "discount anywhere', 'cheapest vacation in South America now'. Pass THEIR words; AgAPI resolves them. Never ask about stars or cabin "
    "(five-star and business come from their profile). Never guess an origin. Say `say` as given; if it has `itineraries`, every price is "
    "in them exactly as written — never add, round or estimate one. Its answer is said for you and ends your turn: add nothing after it.")
_PROPS = {
    "origin": {"type": "string", "minLength": 2, "maxLength": 80,
               "description": "ONLY if they said where they'd fly from: EXACTLY their words ('Madrid', 'Tokyo', 'MAD') — never converted. Omit otherwise."},
    "destination": {"type": "string", "minLength": 2, "maxLength": 120,
                    "description": "ONLY a NAMED place they want ('Bali', 'Dubai'), exactly as said. Not with region."},
    "region": {"type": "string", "maxLength": 60,
               "description": "an OPEN question's area in their words: 'Asia', 'South America', 'anywhere'. Not with destination. Omit if none."},
    "when": {"type": "string", "maxLength": 40, "description": "their words for when: a month ('December', 'March 2027'), 'now', 'next week'"},
    "goal": {"enum": GOALS, "description": "from their words: cheapest · biggest_discount · best_value ('best combination' = best_value)"},
    "budget": {"type": "object", "properties": {"amount_minor": {"type": "integer", "minimum": 0},
                                                 "currency": {"type": "string", "pattern": "^[A-Z]{3}$"}},
               "required": ["amount_minor", "currency"], "description": "only a budget they said, in minor units (€3,000 → 300000, EUR)"},
}
assert set(_PROPS) == set(_IN) - {"end_user"}, "plan_trip's fields must be exactly trips.best's (the contract changed: follow it)"


async def _asked_already(account: str, field: str) -> bool:
    """The ONE pending record (s2_memory): her LAST turn asked for this field (step_pending wrote it from plan_trip's ask)."""
    from agapi import s2_memory as MEM
    try:
        m = await MEM._load(account) or {}
    except Exception as e:
        log.info("[trip_planner] the record didn't answer: %s", type(e).__name__)
        return False
    p = m.get("pending") or {}
    return p.get("kind") == "question" and p.get("for") == f"{TOOL}:{field}"


def request_of(eu: str, a: dict) -> Dict[str, Any]:
    """The op's input: the end user + exactly the fields the person gave (nothing defaulted, nothing derived)."""
    body = {"end_user": eu, **{k: a[k] for k in _PROPS if a.get(k) not in (None, "", {})}}
    if body.get("destination"):   # a named place is the question; an area beside it is not sent (never both — the contract)
        body.pop("region", None)
    return body


def _key(body: dict) -> str:
    """The act's Idempotency-Key: the same request on the same day is the same act at AgAPI (a retry never plans twice)."""
    import sasha_clock as _CLOCK
    return "trips_" + hashlib.sha256((json.dumps(body, sort_keys=True) + _CLOCK.real_today().isoformat()).encode()).hexdigest()[:24]


async def _send(account: str, body: dict) -> Dict[str, Any]:
    from agapi import agapi_route as AR, venue_submit as VS
    url, key = await AR.client_for(VS.FAMILY, account)   # the same AgAPI the person's end user is registered on
    if not key:
        return {"ok": False, "error": {"code": "not_configured", "message": "the trip planner isn't switched on here"}}
    with AR.act_key(_key(body)):
        return await AR.post(url, key, OP.TRIPS_BEST, body, TIMEOUT_S)


async def _answer(account: str, act_id: str, end_user: str) -> Dict[str, Any]:
    """trips.answer: a READ of the act's answer (no Idempotency-Key — the contract's own rules build the request)."""
    from agapi import agapi_route as AR, venue_submit as VS
    url, key = await AR.client_for(VS.FAMILY, account)
    if not key:
        return {"ok": False, "error": {"code": "not_configured", "message": "the trip planner isn't switched on here", "retryable": True}}
    return await AR.post(url, key, OP.TRIPS_ANSWER, {"act_id": act_id, "end_user": end_user}, TIMEOUT_S)


def _money(p: dict) -> str:
    from booking_signer.flight_manage import money
    return money(p["amount_minor"] / 100, p["currency"])


def _day(iso: str) -> str:
    from datetime import date
    d = date.fromisoformat(str(iso)[:10])
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


def _measured(iso: str) -> str:
    return "measured " + _day(iso)


def read_back(r: dict) -> str:
    """AgAPI's `resolved`, said back: what it understood, every default said (never Sasha's own guess)."""
    party = r.get("party") or {}
    who = f"{party['adults']} adults" if isinstance(party.get("adults"), int) else "the measured party"
    if r.get("destination"):
        where, dest = f"to {r['destination']}", ""
    else:
        where = "anywhere" if str(r.get("region") or "anywhere").lower() == "anywhere" else f"in {r.get('region')}"
        n = r.get("candidates")
        dest = f" ({n} place{'s' if n != 1 else ''} to check)" if isinstance(n, int) and n > 0 else ""   # T-5 · none: said not at all
    budget = f", within {_money(r['budget'])}" if r.get("budget") else ""
    return (f"From {r['origin']}, {where}{dest}: {_day(r['check_in'])} to {_day(r['check_out'])}, {r['nights']} nights, {who}, "
            f"{GOAL_WORDS.get(r.get('goal'), r.get('goal'))}{budget}.")


def _part(kind: str, p: dict) -> str:
    if p.get("state") == "not_measured_yet":
        return f"{kind}: not measured yet"
    if p.get("state") == "not_checked_yet":
        return f"{kind}: not checked at these dates yet"
    if p.get("state") == "could_not_check":
        return f"{kind}: couldn't be checked" + (f" ({p['why']})" if p.get("why") else "")
    if kind == "Hotel":
        what = p.get("hotel_name") or "the hotel"
        return (f"Hotel: {what}, {_money(p)} for the stay ({REFUNDABLE.get(p.get('refundable'), 'cancellation terms not read')}), "
                f"{_measured(p['measured_at'])}")
    route = f"{p['origin_iata']}–{p['dest_iata']}" if p.get("origin_iata") and p.get("dest_iata") else "the flight"
    cabin = f" {p['cabin']}" if p.get("cabin") else ""
    return (f"Flight: {route}{cabin}, {_money(p)} for the party, {_measured(p['measured_at'])}"
            + ("" if p.get("bookable") else " — shown, not bookable yet"))


def itinerary_lines(its: List[dict]) -> List[str]:
    """AgAPI's itineraries, in AgAPI's order: each price its own field with its measured_at; the total only AgAPI's (Q114)."""
    out = []
    for n, i in enumerate(its, 1):
        total = i.get("total")
        out.append(f"{n}. {i['name']} — " + "; ".join([_part("Hotel", i["hotel"]), _part("Flight", i["flight"])])
                   + (f". Together {_money(total)}, {total['label']}." if total else "."))
    return out


async def plan_trip(ctx, a: dict) -> dict:
    from agapi import venue_submit as VS
    missing = [f for f in REQUIRED if a.get(f) in (None, "")]
    if missing:
        f = missing[0]
        if await _asked_already(ctx.account, f):   # Q112 · asked once: never a second question, never a guess
            return {"status": "not_planned", "missing": f,
                    "say": f"I can't plan it without {FIELD_WORDS[f]}, and I won't guess it. Tell me whenever you're ready."}
        return {"status": "ask", "missing": f, "ask": ASK[f], "say": ASK[f]}
    eu = await VS.end_user(ctx.account)
    if not eu:
        return {"status": "not_sent", "say": NOT_SENT["no_end_user"]}
    env = await _send(ctx.account, request_of(eu, a))
    if not env.get("ok"):
        r = KC.refusal(env)
        if r.get("code") == ERR.UNKNOWN_OPERATION:
            from agapi import s2_home as _HOME   # the ONE "not yet" writer (s2_not_yet), as note_not_yet uses — so "noted" is true
            await _HOME.note(ctx.account, "trip planner: " + "; ".join(f"{k} {a[k]}" for k in _PROPS if a.get(k) not in (None, "")))
            return {"status": "not_built", "noted": True, "say": NOT_BUILT}
        if r.get("rule") in CALL_REFUSALS:   # AgAPI's typed refusals at the call, said as given (their step is in their words)
            return {"status": "refused", "rule": r["rule"], "say": r["message"],
                    **({"measured_regions": r["details"]["measured_regions"]} if r["details"].get("measured_regions") is not None else {})}
        return {"status": "not_sent", "code": r.get("code"), "say": NOT_SENT["unreachable"]}
    res = env.get("result") or {}
    if res.get("status") == "refused":
        return await _refused(ctx.account, res)
    out = {"status": res["status"], "act_id": res["act_id"], "resolved": res["resolved"], "read_back": read_back(res["resolved"]),
           "say": answer_words(res)}
    if res.get("itineraries"):
        out["itineraries"] = itinerary_lines(res["itineraries"])
    if res["status"] in STILL_READING:   # T-5 · written down BEFORE she says it's being checked; the answer comes on their door
        await wait_for(ctx.account, res["act_id"], eu)
    return out


async def _refused(account: str, res: dict) -> dict:
    """TAAP didn't resolve their words: ask again for THAT one thing, once (in the turn, or when the answer arrives later)."""
    rule, said = (res.get("refusal") or {}).get("rule"), (res.get("refusal") or {}).get("said") or ""
    f = NOT_FOUND.get(rule)
    if not f:
        return {"status": "not_sent", "say": str(res.get("say") or NOT_SENT["not_taken"])}
    if await _asked_already(account, rule):
        return {"status": "not_planned", "missing": rule, "rule": rule,
                "say": f"I couldn't find “{said}” either, and I won't guess it. Tell me another way whenever you're ready."}
    return {"status": "ask", "missing": rule, "rule": rule, "ask": AGAIN[f].format(said=said), "say": AGAIN[f].format(said=said)}


def answer_words(res: dict) -> str:
    """THE words of an answer, in the turn or delivered later: AgAPI's resolved said back, AgAPI's own say, then each itinerary."""
    words = [read_back(res["resolved"]), str(res.get("say") or "").strip()]
    if res.get("itineraries"):   # fewer than three is fewer, never padded (T-4)
        words += itinerary_lines(res["itineraries"])
    return " ".join(w for w in words if w).strip()


# ── T-5 · the answer, delivered when AgAPI has it ──────────────────────────────────────────────────────────────────────────────
STILL_READING = ("checking", "nothing_read_yet")
WAITING = "trip_answers"        # the account's memory kind: {act_id: {"end_user", "at"}} — survives a deploy (restore())
ANSWER_EVERY_S = 60.0           # how often trips.answer is read while any request waits (never said to the person as a time)
LOST = "I couldn't get the trip planner's answer, so nothing was planned. Ask me again whenever you like."
_WAITING: Dict[str, Dict[str, dict]] = {}
_task: Optional[Any] = None


async def _keep(account: str) -> None:
    from agapi import s2_memory as M
    await M.put_kind(account, WAITING, _WAITING.get(account) or None)


async def wait_for(account: str, act_id: str, end_user: str) -> None:
    from sasha_clock import real_now
    from datetime import timezone
    w = _WAITING.setdefault(account, {})
    if act_id not in w:   # the same request again replays the same act: one wait
        w[act_id] = {"end_user": end_user, "at": real_now(timezone.utc).isoformat()}
        await _keep(account)
    start()


async def check_once(account: str, act_id: str) -> str:
    """One read of one waiting answer → "waiting" | "told". A retryable failure waits for the next read; any other ends the wait, said."""
    w = (_WAITING.get(account) or {}).get(act_id)
    if not w:
        return "told"
    env = await _answer(account, act_id, w["end_user"])
    if not env.get("ok"):
        if (env.get("error") or {}).get("retryable"):
            return "waiting"
        log.warning("[trip_planner] trips.answer refused %s: %s", act_id, KC.refusal(env).get("code"))
        text, calls = LOST, []
    else:
        res = env.get("result") or {}
        if res.get("status") in STILL_READING:
            return "waiting"
        if res.get("status") == "refused":
            out = await _refused(account, res)
            text, calls = out["say"], [{"tool": TOOL, "ok": True, "status": out["status"], "missing": out.get("missing")}]
        else:
            text, calls = answer_words(res), []
    from booking_signer import channel as CH
    await CH.tell(account, text, news_key=f"trip_answer:{act_id}", owed=f"trip_answer:{act_id}")   # P288 · the answer it promised
    if calls:   # a question asked by the delivered answer is what their next reply answers (the one pending record)
        from agapi import s2_memory as M
        await M.note_pending(account, calls, text)
    (_WAITING.get(account) or {}).pop(act_id, None)
    await _keep(account)
    if not _WAITING.get(account):
        _WAITING.pop(account, None)
    return "told"


async def _sweep_once() -> None:
    for account in list(_WAITING):
        for act_id in list(_WAITING.get(account) or {}):
            try:
                await check_once(account, act_id)
            except Exception as e:
                log.warning("[trip_planner] answer not read: %s", type(e).__name__)
        if not _WAITING.get(account):
            _WAITING.pop(account, None)


async def _forever() -> None:
    import asyncio
    while _WAITING:
        await asyncio.sleep(ANSWER_EVERY_S)
        await _sweep_once()


def start() -> None:
    import asyncio
    global _task
    if _task is None or _task.done():
        try:
            _task = asyncio.get_running_loop().create_task(_forever())
        except RuntimeError:
            _task = None


async def restore() -> int:
    """At start-up: every account's waiting answers back into the sweep (as s2_outcomes.restore). → how many accounts."""
    from agapi import s2_memory as M
    n = 0
    for account, waiting in await M.accounts_with(WAITING):
        if waiting and account not in _WAITING:
            _WAITING[account] = dict(waiting)
            n += 1
    if _WAITING:
        start()
    return n


def tools() -> List[dict]:
    from agapi.v0 import _t
    return [_t(TOOL, "Magellan", plan_trip, _DESCRIPTION, _PROPS, [],
               {"type": "object", "properties": {"status": {"type": "string"}, "say": {"type": "string"}, "ask": {"type": "string"},
                                                 "itineraries": {"type": "array", "items": {"type": "string"}}}},
               ["not_built", "refused"])]
