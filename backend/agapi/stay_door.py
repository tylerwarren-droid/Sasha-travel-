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

P262 · THE STEPS ARE DECIDED BY CODE, NEVER BY THE MODEL (Tyler's WhatsApp, 7 Dec: a bare "1" answered "still checking" with no hold; a YES
after the read-back met "Nothing is waiting for a yes"; "check again" dropped the kept hold):
  · what waits for the person's reply is the ONE pending record (agapi/pending): a rate list → a pick, a read-back → a yes, a step under
    way → a wait. A bare number after a rate list IS hold_stay(that rate); a yes after a read-back IS stay_pay_link — run by code.
  · a check or hold AgAPI is still doing (idempotency_in_flight, or no answer in time) is never asked for again by the person: W["stand_by"]
    is said, the step's exact act {op, body, key} is kept (WAIT), and the SAME act is sent again after AgAPI's own Retry-After until AgAPI
    answers; that answer's §4.5 words are delivered on their door unprompted (booking_signer/channel.tell) and written to the pending record.
  · while a step is under way, or a hold is kept, the same hotel, dates and party never start a new check nor drop the hold: only a
    different ask (another hotel, other dates, another party) does.
P269 · THE PAID STAY'S ENDING IS TOLD ON ITS DOOR (AgAPI 1.146.8 drives a paid stay to booked or failed, P266): the hold keeps its
read_back_id; a sent pay link is kept by it (SENT), apart from `hold`, which a different ask replaces. AgAPI's webhook (act.confirmed /
act.failed, signed — booking_signer/agapi_webhook) names the read-back; `landed` reads acts.status (W5: the event is a notification, not
proof), says §4.5's row once (Confirmed through stays.manage's door form on the person's verified link, or outcome_say's) through
channel.tell, and writes the pending record. Nobody who hasn't written is messaged: channel.tell's WhatsApp send is inside the 24-hour
window only (no template), else S2's kept news.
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
    "stand_by": "Stand by — I'll send you a message shortly.",   # P262 · a check / hold AgAPI is still doing: its answer is sent unprompted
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
    "unreachable": "We can't book right now. Nothing was booked; please try again shortly.",   # §4.5: before anything was paid
    # P271/P272 · "Paid, not booked" (DESIGN §4.5): a PAID stay's booking act ended FAILED / REFUSED / UNREACHABLE with no why of its own
    "paid_not_booked": "That booking didn't go through, so your card was not charged. If your bank shows a pending amount, it will drop "
                       "off within a few days. Would you like me to try again, or look at other dates or hotels?",
    # P278 · the hold's price window ran out BEFORE anything was paid (its own expires_at, or AgAPI's hold_expired). §4.5 has NO row for
    # it — EU asked (P278 report). Meanwhile §4.5's closest row is said, NAMED: "Paid, not booked" (it is true here — the card was not
    # charged — and it ends in the offer a yes answers: try again, i.e. a fresh check of the same ask). The SAME words, never a copy.
    "confirmed": "You're booked at {hotel}, {nights} from {from_}. Your reservation number is {number}; we've emailed you a link to "
                 "manage it.",
    "manage_url": "You can also open your booking here: {url}. Please keep this link to yourself.",
    "cancel_review": "This booking can't be cancelled here. Contact us and quote your reservation number.",
    "cancel_closed": "This booking can no longer be changed.",
    "cancelled": "Cancelled. {amount} is on its way back to your card; banks take 5–7 working days.",
    # P298 · a CONFIRMED cancel whose act refunds nothing (its rate kept it all, or no refund was promised)
    "cancelled_no_refund": "Cancelled. This rate had no refund, so nothing is returned.",
    # P298 · the cancel's quote ends with the tap — the guest's yes is their own tap on the manage link that reached them (AP5, §3.5)
    "cancel_tap": "Tap here to cancel: {url}",
    "cancelling": "Cancelling now — I'll message you here when it's done.",
    "cancel_failed": "That cancel didn't go through, so your booking stands.",
    "cancel_unknown": "We're confirming the cancellation with the hotel and will email you when it's done.",
}
#: P272 (Tyler's decision: YES) · a PAID stay ended by "gone", "price_changed" or "refused": §4.5's row, then this ONE sentence — the
#: same words "paid_not_booked" says (asserted below, so the two can never drift)
W["hold_expired"] = W["paid_not_booked"]   # P278 · interim, named above; EU's own row replaces this line
PENDING = "If your bank shows a pending amount, it will drop off within a few days."
assert PENDING in W["paid_not_booked"]
FIELD_WORDS = {"given_name": "first name", "family_name": "surname", "email": "email address", "phone": "phone number"}
BOARD = {"room_only": "room only", "breakfast": "breakfast", "half_board": "half board", "full_board": "full board",
         "all_inclusive": "all inclusive"}   # §2's list in words; "unknown" omits the board phrase (§3.1)
ORDER = {"yes": 0, "unknown": 1, "no": 2}   # §4.5: refundable first, then unknown, then non-refundable — each group in the order read
#: ⛔ Steps whose words need a fact AgAPI doesn't give Sasha yet — refused BY NAME (nothing composed, the Unreachable words said, logged):
NEEDS: Dict[str, str] = {}   # P298 · empty: the cancel's yes is the guest's tap on their manage link, and its refund is the act's own
#: P259 · trip.hold's read_back.lines for a stay are AgAPI's stay_booking.stay_terms, in its order: the hotel, the dates, the guest, THE
#: MONEY (money_line), the cancellation. The contract's lines carry no label ("the exact words, in order"), so this position is AgAPI's
#: fact held here — a DEBT (CR: name the money line, or give trip.hold `amounts`). A read-back of any other shape is not said: the
#: Unreachable words, logged, and nothing is kept for a YES.
STAY_LINES, MONEY_LINE = 5, 3
#: P262 · AgAPI hasn't answered the act yet: still doing it (its own code) or no answer in the transport's time — the SAME act is sent again
STILL = (ERR.IDEMPOTENCY_IN_FLIGHT, "timeout")
#: P284 · inside a wait whose job AgAPI dated (details.job.deadline), an answer that is NOT AgAPI's word on the job — no answer in time, not
#: reached, or held by AgAPI's own "slow down" — never ends it: the SAME act is asked again until the deadline (AgAPI 1.147.0: every job
#: ends by then, with its answer or its named refusal). Only the act's result, or its own refusal, ends a wait before that.
NO_WORD = ("timeout", "unreachable", ERR.RATE_LIMITED)
WAIT = "wait"   # the stay door's record: the act under way {step, op, key, body, rate?, after, at} — one per account, survives a deploy
#: P269 · the holds whose pay link was sent, by read_back_id → {hold_id, intent_id, item_ref, read_back_id, told?}: what AgAPI's outcome
#: (its webhook names the read-back) is told on. Apart from `hold`, which a different ask replaces — a paid hold's ending is still theirs.
SENT = "sent"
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


def to_pick(door: dict) -> dict:
    """P288 · THE ONE "pick a number" message: never §4.5's "Reply with the number…" on its own — always WITH the list it asks about, the
    kept check's rates (§4.5's Rates offer, the same words offer() said). Found live (8 Dec 16:43Z): the list's own delivery was refused,
    and "any news?" heard only "Reply with the number of the one you'd like." No list kept → nothing to pick from: their hotel is asked."""
    check = (door or {}).get("check") or {}
    if check.get("rates") and check.get("hotel_name") and check.get("body"):
        return {"status": "rates", "say": offer(check, check["body"])}
    return {"status": "ask", "missing": "hotel_id", "say": ASK["hotel_id"]}


# ── 1 · the live rates ───────────────────────────────────────────────────────────────────────────────────────────────────────────

async def check_stay(ctx, a: dict) -> dict:
    hotel = hotel_of(a.get("hotel") or "")
    if not hotel:
        return {"status": "ask", "missing": "hotel_id", "say": ASK["hotel_id"]}
    missing = [f for f in CHECK_FIELDS if a.get(f) in (None, "")]
    if missing:
        return {"status": "ask", "missing": missing[0], "say": ASK.get(missing[0], f"I need {missing[0]}.")}
    body = {"hotel_id": hotel, **{f: a[f] for f in CHECK_FIELDS}, "profile": PROFILE}
    door = await _kept(ctx.account)
    kept = door.get("check") or {}
    if kept.get("body") == body and (door.get(WAIT) or (live(door.get("hold")) and door["hold"].get("said"))):
        # P262 · the same hotel, dates and party while a step is under way or a hold is kept: nothing new is asked — the step stands
        if door.get(WAIT):
            watch(ctx.account)   # its watch, if a restart or a failure stopped it (a running one is left as it is)
        return stands(door)
    key = kept["key"] if kept.get("body") == body and kept.get("pending") else _new_key("stays", ctx.account, body)
    # a different ask, or a kept hold whose window ran out (P278: never replayed — a FRESH check and hold through AgAPI): anew
    await _keep(ctx.account, check={"key": key, "body": body, "pending": True}, hold=None, recheck=None, **{WAIT: None})
    r = await _send(ctx.account, OP.STAYS_CHECK, body, key)
    if _still(r):   # the seat is still reading: the SAME act again after AgAPI's Retry-After, its answer delivered unprompted (P262)
        return await _wait(ctx.account, {"step": "check", "op": OP.STAYS_CHECK, "key": key, "body": body}, r)
    return await rates_of(ctx.account, key, body, r)


async def rates_of(account: str, key: str, body: dict, r: dict) -> dict:
    """stays.check's answer → §4.5's words (the turn's, and the same act's answer delivered later: ONE function)."""
    if not r.get("ok"):   # P284 · its job ended without a read (or AgAPI refused): the key is spent — the next ask is a NEW key
        await _keep(account, check=None, **{WAIT: None})
        return _refused(r)
    res = r.get("result") or {}
    rates = ordered(list(res.get("rates") or []))
    await _keep(account, check={"key": key, "body": body, "item_ref": res.get("item_ref"), "hotel_name": res.get("hotel_name"),
                                "check_out": res.get("check_out"), "rates": rates}, **{WAIT: None})   # stays_check_out's own (1.145.0)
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
    door = await _kept(ctx.account)
    if (door.get(WAIT) or {}).get("step") == "check":   # P262 · the rates aren't read yet: nothing to pick from — they're on their way
        return {"status": "checking", "say": W["stand_by"]}
    check = door.get("check") or {}
    rates, item = check.get("rates") or [], check.get("item_ref")
    try:
        pick = rates[int(a.get("rate")) - 1]
    except (TypeError, ValueError, IndexError):
        return to_pick(door)   # P288 · the list it asks about, with the ask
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
    key = "hold_" + hashlib.sha256(f"{check.get('key')}|{item}|{pick['observation_id']}".encode()).hexdigest()[:32]   # this check's pick, once
    body = {"end_user": eu, "items": [item_in]}
    h = await _send(ctx.account, OP.TRIP_HOLD, body, key)
    if _still(h):   # P246 · the seat is still reading the checkout · P262 · the SAME act again after AgAPI's Retry-After (this pick's key,
        # this exact body), its read-back delivered unprompted — never "ask me again", never the Unreachable words for a hold under way
        return await _wait(ctx.account, {"step": "hold", "op": OP.TRIP_HOLD, "key": key, "body": body, "rate": int(a.get("rate"))}, h)
    return await read_back_of(ctx.account, int(a.get("rate")), h, ctx.started)


async def read_back_of(account: str, rate: int, h: dict, at) -> dict:
    """trip.hold's answer → §4.5's read-back (the turn's, and the same act's answer delivered later: ONE function). The hold is kept only
    for a read-back that is said — a YES pays for these words."""
    if not h.get("ok"):   # P284 · the hold's job ended without a read: its pick's key is spent — a new pick needs a fresh check
        await _keep(account, check=None, **{WAIT: None})
        return _refused(h)
    check = (await _kept(account)).get("check") or {}
    pick = (check.get("rates") or [])[rate - 1]
    res = h.get("result") or {}
    if not check.get("hotel_name") or not check.get("check_out"):   # stays.check's own fields; absent → no §4.5 row, logged
        log.warning("[stay_door] the kept check has no hotel_name / check_out: no §4.5 row, Unreachable words")
        await _keep(account, **{WAIT: None})
        return {"status": "refused", "say": W["unreachable"]}
    lines = list(((res.get("read_back") or {}).get("lines")) or [])
    if len(lines) != STAY_LINES or not str(lines[MONEY_LINE]).strip():   # P259 · the money is AgAPI's words or nothing is said
        log.warning("[stay_door] trip.hold's read-back has %d lines, not a stay's %d: no money line, Unreachable words", len(lines), STAY_LINES)
        await _keep(account, **{WAIT: None})
        return {"status": "refused", "say": W["unreachable"]}
    b = check["body"]
    if not live({"hold_id": res.get("hold_id"), "expires_at": res.get("expires_at")}):   # P278 · a replayed answer past its window
        await _keep(account, **{WAIT: None})
        return await expired(account, {"hold_id": None, "body": b}) if res.get("expires_at") else _no_expiry(account)
    terms = W["rb_terms_no"] if pick.get("refundable") == "no" else _terms(pick)
    said = W["read_back"].format(
        hotel=check["hotel_name"], room=pick.get("room_name") or "", board=_board(pick), nights=_n(b["nights"], "night", "nights"),
        from_=_date(b["check_in"], weekday=True), to=_date(check["check_out"], weekday=True), adults=_n(b["adults"], "adult", "adults"),
        money=lines[MONEY_LINE], terms=terms)
    await _keep(account, hold={"hold_id": res["hold_id"], "intent_id": res["intent_id"], "item_ref": check.get("item_ref"),
                               "read_back_id": (res.get("read_back") or {}).get("read_back_id"),   # P269 · how its outcome finds it
                               "body": b,   # P272 · its own ask: a price_changed ending re-checks THIS (ended)
                               "expires_at": res["expires_at"],   # P278 · AgAPI's own window: live() is the one test
                               "at": at.isoformat(), "said": said}, **{WAIT: None})
    return {"status": "read_back", "say": said}


def live(hold: Optional[dict]) -> bool:
    """P278 · THE ONE test of a kept hold: it stands only while AgAPI's own expires_at (trip.hold's, kept with it) is ahead. No expires_at
    (a hold kept before P278, or an answer without one) is NOT live — unknown is not yes. Every reader that would SAY or ACT ON a kept
    hold's read-back asks this (check_stay / stands, stay_pay_link, agapi/pending); its outcome (stay_status, landed, SENT) never does —
    a paid hold's ending is told whenever it comes."""
    from datetime import datetime, timezone
    from sasha_clock import real_now
    try:
        t = datetime.fromisoformat(str((hold or {}).get("expires_at") or "").replace("Z", "+00:00"))
        return bool((hold or {}).get("hold_id")) and t.tzinfo is not None and t > real_now(timezone.utc)
    except ValueError:
        return False


async def expired(account: str, hold: dict) -> dict:
    """P278 · THE ONE telling of a hold whose window ran out before payment — by its own expires_at or by AgAPI's hold_expired: the hold is
    dropped (never said or paid again), its own ask is kept as `recheck` (a yes runs a FRESH check of it: agapi/pending → check_stay), and
    §4.5's words are said (W["hold_expired"])."""
    if ((await _kept(account)).get("hold") or {}).get("hold_id") == hold.get("hold_id"):
        await _keep(account, hold=None, recheck=hold.get("body") or None)
    log.info("[stay_door] the kept hold's window ran out before payment: hold_expired words, a yes re-checks")
    return {"status": "hold_expired", "say": W["hold_expired"]}


def recheck_args(body: Optional[dict]) -> Optional[dict]:
    """P278 · check_stay's arguments for a kept ask (an expired hold's `recheck`): the same hotel, dates and party — never a replay."""
    if not body or not body.get("hotel_id"):
        return None
    return {"hotel": body["hotel_id"], **{f: body.get(f) for f in CHECK_FIELDS}}


def _no_expiry(account: str) -> dict:
    log.warning("[stay_door] trip.hold gave no expires_at: no §4.5 row, Unreachable words, nothing kept for a YES")
    return {"status": "refused", "say": W["unreachable"]}


def stands(door: dict) -> dict:
    """P262 · what stands now, said again: the step under way (Stand by) or the kept hold's read-back — never a new ask."""
    if door.get(WAIT):
        return {"status": "checking", "say": W["stand_by"]}
    return {"status": "read_back", "say": door["hold"]["said"]}


# ── P262 · a step AgAPI is still doing: the SAME act again after AgAPI's Retry-After, its answer delivered unprompted ───────────────

def _still(r: dict) -> bool:
    return not r.get("ok") and KC.refusal(r).get("code") in STILL


def _after(r: dict) -> Optional[float]:
    """AgAPI's own Retry-After for this answer (agapi_route carries the header into details.retry_after_s); 0 for a transport timeout
    (the re-send is itself AgAPI's answer); None: AgAPI said it is still working and gave no time — nothing to wait on."""
    e = KC.refusal(r)
    if e.get("code") == "timeout":
        return 0.0
    try:
        return float(e["details"]["retry_after_s"])
    except (KeyError, TypeError, ValueError):
        return None


def _job(r: dict) -> dict:
    """P284 · AgAPI 1.147.0's details.job on a 409 idempotency_in_flight: {state, reason, deadline, retry_after_s} — or {}."""
    j = (KC.refusal(r).get("details") or {}).get("job")
    return dict(j) if isinstance(j, dict) else {}


def _past(deadline: Optional[str]) -> bool:
    from datetime import datetime, timezone
    from sasha_clock import real_now
    try:
        t = datetime.fromisoformat(str(deadline).replace("Z", "+00:00"))
        return t.tzinfo is not None and real_now(timezone.utc) >= t
    except ValueError:
        return False


def _waiting(w: dict, r: dict) -> dict:
    """The kept wait, updated from AgAPI's latest answer: its Retry-After, and its job's deadline and reason (kept when an answer has
    none — a timeout says nothing new about the job)."""
    j = _job(r)
    after = _after(r)
    return {**w, "after": after if after is not None else w.get("after"),
            **({"deadline": j["deadline"]} if j.get("deadline") else {}), **({"reason": j.get("reason")} if j else {})}


async def _wait(account: str, act: dict, r: dict) -> dict:
    from sasha_clock import real_now
    from datetime import timezone
    await _keep(account, **{WAIT: {**_waiting(act, r), "after": _after(r), "at": real_now(timezone.utc).isoformat()}})
    watch(account)
    return {"status": "checking", "say": W["stand_by"]}


SLEEP = None   # asyncio.sleep; a test drives time
_WATCHING: Dict[str, Any] = {}


def watch(account: str) -> None:
    import asyncio
    t = _WATCHING.get(account)
    if t is None or t.done():
        try:
            _WATCHING[account] = asyncio.get_running_loop().create_task(_watch(account))
        except RuntimeError:
            _WATCHING.pop(account, None)


async def _watch(account: str) -> None:
    """P262/P284 · THE FALLBACK (job.finished is a nudge that can be late, twice, or lost — W4/W5): the SAME act, with the SAME key, after
    AgAPI's own Retry-After, until it answers — never stopped before the job's deadline (a seat_signed_out job resumes after sign-in)."""
    import asyncio
    try:
        while True:
            w = (await _kept(account)).get(WAIT)
            if not w:
                return
            if w.get("after") is None:   # AgAPI gave no time to wait: never a guessed one — the act's state is not known, said so
                log.warning("[stay_door] %s still under way with no Retry-After: Unreachable words", w.get("op"))
                async with _lock(account):
                    await _end(account, w)
                return
            await (SLEEP or asyncio.sleep)(w["after"])
            r = await _send(account, w["op"], w["body"], w["key"])
            if await _land(account, w, r) is not False:
                return
    except Exception as e:   # the watch itself failed: logged; the act stays kept and restore() picks it up again
        log.warning("[stay_door] the wait failed: %s", type(e).__name__)


_LOCKS: Dict[str, Any] = {}


def _lock(account: str):
    """One lock per account, on the running loop (a lock belongs to the loop it is used on: a new loop starts a new set)."""
    import asyncio
    loop = asyncio.get_running_loop()
    if _LOCKS.get("loop") is not loop:
        _LOCKS.clear()
        _LOCKS["loop"] = loop
    return _LOCKS.setdefault(account, asyncio.Lock())


async def _land(account: str, w: dict, r: dict, webhook_id: Optional[str] = None) -> Optional[bool]:
    """P284 · THE ONE landing of a waited act's answer — the wait's own re-send and AgAPI's job.finished push both come here, one at a
    time per account, so an answer is said ONCE: True said now; False still under way (the wait goes on); None not this wait's any more
    (a newer ask replaced it, or its answer was already said)."""
    async with _lock(account):
        door = await _kept(account)
        now_w = door.get(WAIT) or {}
        if now_w.get("key") != w["key"] or (webhook_id and webhook_id in (door.get(PUSHED) or [])):
            return None
        out = await _settle(account, w, now_w, r)
        if webhook_id:   # W4 · at least once: a push is marked handled only once it IS (a failure above → AgAPI delivers it again)
            await _keep(account, **{PUSHED: (((await _kept(account)).get(PUSHED) or []) + [webhook_id])[-PUSHED_KEEP:]})
        return out


async def _settle(account: str, w: dict, now_w: dict, r: dict) -> bool:
    """Inside _land's lock: AgAPI's answer → still under way (False), or said (True)."""
    still = _still(r) or (KC.refusal(r).get("code") in NO_WORD and now_w.get("deadline") and not r.get("ok"))
    if still and not (now_w.get("deadline") and _past(now_w["deadline"]) and now_w.get("asked_after")):
        nxt = _waiting(now_w, r)
        if now_w.get("deadline") and _past(now_w["deadline"]):
            nxt["asked_after"] = True   # past AgAPI's deadline: asked ONCE more (its sweep ends every job by then), then ended
        await _keep(account, **{WAIT: nxt})
        return False
    if still:   # past the deadline and still no word on the job: never "Stand by" without an ending — §4.5's Unreachable words
        log.warning("[stay_door] %s past its job's deadline with no answer: Unreachable words", w.get("op"))
        await _end(account, now_w)
        return True
    out = await (rates_of(account, w["key"], w["body"], r) if w["step"] == "check" else
                 read_back_of(account, int(w["rate"]), r, __import__("sasha_clock").real_now(__import__("datetime").timezone.utc)))
    await _deliver(account, w, out)
    return True


async def _end(account: str, w: dict) -> None:
    """A wait ended with no answer from AgAPI: its key is spent (a new try is a new key), and §4.5's Unreachable words are said."""
    await _keep(account, check=None, **{WAIT: None})
    await _deliver(account, w, {"status": "refused", "say": W["unreachable"]})


#: P284 · AgAPI 1.4's job.finished (EU P283, W7): the event's name — NOT in the vendored contract yet (1.145.0); a DEBT: read it from the
#: contract once 1.4 is vendored (CR) and re-vendored here. Its webhook_ids handled, kept with the door (W4), the latest PUSHED_KEEP.
JOB_EVENT = "job.finished"
PUSHED, PUSHED_KEEP = "pushed", 20


async def job_finished(event: dict, target: Optional[str] = None) -> Dict[str, Any]:
    """P284 · AgAPI says a seat job a request of Sasha's opened has ended (a NUDGE, never proof — W5): the wait it belongs to is found by
    data.job {operation, idempotency_key}; the SAME act is sent again with the SAME key at once — done → its answer; refused / expired →
    its own named refusal (any reason, known or not) — and landed through _land (said once, unprompted). No such wait → nothing."""
    from agapi import s2_memory as M
    job = (((event or {}).get("data") or {}).get("job")) or {}
    op, key, wid = str(job.get("operation") or ""), str(job.get("idempotency_key") or ""), str((event or {}).get("webhook_id") or "")
    if (event or {}).get("event") != JOB_EVENT or not op or not key:
        return {"told": False, "why": "not_a_job"}
    for account, door in await M.accounts_with(KIND):
        w = (door or {}).get(WAIT) or {}
        if w.get("key") == key and w.get("op") == op:
            if not await _same_host(account, target):
                log.warning("[stay_door] job.finished signed by %s, but this wait is on another AgAPI: ignored", target)
                return {"told": False, "why": "other_host"}
            r = await _send(account, w["op"], w["body"], w["key"])
            got = await _land(account, w, r, webhook_id=wid or None)
            if got is False:
                watch(account)   # AgAPI still says it is under way (the push came early): the wait goes on
            return {"told": bool(got), "why": {True: "told", False: "still_under_way", None: "already_told"}[got],
                    "state": job.get("state")}
    return {"told": False, "why": "no_wait"}


async def _deliver(account: str, w: dict, out: dict) -> None:
    """The answer, sent on their door unprompted (the ONE outcome send), and written to the ONE pending record."""
    from booking_signer import channel as CH
    from agapi import s2_memory as M
    tool = "check_stay" if w.get("step") == "check" else "hold_stay"
    # P288 · the follow-up this wait's "Stand by" owed (keyed by the act's key: one wait, one follow-up) — its own outbound, never a
    # second answer to the inbound that asked; every ending of a wait comes here (the wait's re-send, job.finished, the timeout line)
    await CH.tell(account, out["say"], news_key=f"stay:{w.get('key')}", owed=f"stay:{w.get('key')}")
    await M.note_pending(account, [{"tool": tool, "ok": True, "status": out.get("status")}], out["say"])


async def restore() -> int:
    """At start-up: every account's act under way back into its watch (as trip_planner.restore). → how many."""
    from agapi import s2_memory as M
    n = 0
    for account, door in await M.accounts_with(KIND):
        if (door or {}).get(WAIT):
            watch(account)
            n += 1
    return n


def picked(said: Optional[str]) -> Optional[int]:
    """P262 · a reply that is ONLY a rate's number ("1", "2.", "Rate 1", "number 2", "#3") → that number; anything else → None."""
    m = re.fullmatch(r"\s*(?:(?:rate|option|number|no\.?)\s*|#\s*)?(\d{1,2})\s*[.!)]?\s*", str(said or ""), re.I)
    return int(m.group(1)) if m else None


# ── 3 · their yes → the one payment page's link ──────────────────────────────────────────────────────────────────────────────────

async def stay_pay_link(ctx, a: dict) -> dict:
    from agapi.v0 import explicit_yes
    door = await _kept(ctx.account)
    hold = door.get("hold") or {}
    if door.get(WAIT):   # P262 · the hold is still under way: its read-back comes first, unprompted
        return {"status": "checking", "say": W["stand_by"]}
    if not hold.get("hold_id"):
        return to_pick(door)   # P288 · nothing held: the list to pick from, never the bare ask
    if not live(hold):   # P278 · its window ran out: never sent to AgAPI as if it stood
        return await expired(ctx.account, hold)
    if hold.get("at", "") >= ctx.started.isoformat() or not explicit_yes(getattr(ctx, "user_said", "") or ""):
        return {"status": "ask", "say": "Reply YES to book it."}
    r = await _send(ctx.account, OP.TRIPS_PAYMENT_PAGE, {"hold_id": hold["hold_id"]})
    if not r.get("ok") and KC.refusal(r).get("code") == ERR.HOLD_EXPIRED:   # P278 · AgAPI's own word that the window ran out
        return await expired(ctx.account, hold)
    if not r.get("ok"):
        return _refused(r)
    url = (r.get("result") or {}).get("payment_url")
    if hold.get("read_back_id"):   # P269 · the hold whose page is out: its outcome is told on its door, whatever they ask next
        await _keep(ctx.account, **{SENT: {**(door.get(SENT) or {}), hold["read_back_id"]: {
            k: hold.get(k) for k in ("hold_id", "intent_id", "item_ref", "read_back_id", "body")}}})
    return {"status": "link", "open": url, "say": W["pay"].format(url=url)}


# ── · the outcome ────────────────────────────────────────────────────────────────────────────────────────────────────────────────

ENDED = ("FAILED", "REFUSED", "UNREACHABLE")   # a booking act's endings that are not a booking
PAID_WHY = ("gone", "price_changed", "refused")   # §4.5's refusals at the press whose words say "your card was not charged"


def outcome_say(o: dict) -> Optional[str]:
    """§4.5 by outcome.kind, then why. CONFIRMED → None: its words are the booking's (stays.manage's door form, `confirmed`). R-P1:
    TAAP's reference is never said.
    P272 · an outcome read here is the stay's BOOKING act's (acts.status by the hold's intent), and AgAPI writes a stay's booking act
    only for a PAID hold — agapi_service/stay_booking.py drive(): no authorisation → no act ("unpaid", or closed with nothing moved);
    not_booked(): "THE ONE ending of a paid hold that is not a booking". So FAILED / REFUSED / UNREACHABLE here is always a paid stay:
      · why gone / price_changed / refused → that §4.5 row + PENDING (Tyler, P272); payment_declined → its row (nothing was paid);
      · any other why, or none (not_pressed, hold_expired, seat_unavailable — AgAPI's WHY) → §4.5 "Paid, not booked".
    §4.5's Unreachable words are for endings BEFORE anything was paid — an op AgAPI refused (_refused), never an act's outcome — and
    for a kind with no §4.5 row (logged)."""
    k = str(o.get("kind") or "")
    if k in ("AWAITING_PAYMENT", "REQUESTED", "UNKNOWN"):
        return W[k]
    if k in ENDED:
        why = o.get("why")
        if why in PAID_WHY:
            return W[why] + " " + PENDING
        return W["payment_declined"] if why == "payment_declined" else W["paid_not_booked"]
    if k != "CONFIRMED":
        log.warning("[stay_door] outcome %s has no §4.5 row", k)
        return W["unreachable"]
    return None


async def stay_status(ctx, a: dict) -> dict:
    door = await _kept(ctx.account)
    hold = door.get("hold") or {}
    if not hold.get("intent_id"):
        return {**to_pick(door), "held": False}   # P288 · "any news?" with nothing held: the list they're picking from
    if hold.get("read_back_id") not in (door.get(SENT) or {}):   # SENT: written when its pay page went out (stay_pay_link) — the one record
        # P288 · held, its pay link not sent: nothing can have been paid, so there is no booking act to read (AgAPI writes a stay's act only
        # for a PAID hold — acts.status answers 404 unknown_act; live 16:56Z that became the Unreachable words). Answered from the hold:
        # its read-back again while its window is open ("… Reply YES to book it."), else the hold_expired telling (P278).
        return {"status": "read_back", "say": hold["said"]} if live(hold) and hold.get("said") else await expired(ctx.account, hold)
    r = await _send(ctx.account, OP.ACTS_STATUS, {"intent_id": hold["intent_id"]})
    if not r.get("ok") and (KC.refusal(r).get("code"), KC.refusal(r).get("rule")) == (ERR.NOT_FOUND, "unknown_act"):
        r = {"ok": True, "result": {"acts": []}}   # its page is out and nothing is paid yet: no act — §4.5 "Not paid yet" (below)
    if not r.get("ok"):
        return _refused(r)
    acts = list((r.get("result") or {}).get("acts") or [])
    o = (acts[-1] if acts else {}).get("outcome") or {"kind": "AWAITING_PAYMENT"}
    if o.get("kind") == "CONFIRMED":   # §4.5 Confirmed, from the booking's own answer (its reservation number exists only from now)
        return await confirmed(ctx, hold)
    return await ended(ctx, o, hold)


async def ended(ctx, o: dict, hold: dict) -> dict:
    """THE ONE telling of a booking act's outcome that is not CONFIRMED (the person's ask, stay_status, and AgAPI's webhook, landed).
    §4.5 price_changed: "Here is today's price.", followed by a new rates offer — a NEW check of THAT hold's own ask (`body`, kept with
    it when its pay link was sent), so the webhook's telling has today's price too."""
    said = outcome_say(o)
    if o.get("why") != "price_changed":
        return {"status": str(o.get("kind")).lower(), "say": said}
    body = hold.get("body") or {}
    if not body:
        log.warning("[stay_door] price_changed, but the hold kept no ask: §4.5's words without a new offer")
        return {"status": "price_changed", "say": said, "rates": None}
    if ((await _kept(ctx.account)).get("hold") or {}).get("read_back_id") == hold.get("read_back_id"):
        await _keep(ctx.account, hold=None)   # P262 · that hold ended at AgAPI (price_changed): today's price is a new check, never its words
    again = await check_stay(ctx, {"hotel": body.get("hotel_id"), **{f: body.get(f) for f in CHECK_FIELDS}})
    return {"status": "price_changed", "say": said + " " + again["say"] if again.get("status") == "rates" else said,
            "rates": again.get("status")}


# ── the booking, through the door: stays.manage's DOOR form (P183) — the reservation number, the manage link, the cancel's state ──

async def _door(ctx) -> Optional[dict]:
    """door_person: the person this door holds and the WhatsApp number this message came FROM (Q79). None off WhatsApp."""
    from agapi import venue_submit as VS
    d = VS.door()
    if not d or d.get("kind") != "whatsapp":
        return None
    eu = await VS.end_user(ctx.account)
    return {"person_ref": eu, "wa_id": d["wa_id"]} if eu else None


async def _linked_door(account: str) -> Optional[dict]:
    """P269 · the door with no turn (an outcome AgAPI told Sasha): the person and their VERIFIED WhatsApp link — the same number their
    messages arrive from (guest_whatsapp keeps the inbound sender as number_e164, the value inbound_phone puts on the turn's door)."""
    from agapi import venue_submit as VS
    from booking_signer import guest_whatsapp as GW
    ch = await GW.STORE.channel_of_account(account) if GW.STORE else None
    eu = await VS.end_user(account) if ch else None
    return {"person_ref": eu, "wa_id": ch["number_e164"]} if ch and eu and ch.get("number_e164") else None


async def _booking(ctx, hold: dict, door: Optional[dict] = None) -> Dict[str, Any]:
    """→ {ok, result: stays_manage_out} | {ok: False, …}. Each call mints a fresh manage_url at AgAPI (P134: per send), so it is read only
    where its answer is said. `door`: the turn's (default) or, with no turn, _linked_door's."""
    door = door or await _door(ctx)
    if not door or not hold.get("item_ref"):
        return {"ok": False, "error": {"code": "not_sent", "message": "no verified WhatsApp door or no booked item"}}
    return await _send(ctx.account, OP.STAYS_MANAGE, {"door": door, "item_ref": hold["item_ref"]})


async def confirmed(ctx, hold: dict, door: Optional[dict] = None) -> dict:
    r = await _booking(ctx, hold, door)
    if not r.get("ok"):
        return _refused(r)
    b = r.get("result") or {}
    said = W["confirmed"].format(hotel=b["hotel_name"], nights=_n(b["stay"]["nights"], "night", "nights"),
                                 from_=_date(b["stay"]["check_in"]), number=b["reservation_number"])
    if b.get("manage_url"):   # §4.5: "Then, only with the one-time manage_url"
        said += " " + W["manage_url"].format(url=b["manage_url"])
    return {"status": "confirmed", "say": said, **({"open": b["manage_url"]} if b.get("manage_url") else {})}


# ── P269 · the paid stay's outcome, told on its door when AgAPI says it landed (webhooks act.confirmed / act.failed) ──────────────

#: AgAPI's events this door hears (webhooks.register's `events`, scripts/agapi_webhook_register.py): the two endings of a paid stay
EVENTS = ("act.confirmed", "act.failed", "act.cancelled", "approval.given")   # P298: a cancel's yes (the tap) and its ending


class NotYet(Exception):
    """AgAPI couldn't be asked how the act stands (acts.status refused / unreachable): nothing told; AgAPI delivers again (W4)."""


async def _sent_of(read_back_id: str):
    from agapi import s2_memory as M
    for account, door in await M.accounts_with(KIND):
        got = ((door or {}).get(SENT) or {}).get(read_back_id)
        if got:
            return account, got
    return None, None


async def _same_host(account: str, target: Optional[str]) -> bool:
    """P288 · the AgAPI that signed an event is the one this account's stay acts went to (venue_submit.target: the ONE route that made
    the hold) — an event from another host is never acted on for it. No target (a caller inside Sasha): the route itself."""
    from agapi import venue_submit as VS
    return target is None or await VS.target(account) == target


async def landed(event: dict, target: Optional[str] = None) -> Dict[str, Any]:
    """AgAPI says a paid stay's act ended (a NOTIFICATION, never proof — W5). → what was done, for the log.
      · its read-back → the hold whose pay link this door sent (SENT); no such hold → nothing (another door's act, or none of Sasha's)
      · told once: the hold records the ending it told, so a second delivery (W4: at least once) tells nothing
      · the TRUTH is acts.status for that hold's intent — the same reader as stay_status; CONFIRMED → §4.5 Confirmed (stays.manage's door
        form, on the person's verified link); FAILED / REFUSED / UNREACHABLE → §4.5 by outcome.why (outcome_say); anything else is not
        settled yet: nothing told (its ending comes as its own event)
      · said through channel.tell — their open S2 page, else their WhatsApp inside its 24-hour window (guest_whatsapp.deliver sends no
        template, so a person who hasn't written in that window is never messaged there), else kept as S2 news for their return."""
    from booking_signer import channel as CH
    from agapi import s2_memory as M
    from types import SimpleNamespace
    rb = str(((event or {}).get("data") or {}).get("read_back_id") or "")
    if (event or {}).get("event") == "approval.given":   # P298 · the guest tapped: their cancel goes ahead
        return await cancel_tapped(event, target)
    if (event or {}).get("event") == "act.cancelled" or ((event or {}).get("event") == "act.failed" and not rb):
        return await cancel_ended(event, target)   # P298 · a cancel's ending, keyed on its act (a cancel has no read_back_id)
    if (event or {}).get("event") not in EVENTS or not rb:
        return {"told": False, "why": "not_a_stay_ending"}
    account, sent = await _sent_of(rb)
    if not account:
        return {"told": False, "why": "no_hold"}
    if not await _same_host(account, target):
        log.warning("[stay_door] %s signed by %s, but this stay was made on another AgAPI: ignored", event.get("event"), target)
        return {"told": False, "why": "other_host"}
    if sent.get("told"):
        return {"told": False, "why": "already_told"}
    r = await _send(account, OP.ACTS_STATUS, {"intent_id": sent["intent_id"]})
    if not r.get("ok"):
        e = KC.refusal(r)
        log.warning("[stay_door] an outcome landed but acts.status refused %s (%s): not told yet", e.get("code"), e.get("rule"))
        raise NotYet(e.get("code") or "refused")
    acts = list((r.get("result") or {}).get("acts") or [])
    o = (acts[-1] if acts else {}).get("outcome") or {}
    kind = str(o.get("kind") or "")
    if kind not in ("CONFIRMED", "FAILED", "REFUSED", "UNREACHABLE"):
        log.info("[stay_door] %s landed; acts.status says %s: not settled, nothing told", event["event"], kind or "nothing")
        return {"told": False, "why": "not_settled", "kind": kind}
    await _keep(account, **{SENT: {**((await _kept(account)).get(SENT) or {}), rb: {**sent, "told": kind}}})   # claimed BEFORE it is said
    if kind == "CONFIRMED":
        door = await _linked_door(account)
        out = await confirmed(SimpleNamespace(account=account), sent, door) if door else \
            {"status": "refused", "say": W["unreachable"]}
        if not door:
            log.warning("[stay_door] CONFIRMED, but the person has no verified WhatsApp link: no booking read, Unreachable words")
    else:
        out = await ended(SimpleNamespace(account=account, started=None), o, sent)
    # P288 · a paid stay's ending is the follow-up its pay link promised: its own outbound, sent once — never a second answer
    await CH.tell(account, out["say"], news_key=f"stay:{rb}", news_url=out.get("open"), owed=f"ending:{rb}")
    await M.note_pending(account, [{"tool": "stay_status", "ok": True, "status": out.get("status")}], out["say"])
    return {"told": True, "kind": kind}


# ── 9 · cancel: §4.5 by the booking's own cancellation and cancel_cost ───────────────────────────────────────────────────────────────

CANCEL = "cancel"   # P298 · the door's record of the cancel it quoted: {booking_act, item_ref, key, read_back_id, approval_id?, cancel_act?, told?}


def _cancel_said(o: dict, refund: Optional[dict]) -> str:
    """THE one wording of a cancel's ending, from the cancel act itself (trip.cancel's answer: its outcome and the refund it moves — the
    approved quote's, never recomputed): CONFIRMED → the refund, or that nothing is returned; anything else ended → the booking stands."""
    if o.get("kind") != "CONFIRMED":
        return W["cancel_failed"]
    return W["cancelled"].format(amount=_money(refund)) if (refund or {}).get("amount_minor") and _money(refund) else W["cancelled_no_refund"]


async def cancel_stay(ctx, a: dict) -> dict:
    """§4.5 by the booking's own state (stays.manage); a cancellable booking → trip.cancel's quote (AgAPI's read-back lines: the hotel and
    dates, the refund and the free-cancellation day) and the fresh manage link to tap. Their tap there IS the yes (AP5, stay_booking.
    proof_of: only the manage link that reached them approves a stay's cancel) — AgAPI tells Sasha (approval.given → cancel_tapped)."""
    hold = (await _kept(ctx.account)).get("hold") or {}
    if not hold.get("item_ref"):
        return {"status": "nothing_booked", "say": W["unreachable"]}
    r = await _booking(ctx, hold)
    if not r.get("ok"):
        return _refused(r)
    b = r.get("result") or {}
    c = (b.get("cancellation") or {}).get("outcome") or {}
    mine = (await _kept(ctx.account)).get(CANCEL) or {}
    if c.get("kind") in ("CONFIRMED", "FAILED", "REFUSED", "UNREACHABLE") and mine.get("cancel_act") == (b.get("cancellation") or {}).get("act_id"):
        r = await _cancel_answer(ctx.account, mine)   # this door's own cancel: its act's answer (the same reader as its ending)
        if r.get("ok"):
            res = r.get("result") or {}
            return {"status": "cancelled" if (res.get("outcome") or {}).get("kind") == "CONFIRMED" else "cancel_failed",
                    "say": _cancel_said(res.get("outcome") or {}, res.get("refund"))}
        return _refused(r)
    if c.get("kind") == "CONFIRMED":   # cancelled through another door: stays.manage's money (§4.5 Cancel done)
        paid = b.get("paid") or {}
        if paid.get("state") in ("refunding", "refunded") and _money(paid):
            return {"status": "cancelled", "say": W["cancelled"].format(amount=_money(paid))}
        if paid.get("state") == "taken":   # P298 · confirmed and nothing refunded: the rate kept it
            return {"status": "cancelled", "say": W["cancelled_no_refund"]}
        log.warning("[stay_door] a CONFIRMED cancel with paid %s: no §4.5 row, Unreachable words", paid.get("state"))
        return {"status": "refused", "say": W["unreachable"]}
    if c.get("kind") == "UNKNOWN":
        return {"status": "cancel_unknown", "say": W["cancel_unknown"]}
    if not b.get("manageable"):   # Q80: past manage_until
        return {"status": "closed", "say": W["cancel_closed"]}
    if (b.get("cancel_cost") or {}).get("kind") == "review":
        return {"status": "review", "say": W["cancel_review"]}
    if not b.get("act_id") or not b.get("manage_url"):
        log.warning("[stay_door] stays.manage gave no act_id or manage_url: no quote, Unreachable words")
        return {"status": "refused", "say": W["unreachable"]}
    key = _new_key("cancel", b["act_id"])
    q = await _send(ctx.account, OP.TRIP_CANCEL, {"act_id": b["act_id"]}, key=key)   # no approval: AgAPI answers with the quote
    e = KC.refusal(q)
    if e.get("code") == ERR.MANAGE_WINDOW_CLOSED:
        return {"status": "closed", "say": W["cancel_closed"]}
    if e.get("code") == ERR.NOT_CANCELLABLE:
        return {"status": "review", "say": W["cancel_review"]}
    d = e.get("details") or {}
    lines = [str(x) for x in ((d.get("read_back") or {}).get("lines") or [])]
    if e.get("code") != ERR.APPROVAL_REQUIRED or not d.get("read_back_id") or not lines:
        return _refused(q)
    await _keep(ctx.account, **{CANCEL: {"booking_act": b["act_id"], "item_ref": hold["item_ref"], "key": key,
                                         "read_back_id": d["read_back_id"]}})
    return {"status": "cancel_quote", "open": b["manage_url"],
            "say": " ".join(lines) + " " + W["cancel_tap"].format(url=b["manage_url"])}


async def _cancel_of(**match: str):
    """→ (account, its kept cancel) whose field equals the event's id — the one lookup for a cancel's events."""
    from agapi import s2_memory as M
    for account, door in await M.accounts_with(KIND):
        c = (door or {}).get(CANCEL) or {}
        if c and all(v and c.get(k) == v for k, v in match.items()):
            return account, c
    return None, None


async def _cancel_answer(account: str, c: dict) -> Dict[str, Any]:
    """THE cancel act's answer: trip.cancel again with ITS key and approval — the same act answered (AgAPI: the operation's own output,
    {act_id, outcome, refund}); in flight while the seat works (idempotency_in_flight)."""
    return await _send(account, OP.TRIP_CANCEL, {"act_id": c["booking_act"]}, key=c["key"], approval=c["approval_id"])


async def _tell_cancel(account: str, c: dict, say: str, what: str) -> None:
    from booking_signer import channel as CH
    from agapi import s2_memory as M
    await CH.tell(account, say, news_key=f"cancel:{c['booking_act']}", owed=f"{what}:{c['booking_act']}")   # its own outbound, once
    await M.note_pending(account, [{"tool": "cancel_stay", "ok": True, "status": what}], say)


async def cancel_tapped(event: dict, target: Optional[str] = None) -> Dict[str, Any]:
    """approval.given for the read-back this door quoted: the guest tapped "cancel" on their manage link. → trip.cancel with that
    Approval (the SAME key as the quote: one act), then "Cancelling now"; AgAPI's refusal → the booking stands, said."""
    d = (event or {}).get("data") or {}
    account, c = await _cancel_of(read_back_id=str(d.get("read_back_id") or ""))
    if not account:
        return {"told": False, "why": "not_a_cancel"}
    if not await _same_host(account, target):
        log.warning("[stay_door] approval.given signed by %s, but this stay was made on another AgAPI: ignored", target)
        return {"told": False, "why": "other_host"}
    if c.get("approval_id"):
        return {"told": False, "why": "already_told"}
    c = {**c, "approval_id": str(d.get("approval_id") or "")}
    await _keep(account, **{CANCEL: c})   # claimed BEFORE it is sent: a second delivery sends nothing
    r = await _cancel_answer(account, c)
    e = KC.refusal(r)
    act = (r.get("result") or {}).get("act_id") if r.get("ok") else (e.get("details") or {}).get("act_id")
    if r.get("ok") or e.get("code") in (ERR.OUTCOME_UNKNOWN, ERR.IDEMPOTENCY_IN_FLIGHT):
        await _keep(account, **{CANCEL: {**c, **({"cancel_act": act} if act else {})}})
        await _tell_cancel(account, c, W["cancelling"], "cancelling")
        return {"told": True, "kind": "cancelling"}
    log.warning("[stay_door] trip.cancel with the tap refused %s (%s): the booking stands", e.get("code"), e.get("rule"))
    await _keep(account, **{CANCEL: {**c, "told": "refused"}})
    await _tell_cancel(account, c, W["cancel_failed"], "cancel_end")
    return {"told": True, "kind": "refused"}


async def cancel_ended(event: dict, target: Optional[str] = None) -> Dict[str, Any]:
    """act.cancelled (the BOOKING's act: AgAPI's _cancelled) or act.failed (the CANCEL's own act) — keyed on the act, since a cancel has
    no read_back_id. The truth is the cancel act's own answer (_cancel_answer); told once (the record keeps what it told)."""
    d = (event or {}).get("data") or {}
    act = str(d.get("act_id") or "")
    account, c = await (_cancel_of(booking_act=act) if event.get("event") == "act.cancelled" else _cancel_of(cancel_act=act))
    if not account or not c.get("approval_id"):
        return {"told": False, "why": "not_a_cancel"}
    if not await _same_host(account, target):
        log.warning("[stay_door] %s signed by %s, but this stay was made on another AgAPI: ignored", event.get("event"), target)
        return {"told": False, "why": "other_host"}
    if c.get("told"):
        return {"told": False, "why": "already_told"}
    r = await _cancel_answer(account, c)
    if not r.get("ok"):
        e = KC.refusal(r)
        log.warning("[stay_door] a cancel ended but its answer is %s (%s): not told yet", e.get("code"), e.get("rule"))
        raise NotYet(e.get("code") or "refused")
    res = r.get("result") or {}
    kind = str((res.get("outcome") or {}).get("kind") or "")
    if kind not in ("CONFIRMED", "FAILED", "REFUSED", "UNREACHABLE"):
        return {"told": False, "why": "not_settled", "kind": kind}
    await _keep(account, **{CANCEL: {**c, "told": kind}})   # claimed BEFORE it is said
    await _tell_cancel(account, c, _cancel_said(res.get("outcome") or {}, res.get("refund")), "cancel_end")
    return {"told": True, "kind": kind}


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
           "book: only this call knows how the hold stands now. Say its `say` word for word.",
           {"rate": {"type": "integer", "minimum": 1}}, ["rate"], _OUT, ["not_built", "refused"], austen=True, surfaces=SURFACES),
        _t("stay_pay_link", "Pacioli", stay_pay_link, "Their yes to the held stay's read-back: sends the one page to pay and book it (a "
           "link, never a price). Say its `say`.", {}, [], _OUT, ["not_built"], surfaces=SURFACES),
        _t("stay_status", "Magellan", stay_status, "How their stay booking stands (booked, being confirmed, or not booked). Say its `say`.",
           {}, [], _OUT, ["not_built"], surfaces=SURFACES),
        _t("cancel_stay", "Austen", cancel_stay, "They want to cancel their booked stay: says where its cancellation stands, or what the "
           "hotel's terms allow. Say its `say` word for word.", {}, [], _OUT, ["not_built"], austen=True, surfaces=SURFACES),
    ]


__all__ = ["check_stay", "hold_stay", "stay_pay_link", "stay_status", "cancel_stay", "tools", "hotel_of", "outcome_say", "picked",
           "restore", "watch", "to_pick", "job_finished", "JOB_EVENT", "live", "expired", "recheck_args", "rates_of", "read_back_of", "stands", "WAIT", "KIND", "SENT", "EVENTS", "landed", "NotYet"]
