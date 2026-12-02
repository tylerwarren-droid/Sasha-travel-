"""W-5 · THE WHATSAPP DOOR BOOKS A STAY — the brain's booking tools call AgAPI's booking ops through the one contract call
(PHASE3-WHATSAPP-BUILD-PLAN W-5; EU docs/W6-PROOF-SCRIPT.md steps 1–4 and 9; Tyler's go, P176). Sasha is A DOOR here: she sends the
person's words and says the engine's answers. No booking rule, price, term, deadline or Stripe key lives here (K27's ratchet,
tests/test_w5_stay_door.py): every rate, total, read-back and refusal is AgAPI's own field, formatted only.

The flow, in the contract's own order (stays.check MINTS the item_ref, so the trip is opened after the pick, not before):
  1 · check_stay   their hotel (the site's hotel link, or its id) + dates + party → stays.check (profile luxuryoffseason, Q96) → the live
                   rates, each as AgAPI read it. Kept: the item_ref and the rates' observation ids, for the pick.
  2 · hold_stay    the picked rate → trips.open_guest, DOOR form {door: {person_ref, wa_id}, item_ref} (AgAPI checks the number is a
                   verified link on that person, Q79; Sasha's /trips/open-guest writes their four details onto T once, P164) →
                   trip.hold {end_user, items: [{kind stay, ref item_ref, nights, observation_id}]} → AgAPI's read-back said, and their
                   yes asked for.
  3 · stay_pay_link  their explicit yes, in a LATER turn → trips.payment_page {hold_id} → the link, never a price (Q93: the yes that
                   approves money is given on that page).
  · stay_status    acts.status for the hold's intent → §4's outcome sentence. R-P1: TAAP's reference is never said.
  9 · cancel_stay  trip.cancel {act_id} with no approval → AgAPI's read-back (whether it is free is AgAPI's answer, never a date compared
                   here) → their yes in a later turn → approvals.in_app_tap, session kind "whatsapp" (venue_submit.whatsapp_tap, the one
                   WhatsApp yes) → trip.cancel with that approval.

Every act's Idempotency-Key is made ONCE (agapi_route.act_key) and kept with the step, so a retry — a timeout, AgAPI's
idempotency_in_flight while the seat reads — is the same act at AgAPI, never a second one. A NEW ask is a new key.
What isn't switched on at AgAPI (an op the contract marks not built answers unknown_operation and is never sent) is said plainly and
noted for the team: nothing is held, charged or booked.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import typing
from typing import Any, Dict, List, Optional
from urllib.parse import unquote, urlparse

import kanoe_contract as KC
from kanoe_contract import ERR, OP

log = logging.getLogger("agapi.stay_door")

KIND = "stay_door"   # s2_memory's record of this door's open steps (the check, the hold, a cancel read-back) — one per account
PROFILE = "luxuryoffseason"   # Q96 (Tyler, 2 Dec 2026): a WhatsApp booking names luxuryoffseason; the contract's own value
assert PROFILE in typing.get_args(typing.get_type_hints(KC.StaysCheckIn)["profile"]), "Q96's profile is not the contract's"
CHECK_FIELDS = [f for f in KC.REQUIRED["StaysCheckIn"] if f != "hotel_id"]   # what the person must have said, from the contract

ASK = {"check_in": "Which night would you arrive?", "nights": "How many nights?", "adults": "How many adults?",
       "children": "Any children coming?", "rooms": "How many rooms?", "hotel_id": "Which hotel? Send me its page from the site."}
REFUNDABLE = {"yes": "free cancellation", "no": "non-refundable", "unknown": "cancellation terms not read"}
NOT_ON = ("That part of booking isn't switched on yet, so nothing was held, charged or booked. I've noted it for the team.")
NOT_SENT = ("I couldn't reach the booking service just now, so nothing was held, charged or booked. Ask me again in a minute.")
NOT_WHATSAPP = ("I can book a stay from your WhatsApp with me, where I know it's you. Nothing was held.")
# §4 (EU 319) · the outcome sentences, reused — chosen by outcome.kind, then why
OUTCOME = {
    "booked": "You're booked. Your reservation number and the link to manage it are in the email we've sent you.",
    "unknown": "We're confirming your booking with the hotel. Your payment is held, not taken, until it's settled, and we'll email you "
               "within 3 days.",
    "price_changed": "The price changed while we were booking, so nothing was booked and your card was not charged.",
    "gone": "The room went while we were booking. Nothing was booked and your card was not charged.",
    "payment_declined": "Your payment didn't go through, so nothing was booked.",
    "refused": "The booking wasn't accepted. Nothing was booked and your card was not charged.",
    "seat_unavailable": "We can't book right now. Nothing was booked; please try again shortly.",
    "waiting": "Nothing is booked yet: the booking goes ahead once you've paid on the page I sent.",
}
CANCEL_UNKNOWN = "We're confirming the cancellation with the hotel and will email you when it's done."


# ── the transport: the venues family's AgAPI and its own key, as every Sasha booking call (venue_submit._call) ───────────────────

async def _send(account: str, op: str, body: dict, key: Optional[str] = None, approval: Optional[str] = None) -> Dict[str, Any]:
    from agapi import agapi_route as AR, venue_submit as VS
    if key is None:
        return await VS._call(account, op, body, approval=approval)
    with AR.act_key(key):   # the key made ONCE for this step: a retry is the same act
        return await VS._call(account, op, body, approval=approval)


def _new_key(prefix: str, *parts: Any) -> str:
    """A NEW key for a new ask (their words this turn): AgAPI's key format, [A-Za-z0-9_-]{16,128}."""
    import secrets
    return prefix + "_" + hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode() + secrets.token_bytes(8)).hexdigest()[:32]


async def _kept(account: str) -> Dict[str, Any]:
    from agapi import s2_memory as M
    try:
        return dict(await M.kind(account, KIND) or {})
    except Exception as e:
        log.info("[stay_door] not read: %s", type(e).__name__)
        return {}


async def _keep(account: str, **steps: Any) -> None:
    from agapi import s2_memory as M
    kept = await _kept(account)
    kept.update({k: v for k, v in steps.items()})
    if not await M.put_kind(account, KIND, {k: v for k, v in kept.items() if v is not None}):
        raise RuntimeError("the booking step wasn't kept")   # never act on a step we couldn't keep


async def _not_on(account: str, what: str) -> dict:
    from agapi import s2_home as HOME   # the ONE "not yet" writer, so "noted" is true
    await HOME.note(account, f"booking a stay on WhatsApp: {what}")
    return {"status": "not_built", "noted": True, "say": NOT_ON}


def _failed(account: str, r: dict) -> Optional[dict]:
    e = KC.refusal(r)
    if e.get("code") == ERR.UNKNOWN_OPERATION:
        return None   # the caller notes it (not built)
    return {"status": "refused" if e.get("message") and e.get("code") not in ("timeout", "unreachable", "not_configured") else "not_sent",
            "code": e.get("code"), "say": e["message"] if e.get("code") not in ("timeout", "unreachable", "not_configured") and e.get("message")
            else NOT_SENT}


def _money(m: Optional[dict]) -> str:
    from agapi.trip_planner import _money as fmt   # the one money formatter of AgAPI's fields: formatted, never computed
    return fmt(m) if m and m.get("amount_minor") is not None and m.get("currency") else ""


def hotel_of(said: str) -> Optional[str]:
    """The hotel's id as the SITE's page carries it (its /h/<id> segment: the id stays.check takes, opaque, §3.1), or the id itself."""
    s = str(said or "").strip()
    if "/" in s:
        parts = [unquote(p) for p in urlparse(s if "://" in s else "https://" + s).path.split("/") if p]
        return next((parts[i + 1] for i, p in enumerate(parts[:-1]) if p == "h"), None)
    return s or None


def rate_line(i: int, r: dict) -> str:
    room = f"“{r['room_name']}”" if r.get("room_name") else "A room"
    board = "" if r.get("board") in (None, "unknown") else f", {str(r['board']).replace('_', ' ')}"
    terms = REFUNDABLE.get(str(r.get("refundable")), REFUNDABLE["unknown"])
    if r.get("refundable") == "yes" and r.get("free_until_date"):
        terms += f" until {r['free_until_date']}"
    total = _money(r.get("total"))
    return f"{i}. {room}{board}, {terms}" + (f", {total} in total" if total else "") + "."


# ── 1 · the live rates ───────────────────────────────────────────────────────────────────────────────────────────────────────────

async def check_stay(ctx, a: dict) -> dict:
    hotel = hotel_of(a.get("hotel") or "")
    if not hotel:
        return {"status": "ask", "missing": "hotel_id", "say": ASK["hotel_id"]}
    missing = [f for f in CHECK_FIELDS if a.get(f) in (None, "")]
    if missing:
        return {"status": "ask", "missing": missing[0], "say": ASK.get(missing[0], f"I need {missing[0]}.")}
    body = {"hotel_id": hotel, **{f: a[f] for f in CHECK_FIELDS}, "profile": PROFILE}
    kept = (await _kept(ctx.account)).get("check") or {}
    key = kept["key"] if kept.get("body") == body and kept.get("pending") else _new_key("stays", ctx.account, body)
    await _keep(ctx.account, check={"key": key, "body": body, "pending": True}, hold=None, cancel=None)
    r = await _send(ctx.account, OP.STAYS_CHECK, body, key)
    if not r.get("ok"):
        e = KC.refusal(r)
        if e.get("code") == ERR.IDEMPOTENCY_IN_FLIGHT:   # the seat is still reading: the SAME key next time (I12 → I9)
            return {"status": "checking", "say": "I'm still checking the hotel's live rates. Ask me again in a minute."}
        return _failed(ctx.account, r) or await _not_on(ctx.account, "live rates")
    res = r.get("result") or {}
    rates = list(res.get("rates") or [])
    await _keep(ctx.account, check={"key": key, "body": body, "item_ref": res.get("item_ref"),
                                    "rates": [{"observation_id": x.get("observation_id"), "line": rate_line(i + 1, x)} for i, x in enumerate(rates)]})
    if res.get("recheck") == "min_stay" and res.get("min_stay_nights_read"):
        return {"status": "min_stay", "say": f"The hotel only takes stays of {res['min_stay_nights_read']} nights or more for those dates."}
    if res.get("availability") != "available" or not rates:
        return {"status": "no_rates", "say": "The hotel has nothing to book for those dates."}
    lines = [rate_line(i + 1, x) for i, x in enumerate(rates)]
    return {"status": "rates", "rates": lines, "say": "Here's what the hotel has right now: " + " ".join(lines) + " Which would you like?"}


# ── 2 · the pick → the trip (door form) → the hold's read-back ───────────────────────────────────────────────────────────────────

async def hold_stay(ctx, a: dict) -> dict:
    from agapi import venue_submit as VS
    check = (await _kept(ctx.account)).get("check") or {}
    rates, item = check.get("rates") or [], check.get("item_ref")
    try:
        pick = rates[int(a.get("rate")) - 1]
    except (TypeError, ValueError, IndexError):
        return {"status": "ask", "missing": "rate", "say": "Which of the rates would you like? Check the hotel again first if I haven't."}
    d = VS.door()
    if not d or d.get("kind") != "whatsapp":
        return {"status": "not_sent", "say": NOT_WHATSAPP}
    eu = await VS.end_user(ctx.account)
    if not eu:
        return {"status": "not_sent", "say": NOT_SENT}
    o = await _send(ctx.account, OP.TRIPS_OPEN_GUEST, {"door": {"person_ref": eu, "wa_id": d["wa_id"]}, "item_ref": item},
                    "opengst_" + item)   # one T per item at AgAPI and at Sasha: the item_ref IS the key
    if not o.get("ok"):
        return _failed(ctx.account, o) or await _not_on(ctx.account, "opening the trip")
    eu = (o.get("result") or {}).get("end_user") or eu
    item_in = {"kind": "stay", "ref": item, "nights": int(check["body"]["nights"]), "observation_id": pick["observation_id"]}
    key = "hold_" + hashlib.sha256(f"{item}|{pick['observation_id']}".encode()).hexdigest()[:32]   # this pick, once
    h = await _send(ctx.account, OP.TRIP_HOLD, {"end_user": eu, "items": [item_in]}, key)
    if not h.get("ok"):
        return _failed(ctx.account, h) or await _not_on(ctx.account, "holding the room")
    res = h.get("result") or {}
    lines = [str(x) for x in ((res.get("read_back") or {}).get("lines") or [])]
    await _keep(ctx.account, hold={"hold_id": res["hold_id"], "intent_id": res["intent_id"], "item_ref": item, "trip_ref":
                                   (o.get("result") or {}).get("trip_ref"), "lines": lines, "at": ctx.started.isoformat()}, cancel=None)
    return {"status": "read_back", "read_back": lines, "say": " ".join(lines) + " Shall I send you the page to pay and book it?"}


# ── 3 · their yes → the one payment page's link ──────────────────────────────────────────────────────────────────────────────────

async def stay_pay_link(ctx, a: dict) -> dict:
    from agapi.v0 import explicit_yes
    hold = (await _kept(ctx.account)).get("hold") or {}
    if not hold.get("hold_id"):
        return {"status": "nothing_held", "say": "There's nothing held to pay for yet. Pick a rate first."}
    if hold.get("at", "") >= ctx.started.isoformat() or not explicit_yes(getattr(ctx, "user_said", "") or ""):
        return {"status": "ask", "say": "Shall I send you the page to pay and book it? Say yes when you're ready."}
    r = await _send(ctx.account, OP.TRIPS_PAYMENT_PAGE, {"hold_id": hold["hold_id"]})
    if not r.get("ok"):
        return _failed(ctx.account, r) or await _not_on(ctx.account, "the payment page")
    url = (r.get("result") or {}).get("payment_url")
    return {"status": "link", "open": url, "button": {"label": "Pay and book", "link": url},
            "say": f"Here's the page to pay and book it: {url} Nothing is booked until you've paid there."}


# ── · the outcome, asked ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def outcome_say(o: dict) -> str:
    k = str(o.get("kind") or "")
    if k == "CONFIRMED":
        return OUTCOME["booked"]   # R-P1: outcome.reference (TAAP's) is never said
    if k == "UNKNOWN":
        return OUTCOME["unknown"]
    if k in ("FAILED", "REFUSED"):
        return OUTCOME[o.get("why") or "seat_unavailable"]
    return OUTCOME["waiting"]


async def stay_status(ctx, a: dict) -> dict:
    hold = (await _kept(ctx.account)).get("hold") or {}
    if not hold.get("intent_id"):
        return {"status": "nothing_held", "say": "I don't have a stay booking in progress for you."}
    r = await _send(ctx.account, OP.ACTS_STATUS, {"intent_id": hold["intent_id"]})
    if not r.get("ok"):
        return _failed(ctx.account, r) or await _not_on(ctx.account, "the booking's status")
    acts = list((r.get("result") or {}).get("acts") or [])
    last = acts[-1] if acts else {}
    if last.get("act_id"):
        await _keep(ctx.account, hold={**hold, "act_id": last["act_id"]})
    return {"status": str((last.get("outcome") or {}).get("kind") or "waiting").lower(), "say": outcome_say(last.get("outcome") or {})}


# ── 9 · cancel: AgAPI's read-back, then their yes on WhatsApp ────────────────────────────────────────────────────────────────────

async def cancel_stay(ctx, a: dict) -> dict:
    from agapi import venue_submit as VS
    from agapi.v0 import explicit_yes
    kept = await _kept(ctx.account)
    hold, held = kept.get("hold") or {}, kept.get("cancel") or {}
    act = hold.get("act_id")
    if not act:
        return {"status": "nothing_booked", "say": "I don't have a booked stay of yours to cancel. Ask me how your booking is first."}
    if held.get("read_back_id") and held.get("at", "") < ctx.started.isoformat():   # a read-back already said: this turn is the answer
        said = getattr(ctx, "user_said", "") or ""
        if not explicit_yes(said, act_kind="cancel"):
            return {"status": "ask", "say": "Cancelling needs your yes. Shall I cancel it?"}
        d = VS.door()
        if not d or d.get("kind") != "whatsapp":
            return {"status": "not_sent", "say": NOT_WHATSAPP}
        t = await VS.whatsapp_tap(ctx.account, held["read_back_id"], held.get("read_back_sha256") or "")
        if not t.get("ok"):
            return {"status": "not_sent", "code": t["error"]["code"], "say": t["error"]["message"]}
        r = await _send(ctx.account, OP.TRIP_CANCEL, {"act_id": act}, held["key"], approval=t.get("approval_id"))
        await _keep(ctx.account, cancel=None)
        if not r.get("ok"):
            return _failed(ctx.account, r) or await _not_on(ctx.account, "cancelling")
        o = (r.get("result") or {}).get("outcome") or {}
        if o.get("kind") == "CONFIRMED":
            return {"status": "cancelled", "say": "Cancelled. Your refund is on its way back to your card; banks take 5–7 working days."}
        return {"status": "confirming", "say": CANCEL_UNKNOWN}
    key = _new_key("cancel", ctx.account, act)
    r = await _send(ctx.account, OP.TRIP_CANCEL, {"act_id": act}, key)   # no approval: AgAPI answers with its read-back
    e = KC.refusal(r) if not r.get("ok") else {}
    if r.get("ok") or e.get("code") != ERR.APPROVAL_REQUIRED:
        return (_failed(ctx.account, r) or await _not_on(ctx.account, "cancelling")) if not r.get("ok") else \
            {"status": "not_sent", "say": "The booking service didn't ask for your yes, so I've stopped there."}
    det = e.get("details") or {}
    lines = [str(x) for x in ((det.get("read_back") or {}).get("lines") or det.get("lines") or [])]
    if not det.get("read_back_id") or not lines:
        return {"status": "not_sent", "say": "The booking service gave me nothing to read back to you, so nothing was cancelled."}
    await _keep(ctx.account, cancel={"read_back_id": det["read_back_id"], "read_back_sha256": det.get("read_back_sha256"), "key": key,
                                     "at": ctx.started.isoformat()})
    return {"status": "read_back", "read_back": lines, "say": " ".join(lines) + " Shall I cancel it?"}


# ── the tools ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

_IN = typing.get_type_hints(KC.StaysCheckIn)
_CHECK_PROPS = {"hotel": {"type": "string", "description": "the hotel's page link from the site, exactly as they sent it (or its id)"},
                **{f: {"type": "string" if _IN[f] is str else "integer", "description": f"as they said it ({f})"} for f in CHECK_FIELDS}}
_OUT = {"type": "object", "properties": {"status": {"type": "string"}, "say": {"type": "string"}}}


def tools() -> List[dict]:
    from agapi.v0 import _t
    return [
        _t("check_stay", "Magellan", check_stay, "Live rates for ONE hotel they want to book (its page link from the site), for their dates "
           "and party — read live at the hotel now, never from a cache. Say its `say`. Ask for what's missing; never guess.",
           _CHECK_PROPS, ["hotel"], _OUT, ["not_built", "refused"]),
        _t("hold_stay", "Austen", hold_stay, "They picked one of check_stay's rates (its number): opens their trip and holds it, then "
           "says the booking service's read-back and asks their yes. Say its `say` word for word.",
           {"rate": {"type": "integer", "minimum": 1}}, ["rate"], _OUT, ["not_built", "refused"], austen=True),
        _t("stay_pay_link", "Pacioli", stay_pay_link, "Their yes to the held stay's read-back: sends the one page to pay and book it (a "
           "link, never a price). Say its `say`.", {}, [], _OUT, ["not_built"]),
        _t("stay_status", "Magellan", stay_status, "How their stay booking stands (booked, being confirmed, or not booked). Say its `say`.",
           {}, [], _OUT, ["not_built"]),
        _t("cancel_stay", "Austen", cancel_stay, "Cancel their booked stay: first the booking service's read-back of what cancelling costs, "
           "then, on their yes in a later message, the cancellation. Say its `say` word for word.", {}, [], _OUT, ["not_built"], austen=True),
    ]


__all__ = ["check_stay", "hold_stay", "stay_pay_link", "stay_status", "cancel_stay", "tools", "hotel_of", "outcome_say"]
