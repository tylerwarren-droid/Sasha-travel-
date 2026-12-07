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
  · stay_status    acts.status for the hold's intent → §4.5's outcome words; at CONFIRMED, stays.manage's DOOR form {door, item_ref}
                   (P183, contract 1.145.0) → §4.5 Confirmed with the booking's reservation_number, then its fresh manage_url (P188).
                   R-P1: TAAP's reference is never said.
  9 · cancel_stay  stays.manage's door form → §4.5 by its cancellation (done / unknown) or by cancel_cost.kind (non_refundable, review,
                   past manage_until). The kinds that end "Reply CANCEL" (free, penalty, not_stated) are refused BY NAME (NEEDS below):
                   their yes is attested only by the manage link's token (AP5, stay_booking.proof_of), which no field gives a door, and
                   the refund figure §4.5 names is in no field either.
Every word sent is DESIGN §4.5's (P178), exactly, filled only from the op's answer (W below). A step whose words need a fact AgAPI
doesn't give Sasha yet is refused BY NAME (NEEDS): noted, logged, and §4.5's Unreachable words said — never a sentence around the gap.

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

# ── DESIGN §4.5 (P178, EU, 3 Dec 2026) · THE WHATSAPP BOOKING MESSAGES, exactly — filled only from the op's answer ────────────────
W = {
    "rates_head": "Here's what {hotel} has for {nights} from {from_}, {adults}, checked just now:",
    "rate": "{n}. “{room}” (as listed){board}: {total}, taxes included{local}. {terms}",
    "rates_tail": "Reply with the number of the one you'd like.",
    "local": ", plus {tax} local tax paid at the hotel",
    "free_until": "Free cancellation until {date}.",
    "free_no_date": "Free cancellation; the deadline is confirmed before you pay.",
    "terms_no": "Non-refundable.",
    "terms_unknown": "Cancellation terms not stated.",
    "none_left": "We've just checked: there are no rooms left for these dates.",
    "min_stay": "This hotel requires at least {n} nights for these dates.",
    # P259 · {money} is AgAPI's read-back money line, as given (stay_booking.money_line): what is paid now, at the hotel, and the total
    "read_back": "To confirm: {hotel}, “{room}” (as listed){board}, {nights} from {from_} to {to}, {adults}. {money}. {terms} "
                 "Reply YES to book it.",
    "rb_terms_no": "This rate is non-refundable: once booked, you can't cancel it for a refund.",
    "details": "Before I can book, I need your {fields}.",
    "pay": "Thank you. Pay here to book it: {url}. You'll see the same total on that page, and nothing is booked until you pay. "
           "This link is for you only.",
    "AWAITING_PAYMENT": "Nothing is booked yet: the booking goes ahead once you've paid on the page I sent.",
    "REQUESTED": "Your payment is held, not taken, while we book your room. This usually takes a few minutes; I'll message you here "
                 "as soon as it's done.",
    "UNKNOWN": "We're confirming your booking with the hotel. Your payment is held, not taken, until it's settled, and we'll email you "
               "within 3 days.",
    "gone": "The room went while we were booking. Nothing was booked and your card was not charged.",
    "price_changed": "The price changed while we were booking, so nothing was booked and your card was not charged. Here is today's price.",
    "payment_declined": "Your payment didn't go through, so nothing was booked.",
    "refused": "The booking wasn't accepted. Nothing was booked and your card was not charged.",
    "unreachable": "We can't book right now. Nothing was booked; please try again shortly.",
    "confirmed": "You're booked at {hotel}, {nights} from {from_}. Your reservation number is {number}; we've emailed you a link to "
                 "manage it.",
    "manage_url": "You can also open your booking here: {url}. Please keep this link to yourself.",
    "cancel_non_refundable": "This booking is non-refundable, so it can't be cancelled for a refund.",
    "cancel_review": "This booking can't be cancelled here. Contact us and quote your reservation number.",
    "cancel_closed": "This booking can no longer be changed.",
    "cancelled": "Cancelled. {amount} is on its way back to your card; banks take 5–7 working days.",
    "cancel_unknown": "We're confirming the cancellation with the hotel and will email you when it's done.",
    # §4.5's interim row (P200): it goes when the door can press a cancel — see NEEDS' cancel_proof and cancel_refund
    "cancel_not_yet": "Cancelling from here isn't available yet, so nothing was cancelled and your booking stands.",
}
FIELD_WORDS = {"given_name": "first name", "family_name": "surname", "email": "email address", "phone": "phone number"}
BOARD = {"room_only": "room only", "breakfast": "breakfast", "half_board": "half board", "full_board": "full board",
         "all_inclusive": "all inclusive"}   # §2's list in words; "unknown" omits the board phrase (§3.1)
ORDER = {"yes": 0, "unknown": 1, "no": 2}   # §4.5: refundable first, then unknown, then non-refundable — each group in the order read
#: ⛔ Steps whose words need a fact AgAPI doesn't give Sasha yet — refused BY NAME (nothing composed, the Unreachable words said, logged):
NEEDS = {
    "cancel_proof": "a stay's trip.cancel yes is attested only by session manage_link {manage_token} (AP5, stay_booking.proof_of), and "
                    "stays.manage's door form gives the token only inside manage_url — CR: a field for it (§3.6.1 'the WhatsApp cancel "
                    "carries that same token')",
    "cancel_refund": "§4.5's free / penalty offer names what goes back to the card, and no field carries it (trip.cancel's approval_required "
                     "gives only lines; stays.manage gives paid and cancel_cost) — CR: the read-back's refund {amount_minor, currency}",
}
#: P259 · trip.hold's read_back.lines for a stay are AgAPI's stay_booking.stay_terms, in its order: the hotel, the dates, the guest, THE
#: MONEY (money_line), the cancellation. The contract's lines carry no label ("the exact words, in order"), so this position is AgAPI's
#: fact held here — a DEBT (CR: name the money line, or give trip.hold `amounts`). A read-back of any other shape is not said: the
#: Unreachable words, logged, and nothing is kept for a YES.
STAY_LINES, MONEY_LINE = 5, 3
_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_DAY = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _date(iso: str, weekday: bool = False) -> str:
    """'17 Jan 2027' / 'Sun 17 Jan 2027' — AgAPI's date, written; no arithmetic."""
    from datetime import date
    d = date.fromisoformat(str(iso)[:10])
    return (f"{_DAY[d.weekday()]} " if weekday else "") + f"{d.day} {_MON[d.month - 1]} {d.year}"


def _n(k: int, one: str, many: str) -> str:
    return f"{k} {one if int(k) == 1 else many}"


# ── the transport: the venues family's AgAPI and its own key, as every Sasha booking call (venue_submit._call) ───────────────────

async def _send(account: str, op: str, body: dict, key: Optional[str] = None) -> Dict[str, Any]:
    from agapi import agapi_route as AR, venue_submit as VS
    if key is None:
        return await VS._call(account, op, body)
    with AR.act_key(key):   # the key made ONCE for this step: a retry is the same act
        return await VS._call(account, op, body)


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
    kept.update(steps)
    if not await M.put_kind(account, KIND, {k: v for k, v in kept.items() if v is not None}):
        raise RuntimeError("the booking step wasn't kept")   # never act on a step we couldn't keep


async def _needs(account: str, *facts: str, say: str = W["unreachable"]) -> dict:
    """A step whose §4.5 words need a fact AgAPI doesn't give yet: refused BY NAME, noted, and the Unreachable words said (§4.5: a
    state with no row is sent as those words and logged) — never a sentence composed around the gap."""
    from agapi import s2_home as HOME   # the ONE "not yet" writer, so "noted" is true
    for f in facts:
        log.warning("[stay_door] refused by name: %s", NEEDS[f])
    await HOME.note(account, "booking a stay on WhatsApp needs: " + "; ".join(NEEDS[f] for f in facts))
    return {"status": "not_built", "needs": list(facts), "say": say}


def _refused(r: dict) -> dict:
    """AgAPI refused or didn't answer: §4.5's Unreachable words (a refusal with its own row is handled where it occurs); logged."""
    e = KC.refusal(r)
    log.warning("[stay_door] AgAPI refused %s (%s)", e.get("code"), e.get("rule"))
    return {"status": "refused", "code": e.get("code"), "rule": e.get("rule"), "say": W["unreachable"]}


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


def _board(r: dict) -> str:
    return f", {BOARD[r['board']]}" if r.get("board") in BOARD else ""


def _local(r: dict) -> str:
    return W["local"].format(tax=_money(r["local_tax"])) if _money(r.get("local_tax")) else ""


def _terms(r: dict) -> str:
    if r.get("refundable") == "yes":
        return W["free_until"].format(date=_date(r["free_until_date"])) if r.get("free_until_date") else W["free_no_date"]
    return W["terms_no"] if r.get("refundable") == "no" else W["terms_unknown"]


def ordered(rates: List[dict]) -> List[dict]:
    return sorted(rates, key=lambda r: ORDER.get(str(r.get("refundable")), 1))   # stable: each group in the order read


def rate_line(i: int, r: dict) -> str:
    return W["rate"].format(n=i, room=r.get("room_name") or "", board=_board(r), total=_money(r.get("total")), local=_local(r),
                            terms=_terms(r))


def offer(res: dict, body: dict) -> str:
    rates = ordered(list(res.get("rates") or []))
    head = W["rates_head"].format(hotel=res["hotel_name"], nights=_n(body["nights"], "night", "nights"),
                                  from_=_date(body["check_in"], weekday=True), adults=_n(body["adults"], "adult", "adults"))
    return " ".join([head] + [rate_line(i + 1, r) for i, r in enumerate(rates)] + [W["rates_tail"]])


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
    await _keep(ctx.account, check={"key": key, "body": body, "pending": True}, hold=None)
    r = await _send(ctx.account, OP.STAYS_CHECK, body, key)
    if not r.get("ok"):
        if KC.refusal(r).get("code") == ERR.IDEMPOTENCY_IN_FLIGHT:   # the seat is still reading: the SAME key next time (I12 → I9)
            return {"status": "checking", "say": "I'm still checking the hotel's live rates. Ask me again in a minute."}
        return _refused(r)
    res = r.get("result") or {}
    rates = ordered(list(res.get("rates") or []))
    await _keep(ctx.account, check={"key": key, "body": body, "item_ref": res.get("item_ref"), "hotel_name": res.get("hotel_name"),
                                    "check_out": res.get("check_out"), "rates": rates})   # stays_check_out's own (contract 1.145.0)
    if res.get("recheck") == "min_stay" and res.get("min_stay_nights_read"):
        return {"status": "min_stay", "say": W["min_stay"].format(n=res["min_stay_nights_read"])}
    if res.get("availability") == "sold_out" or res.get("recheck") == "gone" or (res.get("availability") == "available" and not rates):
        return {"status": "none_left", "say": W["none_left"]}
    if res.get("availability") != "available":
        log.warning("[stay_door] stays.check availability %s: no §4.5 row", res.get("availability"))
        return {"status": "refused", "say": W["unreachable"]}
    if not res.get("hotel_name"):   # nullable in stays_check_out: a state with no §4.5 row → the Unreachable words, logged
        log.warning("[stay_door] stays.check gave no hotel_name: no §4.5 row, Unreachable words")
        return {"status": "refused", "say": W["unreachable"]}
    return {"status": "rates", "say": offer(res, body)}


# ── 2 · the pick → the trip (door form) → the hold → §4.5's read-back ────────────────────────────────────────────────────────────

async def hold_stay(ctx, a: dict) -> dict:
    from agapi import venue_submit as VS
    check = (await _kept(ctx.account)).get("check") or {}
    rates, item = check.get("rates") or [], check.get("item_ref")
    try:
        pick = rates[int(a.get("rate")) - 1]
    except (TypeError, ValueError, IndexError):
        return {"status": "ask", "missing": "rate", "say": W["rates_tail"]}
    d = VS.door()
    if not d or d.get("kind") != "whatsapp":
        log.warning("[stay_door] a stay is booked only from WhatsApp, where the number proves who: no §4.5 row, Unreachable words")
        return {"status": "not_sent", "say": W["unreachable"]}   # P186 #12: a state with no §4.5 row is the Unreachable words, logged
    eu = await VS.end_user(ctx.account)
    if not eu:
        return {"status": "not_sent", "say": W["unreachable"]}
    o = await _send(ctx.account, OP.TRIPS_OPEN_GUEST, {"door": {"person_ref": eu, "wa_id": d["wa_id"]}, "item_ref": item},
                    "opengst_" + item)   # one T per item at AgAPI and at Sasha: the item_ref IS the key
    if not o.get("ok"):
        e = KC.refusal(o)
        if e.get("rule") == "details_not_given" and (e.get("details") or {}).get("missing"):   # P164: their account lacks a detail
            fields = [FIELD_WORDS[f] for f in e["details"]["missing"] if f in FIELD_WORDS]
            return {"status": "details_not_given", "say": W["details"].format(fields=" and ".join(fields))}
        return _refused(o)
    eu = (o.get("result") or {}).get("end_user") or eu
    item_in = {"kind": "stay", "ref": item, "nights": int(check["body"]["nights"]), "observation_id": pick["observation_id"]}
    key = "hold_" + hashlib.sha256(f"{item}|{pick['observation_id']}".encode()).hexdigest()[:32]   # this pick, once
    h = await _send(ctx.account, OP.TRIP_HOLD, {"end_user": eu, "items": [item_in]}, key)
    if not h.get("ok"):
        if KC.refusal(h).get("code") == ERR.IDEMPOTENCY_IN_FLIGHT:   # P246 · the seat is still reading the checkout: the SAME key next
            # time (it is this pick's, above), as check_stay does — never the Unreachable words for a hold still under way
            return {"status": "checking", "say": "I'm still checking the room at the hotel's checkout. Ask me again in a minute."}
        return _refused(h)
    res = h.get("result") or {}
    if not check.get("hotel_name") or not check.get("check_out"):   # stays.check's own fields; absent → no §4.5 row, logged
        log.warning("[stay_door] the kept check has no hotel_name / check_out: no §4.5 row, Unreachable words")
        return {"status": "refused", "say": W["unreachable"]}
    lines = list(((res.get("read_back") or {}).get("lines")) or [])
    if len(lines) != STAY_LINES or not str(lines[MONEY_LINE]).strip():   # P259 · the money is AgAPI's words or nothing is said
        log.warning("[stay_door] trip.hold's read-back has %d lines, not a stay's %d: no money line, Unreachable words", len(lines), STAY_LINES)
        return {"status": "refused", "say": W["unreachable"]}
    await _keep(ctx.account, hold={"hold_id": res["hold_id"], "intent_id": res["intent_id"], "item_ref": item,
                                   "at": ctx.started.isoformat()})   # kept only for a read-back that is said: a YES pays for these words
    b = check["body"]
    terms = W["rb_terms_no"] if pick.get("refundable") == "no" else _terms(pick)
    return {"status": "read_back", "say": W["read_back"].format(
        hotel=check["hotel_name"], room=pick.get("room_name") or "", board=_board(pick), nights=_n(b["nights"], "night", "nights"),
        from_=_date(b["check_in"], weekday=True), to=_date(check["check_out"], weekday=True), adults=_n(b["adults"], "adult", "adults"),
        money=lines[MONEY_LINE], terms=terms)}


# ── 3 · their yes → the one payment page's link ──────────────────────────────────────────────────────────────────────────────────

async def stay_pay_link(ctx, a: dict) -> dict:
    from agapi.v0 import explicit_yes
    hold = (await _kept(ctx.account)).get("hold") or {}
    if not hold.get("hold_id"):
        return {"status": "nothing_held", "say": W["rates_tail"]}
    if hold.get("at", "") >= ctx.started.isoformat() or not explicit_yes(getattr(ctx, "user_said", "") or ""):
        return {"status": "ask", "say": "Reply YES to book it."}
    r = await _send(ctx.account, OP.TRIPS_PAYMENT_PAGE, {"hold_id": hold["hold_id"]})
    if not r.get("ok"):
        return _refused(r)
    url = (r.get("result") or {}).get("payment_url")
    return {"status": "link", "open": url, "say": W["pay"].format(url=url)}


# ── · the outcome ────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def outcome_say(o: dict) -> Optional[str]:
    """§4.5 by outcome.kind, then why. CONFIRMED → None: its words are the booking's (stays.manage's door form, `confirmed`). R-P1:
    TAAP's reference is never said."""
    k = str(o.get("kind") or "")
    if k in ("AWAITING_PAYMENT", "REQUESTED", "UNKNOWN"):
        return W[k]
    if k in ("FAILED", "REFUSED") and o.get("why") in ("gone", "price_changed", "payment_declined", "refused"):
        return W[o["why"]]
    if k != "CONFIRMED":
        if k not in ("FAILED", "REFUSED", "UNREACHABLE"):
            log.warning("[stay_door] outcome %s has no §4.5 row", k)
        return W["unreachable"]
    return None


async def stay_status(ctx, a: dict) -> dict:
    hold = (await _kept(ctx.account)).get("hold") or {}
    if not hold.get("intent_id"):
        return {"status": "nothing_held", "say": W["rates_tail"]}
    r = await _send(ctx.account, OP.ACTS_STATUS, {"intent_id": hold["intent_id"]})
    if not r.get("ok"):
        return _refused(r)
    acts = list((r.get("result") or {}).get("acts") or [])
    o = (acts[-1] if acts else {}).get("outcome") or {"kind": "AWAITING_PAYMENT"}
    said = outcome_say(o)
    if said is None:   # CONFIRMED: §4.5 Confirmed, from the booking's own answer (its reservation number exists only from now)
        return await confirmed(ctx, hold)
    if o.get("why") == "price_changed":   # §4.5: "Here is today's price.", followed by a new rates offer — a NEW check (a new ask)
        body = ((await _kept(ctx.account)).get("check") or {}).get("body") or {}
        again = await check_stay(ctx, {"hotel": body.get("hotel_id"), **{f: body.get(f) for f in CHECK_FIELDS}})
        return {"status": "price_changed", "say": said + " " + again["say"] if again.get("status") == "rates" else said,
                "rates": again.get("status")}
    return {"status": str(o.get("kind")).lower(), "say": said}


# ── the booking, through the door: stays.manage's DOOR form (P183) — the reservation number, the manage link, the cancel's state ──

async def _door(ctx) -> Optional[dict]:
    """door_person: the person this door holds and the WhatsApp number this message came FROM (Q79). None off WhatsApp."""
    from agapi import venue_submit as VS
    d = VS.door()
    if not d or d.get("kind") != "whatsapp":
        return None
    eu = await VS.end_user(ctx.account)
    return {"person_ref": eu, "wa_id": d["wa_id"]} if eu else None


async def _booking(ctx, hold: dict) -> Dict[str, Any]:
    """→ {ok, result: stays_manage_out} | {ok: False, …}. Each call mints a fresh manage_url at AgAPI (P134: per send), so it is read only
    where its answer is said."""
    door = await _door(ctx)
    if not door or not hold.get("item_ref"):
        return {"ok": False, "error": {"code": "not_sent", "message": "no verified WhatsApp door or no booked item"}}
    return await _send(ctx.account, OP.STAYS_MANAGE, {"door": door, "item_ref": hold["item_ref"]})


async def confirmed(ctx, hold: dict) -> dict:
    r = await _booking(ctx, hold)
    if not r.get("ok"):
        return _refused(r)
    b = r.get("result") or {}
    said = W["confirmed"].format(hotel=b["hotel_name"], nights=_n(b["stay"]["nights"], "night", "nights"),
                                 from_=_date(b["stay"]["check_in"]), number=b["reservation_number"])
    if b.get("manage_url"):   # §4.5: "Then, only with the one-time manage_url"
        said += " " + W["manage_url"].format(url=b["manage_url"])
    return {"status": "confirmed", "say": said, **({"open": b["manage_url"]} if b.get("manage_url") else {})}


# ── 9 · cancel: §4.5 by the booking's own cancellation and cancel_cost ───────────────────────────────────────────────────────────────

async def cancel_stay(ctx, a: dict) -> dict:
    hold = (await _kept(ctx.account)).get("hold") or {}
    if not hold.get("item_ref"):
        return {"status": "nothing_booked", "say": W["unreachable"]}
    r = await _booking(ctx, hold)
    if not r.get("ok"):
        return _refused(r)
    b = r.get("result") or {}
    c = (b.get("cancellation") or {}).get("outcome") or {}
    if c.get("kind") == "CONFIRMED":   # §4.5 Cancel done: the amount is `paid`, refunding or refunded (P168 (b)) — never a second figure
        paid = b.get("paid") or {}
        if paid.get("state") in ("refunding", "refunded") and _money(paid):
            return {"status": "cancelled", "say": W["cancelled"].format(amount=_money(paid))}
        log.warning("[stay_door] a CONFIRMED cancel with paid %s: no §4.5 row, Unreachable words", paid.get("state"))
        return {"status": "refused", "say": W["unreachable"]}
    if c.get("kind") == "UNKNOWN":
        return {"status": "cancel_unknown", "say": W["cancel_unknown"]}
    if not b.get("manageable"):   # Q80: past manage_until
        return {"status": "closed", "say": W["cancel_closed"]}
    kind = (b.get("cancel_cost") or {}).get("kind")
    if kind == "non_refundable":
        return {"status": "non_refundable", "say": W["cancel_non_refundable"]}
    if kind == "review":
        return {"status": "review", "say": W["cancel_review"]}
    if kind in ("free", "penalty", "not_stated"):   # each ends "Reply CANCEL": refused by name until the door can press (NEEDS)
        return await _needs(ctx.account, "cancel_proof", *(("cancel_refund",) if kind != "not_stated" else ()),
                            say=W["cancel_not_yet"])
    log.warning("[stay_door] cancel_cost %s: no §4.5 row, Unreachable words", kind)
    return {"status": "refused", "say": W["unreachable"]}


# ── the tools ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

_IN = typing.get_type_hints(KC.StaysCheckIn)
_CHECK_PROPS = {"hotel": {"type": "string", "description": "the hotel's page link from the site, exactly as they sent it (or its id)"},
                **{f: {"type": "string" if _IN[f] is str else "integer", "description": f"as they said it ({f})"} for f in CHECK_FIELDS}}
_OUT = {"type": "object", "properties": {"status": {"type": "string"}, "say": {"type": "string"}}}


#: P239 · where these tools are offered: WhatsApp only — the door is a verified WhatsApp number (hold_stay and _door refuse without
#: one), so on the /s2 page they could only end in the Unreachable words. Read by agapi.v0.offered_on, nowhere else.
SURFACES = ("wa",)


def tools() -> List[dict]:
    from agapi.v0 import _t
    return [
        _t("check_stay", "Magellan", check_stay, "Live rates for ONE hotel they want to book (its page link from the site), for their dates "
           "and party — read live at the hotel now, never from a cache. Say its `say`. Ask for what's missing; never guess.",
           _CHECK_PROPS, ["hotel"], _OUT, ["not_built", "refused"], surfaces=SURFACES),
        _t("hold_stay", "Austen", hold_stay, "They picked one of check_stay's rates (its number): opens their trip and holds it, then "
           "says the booking service's read-back and asks their yes. Call it for EVERY pick, even when an earlier hold said it couldn't "
           "book or was still checking: only this call knows how the hold stands now. Say its `say` word for word.",
           {"rate": {"type": "integer", "minimum": 1}}, ["rate"], _OUT, ["not_built", "refused"], austen=True, surfaces=SURFACES),
        _t("stay_pay_link", "Pacioli", stay_pay_link, "Their yes to the held stay's read-back: sends the one page to pay and book it (a "
           "link, never a price). Say its `say`.", {}, [], _OUT, ["not_built"], surfaces=SURFACES),
        _t("stay_status", "Magellan", stay_status, "How their stay booking stands (booked, being confirmed, or not booked). Say its `say`.",
           {}, [], _OUT, ["not_built"], surfaces=SURFACES),
        _t("cancel_stay", "Austen", cancel_stay, "They want to cancel their booked stay: says where its cancellation stands, or what the "
           "hotel's terms allow. Say its `say` word for word.", {}, [], _OUT, ["not_built"], austen=True, surfaces=SURFACES),
    ]


__all__ = ["check_stay", "hold_stay", "stay_pay_link", "stay_status", "cancel_stay", "tools", "hotel_of", "outcome_say"]
