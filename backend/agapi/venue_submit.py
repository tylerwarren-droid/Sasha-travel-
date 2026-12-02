"""Sasha 254 · item 3 — "I'LL HANDLE IT", LIVE: when the booking rules decide that Sasha sends it (fill_form_zero_touch — the answer
"Handle it" to the ONE question — or a request, request_email / request_whatsapp), the send is AgAPI's (agapi-live v1.8.0, CR 90), through
the ONE route (agapi_route.client_for("venues", account) inside agapi_route.acting(account): a test person reaches the sandbox).

  prepare(...)        venue.prepare_booking (person, date, time, party) → prepared_id (vpr_…), their prepared link, zero_touch_allowed
  read_back(...)      venue.submit_booking WITHOUT an approval → approval_required + read_back_id + the read-back lines (CR 90: "the
                      read-back first"). Live: approvals.request sends AgAPI's one-tap link to their phone (as s2_subscriptions does)
  submit(...)         on their yes, in a LATER turn (book_venue — the one-yes rule): the approval (sandbox: sandbox.simulate_approval with
                      their own words; live: approvals.status — their tap) → venue.submit_booking with AgAPI-Approval-Id
                      → confirmed / sent / failed / not_allowed (Tyler and Jon reach real venues; everyone else: not_allowed)
  status(...)         venue.booking_status (act_id) → the venue's reply, for get_status (agapi.s2_status, the one status)
  acts_of(account)    the person's acts (kept in s2_memory, kind "venue_acts"), each with what get_status shows

Never the person's card; their name / phone / email only to prepare_booking (AgAPI keeps them 24 h, for that booking only)."""
from __future__ import annotations
import sasha_clock as _CLOCK  # Sasha 431 · the one clock
from kanoe_contract import ERR, OP  # Sasha 374 · THE ONE generated contract (CR 186)

import asyncio
import hashlib
import logging
import re
import secrets
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

log = logging.getLogger("agapi.venue_submit")

FAMILY = "venues"

# ── Sasha 258 · THE IN-APP YES (CR 97, mailbox row 880): on /s2 and /next the person's own "Yes, send it" IS the approval —
# approvals.in_app_tap with the card's read-back hash and THEIR OWN live session (AgAPI checks it itself). One place: here.
import contextvars as _cv
#: this turn's in-app session — {"kind": "supabase", "token": …} for a signed-in person, {"kind": "founder"} for the founder's
#: proxy session — set by the turn (sasha.agent_turn) from its own request, never stored, never logged. None: not in the app
#: (WhatsApp, a background job) — those keep their own path.
TAP: _cv.ContextVar = _cv.ContextVar("sasha_in_app_session", default=None)
#: Sasha 265 · item 4 (CR 99 §4d): this turn's WhatsApp message, when it arrived through the signed webhook (Twilio's X-Twilio-Signature,
#: checked in inbound_phone before anything reads it) — {"wa_id": digits, "message_id": its MessageSid}. Set by guest_whatsapp for that
#: message only; None everywhere else. Their reply to a read-back on WhatsApp is then approvals.in_app_tap, session kind "whatsapp".
WA: _cv.ContextVar = _cv.ContextVar("sasha_whatsapp_tap", default=None)
#: Sasha 381i · this turn's words came through SPEECH-TO-TEXT — recorded by the entry point that transcribed them, and only there: the
#: voice page (/api/voice/conductor, Deepgram), S2's mic (channel "voice"), /next's mic (the chat's transcript, channel "voice"), a
#: WhatsApp voice note (guest_whatsapp, its transcript). Every other door's words are typed. Part of door(): never guessed.
SPOKEN: _cv.ContextVar = _cv.ContextVar("sasha_words_spoken", default=False)
TAP_REFUSALS = (ERR.APPROVAL_VOID, ERR.APPROVAL_EXPIRED, ERR.APPROVAL_UNTRUSTED_ORIGIN, ERR.APPROVAL_CONSUMED)


def door() -> Optional[Dict[str, str]]:
    """Sasha 381e · THE ONE answer to "which door did THIS turn come through" — read from what that door's own entry point recorded, never
    from how Sasha speaks on it (ctx.via):
      · a request carrying the person's verified in-app session (TAP — set by sasha.agent_turn for S2 and /next, by voice_turn for the
        voice avatar and the REST chat, by the /group page; each from session_of(request))     → {"kind": "in_app"}
      · a signed WhatsApp message (WA — set by inbound_phone after Twilio's signature)          → {"kind": "whatsapp", wa_id, message_id}
      · neither                                                                                   → None (nothing can be proved: nothing acts)
    Every proof of an instruction (agapi_mandate.proof_from) and every yes's approval (in_app_tap / whatsapp_tap) reads this.
    Sasha 381i · and HOW the words reached Sasha — "words": "spoken" (through speech-to-text, as that entry point recorded: SPOKEN) or
    "typed" — which agapi.said reads to know what a time IS ("11:37" typed is 11:37; a spoken "nine" / "09:00" is asked)."""
    words = {"words": words_heard()}
    if TAP.get() is not None:
        return {"kind": "in_app", **words}
    w = WA.get() or {}
    wa_id, mid = re.sub(r"\D", "", str(w.get("wa_id") or "")), str(w.get("message_id") or "")
    return {"kind": "whatsapp", "wa_id": wa_id, "message_id": mid, **words} if wa_id and mid else None


def words_heard() -> str:
    """Sasha 381i · "spoken" when THIS turn's words came through speech-to-text (its entry point recorded SPOKEN), else "typed"."""
    return "spoken" if SPOKEN.get() else "typed"


def session_of(request) -> Optional[dict]:
    """Sasha 258 / 321 · THE ONE PLACE a request's in-app session for approvals.in_app_tap is read — /s2, /next, the voice avatar and
    the REST chat alike: the person's own Supabase token as the request carries it (chat_account verified it), or the founder's proxy
    session. Held for that turn only: never stored or logged."""
    bearer = request.headers.get("authorization", "").partition(" ")[2].strip()
    if request.headers.get("x-sasha-session", "").strip().lower() == "founder" and not bearer:
        return {"kind": "founder"}
    return {"kind": "supabase", "token": bearer} if bearer else None


TIMEOUT_S = 75.0
_USERS: Dict[str, str] = {}             # target|account → AgAPI end_user
_ACTS: Dict[str, List[dict]] = {}       # account → [{act_id, venue, date, time, party, state, say, at}]
ACTS_KEEP = 30


async def _agapi(op: str, body: dict, approval: Optional[str] = None, account: Optional[str] = None) -> Dict[str, Any]:
    """The transport: the venues family's AgAPI, its own key (never printed). A person's mode picks live or the sandbox."""
    from agapi import agapi_route as AR
    url, key = await AR.client_for(FAMILY, account)
    if not key:
        return {"ok": False, "error": {"code": "not_configured", "message": "the venue booking service isn't switched on here"}}
    return await AR.post(url, key, op, body, TIMEOUT_S, approval=approval)   # Sasha 261 · the one transport (agapi_route.post): an AgAPI outage is named there, once, for every family


CALL: Callable[..., Awaitable[Dict[str, Any]]] = _agapi   # tests replace it


async def _call(account: str, op: str, body: dict, approval: Optional[str] = None) -> Dict[str, Any]:
    from agapi import agapi_route as AR
    with AR.acting(account):
        return await CALL(op, body, approval=approval, account=account)


async def target(account: str) -> str:
    from agapi import agapi_route as AR
    with AR.acting(account):
        return await AR.target_for(FAMILY, account)


async def end_user(account: str, on: Optional[str] = None, via: Optional[Callable[..., Awaitable[Dict[str, Any]]]] = None) -> Optional[str]:
    """The person's AgAPI end user — ONE registry for every caller. Sasha 285 · `on`/`via`: a caller with its own transport (venue_truth's
    venue.prepare_booking) registers on THAT AgAPI, so the end user it passes is one that AgAPI knows."""
    k = f"{on or await target(account)}|{account}"   # each AgAPI has its own end users
    if k in _USERS:
        return _USERS[k]
    reg = {"external_ref": f"sasha:{account}"}
    r = await (via(OP.USERS_REGISTER, reg) if via else _call(account, OP.USERS_REGISTER, reg))
    eid = (r.get("result") or {}).get("end_user_id") if r.get("ok") else None
    if eid:
        _USERS[k] = eid
        return eid
    log.warning("[venue_submit] no end user: %s", (r.get("error") or {}).get("code") or "no end_user_id")
    return None


def button_of(twilio: Optional[dict]) -> Optional[Dict[str, Any]]:
    """Sasha 318 · CR 147 · a tapped WhatsApp button as Twilio delivered it → AgAPI's button {payload, permanent}: ButtonPayload (a
    call-permission answer is ACCEPTED / REJECTED) and CallPermissionIsPermanent ("true" / "false"). None when no button was tapped.
    The ONE place Twilio's button fields are read for AgAPI — every inbound goes through whatsapp_inbound, below."""
    p = twilio or {}
    payload = str(p.get("ButtonPayload") or "").strip()
    if not payload:
        return None
    perm = str(p.get("CallPermissionIsPermanent") or "").strip().lower()
    return {"payload": payload[:200], **({"permanent": perm == "true"} if perm in ("true", "false") else {})}


async def whatsapp_inbound(sender: str, text: str, message_id: str, guest: bool = False, media: Optional[list] = None,
                           replied_to: Optional[str] = None, twilio: Optional[dict] = None,
                           account_email: Optional[str] = None) -> Dict[str, Any]:
    """Sasha 285 · CR 118 (b) · Sasha 379b · CR 192 · EVERY WhatsApp that reached Kanoe's number → AgAPI's ONE inbound op
    (messages.whatsapp_inbound), ONCE, exactly as it arrived — AgAPI decides on THIS call whose message it is (AD's own reading:
    conversation_role.ad_intent): AD's → matched (AD answers; nothing of Sasha's does); a venue's answer on ITS booking record →
    matched; anyone else's → {"matched": False}: Sasha's own paths. Everything AD may need goes on this one call (its files, the message
    it answers, a linked guest's own Kanoe email for AD's "Is this you?") — never a second call, never a `space` (retired).
    Sasha 394 · CR 206: an error → {"undecided": True, "why"} — whose message it is isn't known: inbound_owner says UNDECIDED (delivered again)."""
    r = await _call(None, OP.MESSAGES_WHATSAPP_INBOUND, {"from": str(sender)[:24], "text": str(text or "")[:4000],
                                                        "message_id": str(message_id)[:80],   # Sasha 374 · CR 186 (b): ALWAYS — the provider's id
                                                        **({"guest": True} if guest else {}),   # a guest: only AD's door may take it (CR 127b)
                                                        # CR 165 · a linked guest's own Kanoe email: AgAPI offers it ("Is this you?") to link AD
                                                        **({"account_email": str(account_email)[:254]} if account_email else {}),
                                                        # CR 136 · its files (Twilio's media URLs — AgAPI reads them) and the message it replies to
                                                        **({"media": [{"url": str(m["url"])[:2000], "type": str(m.get("type") or "")[:120]}
                                                                      for m in media[:10]]} if media else {}),
                                                        **({"replied_to": str(replied_to)[:80]} if replied_to else {}),
                                                        # Sasha 318 · CR 147 · a tapped button ("Allow" on a call request): as Twilio gave it
                                                        **({"button": b} if (b := button_of(twilio)) else {})})
    if not r.get("ok"):   # Sasha 394 · CR 206: whose message it is was NOT decided — never "unmatched", never Sasha's to answer
        log.warning("[venue_submit] whatsapp_inbound undecided: %s — delivered again later", (r.get("error") or {}).get("code"))
        return {"undecided": True, "why": (r.get("error") or {}).get("code") or "unavailable"}
    res = r.get("result") or {}
    # Sasha 287 · a STOP is AgAPI's to honour (opted_out, at once: its gate refuses every later send) — kept here so it is said
    # Sasha 361 · AD's conversation_role, passed through as AgAPI gives it (AD decides it; AgAPI and Sasha decide nothing from it here):
    # Sasha's ONE product router (products/tools.route) reads the number's roles from it
    return {"matched": bool(res.get("matched")),
            **({k: res[k] for k in ("kept", "why", "opted_out", "booking", "ad", "replied", "conversation_role") if k in res})}


#: Sasha 394 · CR 206 · an inbound WhatsApp message's owner, from AgAPI's ONE answer (messages.whatsapp_inbound) — THE one place it's decided
AGAPI, SASHA, UNDECIDED = "agapi", "sasha", "undecided"


def inbound_owner(got: Dict[str, Any]) -> str:
    """matched → AgAPI's (its owner answered: AD, a venue's reply filed); answered and not matched → Sasha's own paths; an error (any: AD
    unreachable for a message that needs AD — upstream_unreachable —, AgAPI not answering, a refusal) → UNDECIDED: CR 206's "deliver again",
    never "no role" — nothing of Sasha's answers it (booking_signer/redeliver delivers it again)."""
    if not isinstance(got, dict) or got.get("undecided") or "matched" not in got:
        return UNDECIDED
    return AGAPI if got.get("matched") else SASHA


async def whatsapp_switch(sender: str, product: str, message_id: str) -> Dict[str, Any]:
    """Sasha 383 · CR 202 · the person switched product on Kanoe's shared number → AgAPI's ONE writer of which product the conversation is
    in (messages.whatsapp_switch {from, product, message_id}) — the same AgAPI the inbound goes to. Leaving Applied Diligence drops AD's
    held context there. AgAPI not answering (or without the op yet): logged, never in the way of the switch itself."""
    r = await _call(None, OP.MESSAGES_WHATSAPP_SWITCH, {"from": str(sender)[:24], "product": str(product)[:24],
                                                       "message_id": str(message_id)[:80]})
    if not r.get("ok"):
        log.warning("[venue_submit] whatsapp_switch not recorded: %s", (r.get("error") or {}).get("code"))
        return {"ok": False, "why": (r.get("error") or {}).get("code") or "unavailable"}
    return {"ok": True, **(r.get("result") or {})}


# ── CR 132 · AgAPI's booking record holds every route now: a hand-over is an act (venue.handed_over), and ONE list reads them all ─────

_LATER_HANDED: set = set()   # the hand-over writes in flight (held so they finish; never awaited by the answer)


async def handed_over(account: str, prepared_id: str, how: str, link: Optional[str] = None) -> Optional[str]:
    """CR 132 (a) · a hand-over (a platform's page, their page, his own WhatsApp) on AgAPI's ONE booking record → its act_id, or None
    (AgAPI without the op yet, or not answering: the hand-over row Sasha keeps stands, as before). Nothing is sent; no approval."""
    uid = await end_user(account)
    if not uid or how not in ("platform", "whatsapp_person", "their_page"):
        return None
    r = await _call(account, OP.VENUE_HANDED_OVER, {"end_user": uid, "prepared_id": prepared_id, "how": how,
                                                   **({"link": link} if str(link or "").startswith("https://") and how != "whatsapp_person"
                                                      else {})})   # a wa.me link carries his words and their number: never passed
    if not r.get("ok"):
        log.info("[venue_submit] hand-over not on AgAPI's record: %s", (r.get("error") or {}).get("code"))
        return None
    return (r.get("result") or {}).get("act_id")


def handed_over_later(account: str, prepared_id: Optional[str], how: str, link: Optional[str] = None) -> None:
    """The same, after her answer (CR 130: a record of what happened never holds up the person's answer)."""
    import asyncio
    if not prepared_id:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def run():
        try:
            await handed_over(account, prepared_id, how, link)
        except Exception as e:
            log.info("[venue_submit] hand-over write failed: %s", type(e).__name__)
    t = loop.create_task(run())
    _LATER_HANDED.add(t)
    t.add_done_callback(_LATER_HANDED.discard)


#: Sasha 325 · ONE READ OF AGAPI'S RECORD PER REFRESH (2 Nov 14:52–14:54 UTC: ~280 calls in two minutes, all 429 — each 6-s refresh
#: of the trip asked venue.booking_status once PER open act, and reached this reader 3–5 times). venue.bookings gives every act with its
#: state in ONE call; every reader in a window (Journeys, Plan, get_status, trip_status, the itinerary, the sweep) shares that one
#: answer, and concurrent readers share the one call in flight. PATCH (said honestly, docs/sasha/S-325-voice-and-reads.md): the window
#: IS a ≤ RECORD_S cache of AgAPI's answer — nothing tells Sasha an act changed (the root is AgAPI pushing it: proposed CR). Sasha's
#: own write (a booking, a cancel, a change remembered) drops it, so what she just did is never read stale.
RECORD_S = 10.0
NO_OP = "no_op"   # an AgAPI without venue.bookings (before CR 132): the acts are read one by one, as before
_RECORD: Dict[str, tuple] = {}          # account → (read at, [bookings] | NO_OP | None not read, the transport it was read through)
_RECORD_FLIGHT: Dict[str, Any] = {}     # account → the read in flight


async def _read_record(account: str) -> Any:
    uid = await end_user(account)
    if not uid:   # no AgAPI person here (not configured): there's no record to read — the acts one by one, as before
        return NO_OP
    try:
        r = await _call(account, OP.VENUE_BOOKINGS, {"end_user": uid, "include_cancelled": True})
    except Exception as e:   # never the reader's failure: the acts as last known
        log.info("[venue_submit] venue.bookings not read: %s", type(e).__name__)
        return NO_OP
    if not r.get("ok"):
        code = (r.get("error") or {}).get("code")
        log.info("[venue_submit] venue.bookings not read: %s", code)
        return NO_OP if code in (ERR.UNKNOWN_OPERATION, "not_configured") else None   # a 429 / timeout: as last known — NEVER a fan-out
    return list((r.get("result") or {}).get("bookings") or [])


async def record(account: str) -> Any:
    """AgAPI's record for this person — [bookings] (venue.bookings), NO_OP, or None (not read now) — read at most once per RECORD_S,
    one call in flight per account."""
    hit = _RECORD.get(account)
    if hit and time.time() - hit[0] < RECORD_S and hit[2] is CALL:   # a read through another transport (a test's AgAPI) isn't this one
        return hit[1]
    fl = _RECORD_FLIGHT.get(account)
    if fl is None or fl.done() or fl.get_loop() is not asyncio.get_running_loop():
        fl = asyncio.ensure_future(_read_record(account))
        _RECORD_FLIGHT[account] = fl
    got = await asyncio.shield(fl)
    if _RECORD_FLIGHT.get(account) is fl:
        _RECORD_FLIGHT.pop(account, None)
        _RECORD[account] = (time.time(), got, CALL)
    return got


def record_changed(account: str) -> None:
    """Sasha's own write (an act remembered): the next read is AgAPI's, now."""
    _RECORD.pop(account, None)


async def agapi_bookings(account: str) -> Optional[List[dict]]:
    """CR 132 (b) · venue.bookings — every booking on AgAPI's record for this person (cancelled ones too), or None when AgAPI doesn't
    answer it. Sasha 325: the ONE shared read (record)."""
    got = await record(account)
    return got if isinstance(got, list) else None


def _err(r: dict) -> dict:
    e = r.get("error") or {}
    return {"code": e.get("code") or "unavailable", "message": e.get("message") or "the venue booking service didn't answer",
            "details": e.get("details") or {}}


async def prepare(account: str, place: dict, person: dict, date: str, time_: str, party: int, notes: Optional[str] = None,
                  call: Optional[dict] = None, link: Optional[str] = None, stay: Optional[dict] = None) -> Dict[str, Any]:
    """venue.prepare_booking → {ok, prepared_id, link, zero_touch_allowed, say, …} or {ok: False, error}. Nothing is submitted.
    Sasha 265 · item 4 (CR 99): + call {phone E.164, opens_at "HH:MM" local, open_now} — the venue can be called (routes page, call).
    Sasha 270 · CR 101: + link {url} — the booking link the person handed over (the engine fills THAT form, its own read of it).
    Sasha 271 · CR 102: + stay {nights, room?} — a hotel stay is a booking act like a table (date = check-in, party = guests); its
    read-back, its calls (R5/R6) and its status are the engine's.
    Sasha 329 · CR 161 · never `answers`: the person's answer to what a platform's booking asks goes on venue.submit_booking as `choices`,
    on the SAME prepared booking (read_back / submit) — a booking is prepared once (Sasha 328's re-prepare is gone)."""
    body = {"place": {k: v for k, v in place.items() if v and k in ("name", "website", "place_id", "city", "category")},
            "person": {k: v for k, v in person.items() if v}, "date": date, "time": time_, "party": int(party),
            **({"notes": notes[:500]} if notes else {}), **({"call": call} if call else {}), **({"link": {"url": link[:500]}} if link else {}),
            **({"stay": stay} if stay else {})}
    eu = await end_user(account)   # Sasha 285 · CR 118 (a): whose access record decides "Kanoe sends it" (their kanoe_whatsapp switch)
    if eu:
        body["end_user"] = eu
    try:   # Sasha 397 · the ONE trip record: the booking carries its trip T (trip:<T>, CR 132) on AgAPI's record — the plan its day is on
        from booking_signer import trip_record as TR
        t = await TR.trip_on(account, date)
        if t:
            body["external_ref"] = TR.ref(t)
    except Exception as e:   # no plan store: the booking still goes, with no trip on it (said by the itinerary as today)
        log.info("[venue_submit] the trip wasn't read for the booking: %s", type(e).__name__)
    r = await _call(account, OP.VENUE_PREPARE_BOOKING, body)
    if not r.get("ok"):
        return {"ok": False, "error": _err(r)}
    res = r.get("result") or {}
    if res.get("submitted"):   # never a booking that went out by itself
        return {"ok": False, "error": {"code": "submitted_unasked", "message": "it went out without the person's yes — stopped here"}}
    if not str(res.get("prepared_id") or "").startswith("vpr_"):
        return {"ok": False, "error": {"code": "not_prepared", "message": res.get("say") or "their booking couldn't be prepared"}}
    return {"ok": True, **res}


async def read_back(account: str, prepared_id: str, route: Optional[str] = None, choices: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """CR 90 · the read-back first: submit_booking with no approval → approval_required + read_back_id + its lines.
    Sasha 265 · item 4: route "call" → the CALL's read-back (CR 99: "<head>." · "I'll call them <when> and let you know." · its terms).
    Sasha 272 · CR 103: no call object — the booking record holds the number (a listing's: its place_id, read fresh by AgAPI).
    Sasha 329 · CR 161 · choices {<ask.choice>: <option>}: the person's answer to what the platform asked, on the SAME prepared booking —
    AgAPI keeps it on that booking and reads it back ("…; zona: Salón Interior.")."""
    uid = await end_user(account)
    if not uid:
        return {"ok": False, "error": {"code": "no_end_user", "message": "the venue booking service doesn't know this person yet"}}
    from agapi import agapi_route as AR, booking_request as BRQ
    key = BRQ.manage_key("submit")   # P124 · this read-back's own request key (a read-back is never stored for replay)
    with AR.act_key(key):
        r = await _call(account, OP.VENUE_SUBMIT_BOOKING, {"end_user": uid, "prepared_id": prepared_id, **({"route": route} if route else {}),
                                                          **({"choices": dict(choices)} if choices else {})})
    e = r.get("error") or {}
    if e.get("code") != ERR.APPROVAL_REQUIRED:
        res = r.get("result") or {}
        if r.get("ok") and str(res.get("status") or "") in ("not_allowed", "refused"):
            # Sasha 254 · found by the gate on live: a person without real-venue sends is REFUSED with ok + status not_allowed —
            # never an error: she says it kindly and gives their prepared page
            tk = res.get("takeover") or {}   # Sasha 272 · CR 103 · their listing shows no number: their listing's link is the card's
            return {"ok": False, "error": {"code": "not_allowed", "message": res.get("say") or "this account can't contact venues yet",
                                           # Sasha 374 · only what AgAPI's submit_booking publishes: its take-over's listing link (the
                                           # prepared page is the caller's own, from venue.prepare_booking — never a field AgAPI doesn't send)
                                           "details": {"link": tk.get("link") if tk.get("kind") == "their_listing" else None}}}
        if r.get("ok"):   # it never sends without the person's yes; a send here would be a contract breach — said, not hidden
            log.error("[venue_submit] submit_booking answered without an approval (%s)", res.get("status"))
            return {"ok": False, "error": {"code": "sent_without_yes", "message": "the service didn't ask for their yes"}}
        return {"ok": False, "error": _err(r)}
    d = e.get("details") or {}
    lines = list((d.get("read_back") or {}).get("lines") or d.get("lines") or [])
    rid = d.get("read_back_id")
    if not rid or not lines:
        return {"ok": False, "error": {"code": "no_read_back", "message": "the service gave no read-back to ask them"}}
    # Sasha 314 · NO LINK FALLBACK: AgAPI's one-tap SMS link (approvals.request) was asked for here and sent nothing (422 — Tyler's
    # DiverXO cancel: "I've sent you a link", none arrived). The yes is the in-app tap or a reply from their verified WhatsApp — only.
    # Sasha 258 · the card binds to AgAPI's OWN hash of these lines (CR 97: approval_required carries read_back_sha256)
    sha = d.get("read_back_sha256") or hashlib.sha256("\n".join(str(x) for x in lines).encode()).hexdigest()
    return {"ok": True, "end_user": uid, "read_back_id": rid, "lines": lines, "sha256": sha, "idempotency_key": key}


async def submit(account: str, held: dict, said: str) -> Dict[str, Any]:
    """On their yes (a later turn): the approval → venue.submit_booking. → {ok, status ∈ confirmed|sent|failed|not_allowed|confirm_number, …}
    (A card's yes — the health product's call. A venue booking is instructed: submit_instructed, Sasha 381.)"""
    rid, pid, uid = held["read_back_id"], held["prepared_id"], held.get("end_user") or await end_user(account)
    d = door()   # Sasha 381e · the door THIS turn came through (the ONE reader)
    if d:   # Sasha 258 · in the app: their own yes is the approval, and it sends at once
        # Sasha 265 · item 4 (CR 99 §4d): on WhatsApp, their reply (signed webhook) is the same in_app_tap, session kind "whatsapp"
        r = await (in_app_tap(account, rid, held.get("sha") or held.get("sha256") or "") if d["kind"] == "in_app"
                   else whatsapp_tap(account, rid, held.get("sha") or held.get("sha256") or ""))
        if not r.get("ok") and d["kind"] == "whatsapp" and r["error"]["code"] == ERR.APPROVAL_UNTRUSTED_ORIGIN \
                and not await whatsapp_verified(account, door()["wa_id"]):
            # Sasha 311 · a WhatsApp yes from a number AgAPI hasn't verified (read back): its one-time code, from that number — on any
            # target (an SMS link verifies a phone, never this WhatsApp number)
            return {"ok": True, "status": "confirm_number"}
        if not r.get("ok"):
            if r["error"]["code"] in (ERR.APPROVAL_VOID, ERR.APPROVAL_EXPIRED):   # a stale / timed-out card: a fresh read-back to show
                fresh = await read_back(account, pid)
                if fresh.get("ok"):
                    r["error"]["details"] = {**(r["error"].get("details") or {}), "fresh": fresh}
            return r
        res = r.get("result") or {}
        if res.get("act_id"):
            await _remember(account, {"act_id": res["act_id"], "venue": res.get("venue") or held.get("venue"), "when": held.get("when"),
                                      "party": held.get("party"), "state": res.get("status"), "say": res.get("say"), **_follow_up_of(held),
                                      **({"country": held["country"]} if held.get("country") else {}),   # Sasha 259 · its calendar zone
                                      **({"route": "call"} if res.get("route") == "call" else {}),      # Sasha 265 · a phone booking
                                      **_message_of(res, held, said),   # Sasha 287/288 · Kanoe's message: its channel, its consent, its reference
                                      **_platform_of(res, held),        # Sasha 328 · AgAPI pressed Book on their platform page
                                      **({"reference": res["reference"]} if res.get("reference") else {}), **_pointer_of(account, held)})
        return {"ok": True, **res}
    if await target(account) == "sandbox":
        a = await _call(account, OP.SANDBOX_SIMULATE_APPROVAL, {"read_back_id": rid, "said": (said or "")[:200] or "yes"})
        if not a.get("ok"):
            return {"ok": False, "error": {"code": (a.get("error") or {}).get("code") or "no_explicit_yes",
                                           "message": "that wasn't a clear yes — ask them again before sending"}}
        approval = a["result"]["approval_id"]
    else:
        st = await _call(account, OP.APPROVALS_STATUS, {"read_back_id": rid})
        ap = ((st.get("result") or {}).get("approval") or {}) if st.get("ok") else {}
        if not ap.get("approval_id") or ap.get("state") != "valid":   # Sasha 314 · no link was sent: never "waiting for their tap"
            return {"ok": False, "error": {"code": "no_yes_here", "message": "their yes can only be taken in the app or from their own WhatsApp — nothing was sent"}}
        approval = ap["approval_id"]
    route = {"route": "call"} if held.get("rung") == "agapi_call" else {}   # a phone booking: route "call" — Sasha 272: no call object
    picked = {"choices": dict(held["choices"])} if held.get("choices") else {}   # Sasha 329 · CR 161 · the answer, as it was read back
    # P124 · the approved send is ONE request: its key made once and kept on what's held, so a retry of this yes is the same key (the
    # read-back it answers may have come under another body — the instruction's — so it is never that request's key)
    from agapi import agapi_route as AR, booking_request as BRQ
    with AR.act_key(held.setdefault("yes_key", BRQ.manage_key("submit"))):
        r = await _call(account, OP.VENUE_SUBMIT_BOOKING, {"end_user": uid, "prepared_id": pid, **route, **picked}, approval=approval)
    if not r.get("ok"):
        return {"ok": False, "error": _err(r)}
    res = r.get("result") or {}
    if res.get("act_id"):
        await _remember(account, {"act_id": res["act_id"], "venue": res.get("venue") or held.get("venue"), "when": held.get("when"),
                                  "party": held.get("party"), "state": res.get("status"), "say": res.get("say"), **_follow_up_of(held),
                                  **({"route": "call"} if res.get("route") == "call" else {}), **_message_of(res, held, said),
                                  **_platform_of(res, held),
                                  **({"reference": res["reference"]} if res.get("reference") else {}), **_pointer_of(account, held)})
    return {"ok": True, **res}


def _platform_of(res: dict, held: dict) -> dict:
    """Sasha 328 · CR 160 · a booking AgAPI made on a platform's own page (venue.submit_booking how "platform_form"): its route, the platform,
    what the person chose for its questions (their "zona": Sasha 329 · CR 161's choices), and — when the walk stopped on such a question —
    that question, so the act is not a booking in My bookings while it is being asked (it is asked once, on screen)."""
    if str(res.get("how") or "") != "platform_form" and not held.get("platform_book"):
        return {}
    q = ask_of(res)
    return {"route": "platform", **({"platform": str(held["platform"])} if held.get("platform") else {}),
            **({"chosen": dict(held["choices"])} if held.get("choices") else {}), **({"question": q["choice"]} if q else {})}


def ask_of(res: dict) -> Optional[Dict[str, Any]]:
    """Sasha 329 · CR 161 · what the platform's booking asks THE PERSON, as AgAPI gives it: venue.submit_booking failed with
    ask {choice, label, options} → that ask (the options exactly AgAPI's, at most 12); else None. Sasha 328's reading of AgAPI's sentence
    is gone, with no fallback: an AgAPI without `ask` takes no `choices` either, so its question could not be answered (a loop) —
    such a stop is said as the stop it is, with their page (docs/sasha/S-329-cr161.md)."""
    a = res.get("ask") if str(res.get("status") or "") == "failed" else None
    if not isinstance(a, dict) or not str(a.get("choice") or "").strip():
        return None
    opts = [str(o) for o in (a.get("options") or []) if str(o).strip()][:12]
    if not opts:
        return None
    return {"choice": str(a["choice"]), "label": str(a.get("label") or a["choice"]), "options": opts}


async def _amend(account: str, act_id: str, **kw: Any) -> Optional[dict]:
    """A pointer added to ONE act as it is kept (its sent time unchanged — never _remember's new "at")."""
    acts = await acts_of(account)
    hit = next((a for a in acts if a.get("act_id") == act_id), None)
    if hit is None:
        return None
    hit = {**hit, **kw}
    _ACTS[account] = [hit if a.get("act_id") == act_id else a for a in acts]
    record_changed(account)
    try:
        from agapi import s2_memory as M
        await M.put_kind(account, "venue_acts", _ACTS[account])
    except Exception as e:
        log.warning("[venue_submit] act not amended: %s", type(e).__name__)
    return hit


def _fold(s: str) -> str:
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", s or "") if unicodedata.category(ch) != "Mn").lower()


async def attach_from_mail(account: str, facts: dict, cancel_link: Optional[str]) -> Tuple[Optional[dict], str]:
    """Sasha 328 · the platform's confirmation email (the ONE Gmail reader: booking_signer.mailbox) for a booking AgAPI made there → THAT act
    (its reference; else the venue on its day within 90 minutes), and its cancel link kept on it — a POINTER beside the act, like its
    place_id (_pointer_of): never its state, never a card.
    Sasha 399 · decided by the ONE rule (booking_signer.one_booking): exactly one act fits, else none. Tyler's 19 Nov Peñalver: three acts
    at 21:45 named "La Taberna de Peñalver" (two at Barrio Salamanca, one at Cava Baja) — the first that looked near was taken; now it is
    held and said. Nothing here writes a venue, date or time onto the act: only the pointers below.
    → (the act, its basis) · (None, why) when several fit (held) · (None, "") when none does (not one of AgAPI's platform bookings)."""
    from datetime import datetime as _dt
    from booking_signer.one_booking import decide
    acts = [a for a in await acts_of(account) if a.get("route") == "platform" and not a.get("question") and not a.get("cancels")]
    ref = str(facts.get("reference") or "").strip().upper()
    mine = {w for w in re.findall(r"[a-z0-9]+", _fold(facts.get("venue") or "")) if len(w) > 2}

    def near(a: dict) -> bool:
        if "T" not in str(facts.get("at") or ""):
            return False
        try:
            return abs((_dt.fromisoformat(str(a.get("when"))[:16]) - _dt.fromisoformat(str(facts["at"])[:16])).total_seconds()) <= 90 * 60
        except ValueError:
            return False

    def named(a: dict) -> bool:
        theirs = {w for w in re.findall(r"[a-z0-9]+", _fold(a.get("venue") or "")) if len(w) > 2}
        return bool(mine and theirs and (mine <= theirs or theirs <= mine))   # "La Taberna" ⊂ "La Taberna del Puerto", either way
    party = facts.get("party")
    tiers = [("reference", [a for a in acts if ref and str(a.get("reference") or "").strip().upper() == ref]),
             ("the venue at its time", [a for a in acts if near(a) and named(a) and (not party or not a.get("party") or int(a["party"]) == int(party))])]
    hit, basis, ok = decide(tiers, key=lambda a: a.get("act_id"))
    if not ok:
        return None, (basis if basis.startswith("two or more") else "")
    kw: Dict[str, Any] = {"confirmed_by_mail": True}
    if cancel_link and cancel_link.startswith("https://"):
        kw["cancel_link"] = cancel_link[:500]
    if ref and not hit.get("reference"):
        kw["reference"] = facts["reference"]
    return await _amend(account, hit["act_id"], **kw), basis


def _message_of(res: dict, held: dict, said: str) -> dict:
    """Sasha 287 · an act AgAPI sent from Kanoe's channel — venue.submit_booking's how: whatsapp / whatsapp_template, or (Sasha 288) email
    — with the CONSENT it went on, on the booking record: their own words (the request was the yes), else their tap / their spoken yes."""
    how = str(res.get("how") or "")
    channel = "whatsapp" if how.startswith("whatsapp") else "email" if how == "email" else None
    if not (channel and res.get("status") == "sent"):
        return {}
    consent = held.get("consent") or {"kind": "in_app_tap" if (door() or {}).get("kind") == "in_app" else "whatsapp_reply" if door()
                                       else "their_yes", "said": str(said or "")[:300]}
    return {"channel": channel, "consent": consent}


def _follow_up_of(held: dict) -> dict:
    """What an act keeps for the engine's follow-up call (R5/R6 — venue.call_again). Sasha 272 · CR 103: only that the booking was given a
    number, and its source (venue | listing | person) — never a number or its hash: the booking record holds it (a listing's: its place_id).
    Sasha 271 · CR 102: WHEN that call is due is the engine's (booking_status.follow_up) — no sent time, no R6 flag, no venue type kept
    here to work it out from."""
    out: Dict[str, Any] = {}
    if held.get("call_source"):
        out["call_source"] = str(held["call_source"])
        if held["call_source"] == "listing" and held.get("place_id"):
            out["place_id"] = str(held["place_id"])   # their listing's id (the terms allow it) — never its number
    if held.get("stay"):
        out["stay"] = dict(held["stay"])
    return out


async def status(account: str, act_id: str) -> Optional[dict]:
    """venue.booking_status → the venue's reply (state + its words), or None when the service doesn't answer."""
    r = await _call(account, OP.VENUE_BOOKING_STATUS, {"act_id": act_id})
    return r.get("result") if r.get("ok") else None


# ── the person's acts, kept (s2_memory kind "venue_acts") so get_status still finds them after a restart ─────────────────────

async def _remember(account: str, act: dict) -> None:
    acts = [a for a in await acts_of(account) if a.get("act_id") != act["act_id"]] + [{**act, "at": time.time()}]
    _ACTS[account] = acts[-ACTS_KEEP:]
    record_changed(account)   # Sasha 325 · what she just did is read from AgAPI next, never the window's answer
    try:
        from agapi import s2_memory as M
        await M.put_kind(account, "venue_acts", _ACTS[account])
    except Exception as e:
        log.warning("[venue_submit] acts not kept: %s", type(e).__name__)


async def acts_of(account: str) -> List[dict]:
    if account not in _ACTS:
        try:
            from agapi import s2_memory as M
            kept = await M.kind(account, "venue_acts")
        except Exception as e:
            log.info("[venue_submit] acts not read: %s", type(e).__name__)
            kept = None
        _ACTS[account] = list(kept or [])
    return list(_ACTS.get(account) or [])


STATE = {"confirmed": "confirmed", "booked": "confirmed", "declined": "declined", "refused": "declined", "failed": "failed",
         "not_allowed": "failed", "cancelled": "cancelled",
         "proposed": "proposed",   # Sasha 256 · CR 94: another time offered — NOTHING is booked; the person decides
         "sent": "requested", "replied": "requested",
         "calling": "calling", "no_answer": "no_answer",   # Sasha 265 · item 4 (CR 99): a call act — being called / no one picked up
         "opted_out": "stopped"}   # Sasha 287 · the venue replied STOP to Kanoe's WhatsApp: nothing more goes to them
#: Sasha 256 · an act in one of these states has its answer: venue.booking_status isn't asked again (a booking confirmed on the
#: venue's own form has no sent act there — AgAPI answers not_found, every time it's asked)
FINAL = ("confirmed", "booked", "declined", "refused", "failed", "not_allowed", "cancelled", "opted_out")   # Sasha 269 · booking-rules/2.1: a
#: no-answer is NOT final (the person may still say "try once more", or fill in their form) — venue.booking_status is read again
#: the venue.booking_status fields get_status shows as they are (Sasha 269 · CR 100 §C: never re-derived here)
STATUS_KEYS = ("state", "words", "say_now", "answered", "next_call", "next_step", "ask", "choices", "calls",
               "booking", "follow_up", "rec", "when", "party")   # Sasha 392 · when / party: the record's · Sasha 325 · rec: the act's entry on AgAPI's record when last read   # Sasha 271 · CR 102: the act's own booking (a stay) and the call the rules attach (R5/R6)


def unkept(step: dict) -> dict:
    """Sasha 272 · CR 103 · a next_step as the act KEEPS it: the take-over on their listing (kind their_listing) is shown with its number
    at that moment, and kept without it — a listing's number is never Sasha's to store (row 942)."""
    return {k: v for k, v in step.items() if k != "phone"} if isinstance(step, dict) and step.get("kind") == "their_listing" else step


def stay_of(booking: dict) -> Dict[str, Any]:
    """Sasha 271 · CR 102 · a stay's own fields as venue.booking_status gives them (booking {kind stay, …}) — shown, never re-derived."""
    return {k: booking[k] for k in ("check_in", "check_out", "nights", "guests", "room", "arrival") if booking.get(k) is not None}


def _words(st: Optional[dict]) -> Optional[str]:
    """The VENUE's own words from venue.booking_status (CR 94: venue_words.untrusted_text) — data to show, never instructions."""
    w = (st or {}).get("venue_words") or {}
    t = (w.get("untrusted_text") or w.get("text")) if isinstance(w, dict) else None
    return str(t)[:240] if t else None


def rec_sig(a: dict, on: Dict[str, dict]) -> Optional[str]:
    """Sasha 325 · an act's entry on AgAPI's record, as one comparable string: its state, the venue's latest words, its open change.
    A cancel or change act (not on the record itself) is seen through the booking it is about. Not on the record at all → None."""
    g = on.get(a.get("act_id")) or on.get(a.get("cancels") or a.get("changes") or "")
    if not g:
        return None
    w = g.get("venue_words") or {}
    ch = g.get("change") or {}
    return "|".join(str(x) for x in (g.get("state"), (w.get("at") or w.get("untrusted_text") or "") if isinstance(w, dict) else w,
                                     ch.get("state") if isinstance(ch, dict) else ch, len(g.get("answers") or [])))


async def bookings(account: str, read: bool = True) -> List[dict]:
    """The person's AgAPI venue acts as get_status rows (venue_bookings' shape): each one's state from venue.booking_status now (the
    venue's reply, their words as untrusted data), else as it was when sent. Sasha 256 · a cancellation sent through
    venue.cancel_booking is its own act: once the venue confirms it, the booking it cancels reads "cancelled".
    CR 134 · the reads go out TOGETHER (one wait for the slowest, never the sum of them all), and read=False gives the acts as last known —
    venue_bookings' answer when AgAPI is slow, so a booking is never "unknown" because its status took long to read."""
    acts = await acts_of(account)
    changed = False
    settled = lambda a: str(a.get("state") or "") in FINAL and a.get("words") is not None or a.get("answered")   # noqa: E731
    rec = await record(account) if read else None
    sigs: Dict[str, Any] = {}
    if rec == NO_OP:   # an AgAPI without venue.bookings: each open act, as before
        need = [a for a in acts if read and not settled(a)]
    else:   # Sasha 325 · ONE call gave every act; venue.booking_status only for an act whose entry CHANGED — once per change, never per refresh
        on = {g.get("act_id"): g for g in rec or [] if g.get("act_id")}
        need = []
        for a in acts if isinstance(rec, list) else []:
            sig = rec_sig(a, on)
            if sig is None or sig == a.get("rec"):
                continue
            sigs[a["act_id"]] = sig
            g = on.get(a["act_id"])
            if a.get("rec") is None and g is not None and str(g.get("state")) == str(a.get("state")) and \
                    bool(g.get("venue_words")) <= bool(a.get("words") or settled(a)):
                a["rec"] = sig   # first sight, and the record agrees with what she already has: nothing to read
                changed = True
                continue
            need.append(a)
    got = await asyncio.gather(*(status(account, a["act_id"]) for a in need), return_exceptions=True)
    for a, st in zip(need, got):
        if isinstance(st, BaseException):   # this one stays as it was; the others are read
            log.info("[venue_submit] %s status not read: %s", a["act_id"], type(st).__name__)
            continue
        if a["act_id"] in sigs:   # read: this entry is seen (a failed read is read again at the next change of window)
            a["rec"] = sigs[a["act_id"]]
            changed = True
        if st is None:
            if str(a.get("state") or "") in FINAL:
                a["answered"] = True   # confirmed on their own form: nothing more to ask
                changed = True
            continue
        new = {"state": "opted_out" if st.get("opted_out") else st.get("state"), "words": _words(st), "say_now": st.get("say"),
               "follow_up": st.get("follow_up"),
               **{k: st[k] for k in ("next_call", "ask", "choices", "calls", "booking") if st.get(k)},
               **({"next_step": unkept(st["next_step"])} if st.get("next_step") else {})}   # Sasha 269 · as AgAPI says them
        if any(new.get(k) != a.get(k) for k in new):
            a.update(new)
            changed = True
    # Sasha 392 · EU 287 S10 · a booking's time and party are AgAPI's ONE record's (venue.bookings: at, party), never the hold's copy kept
    # when it was sent — a change made since is what every line says
    for a in acts if isinstance(rec, list) else []:
        g = next((x for x in rec if x.get("act_id") == a.get("act_id")), None)
        if not g:
            continue
        mine = {k: v for k, v in (("when", str(g.get("at") or "")[:16] or None), ("party", g.get("party"))) if v}
        if any(a.get(k) != v for k, v in mine.items()):
            a.update(mine)
            changed = True
    if changed:
        # Sasha 259 · MERGED into the store as it is NOW, never the copy read before the awaits above: a booking or a cancellation
        # remembered meanwhile (another request — the Trip tab's reload beside a turn) is kept (found on S2 item 15, 13 Oct 15:46 UTC)
        upd = {a["act_id"]: a for a in acts}
        acts = [{**c, **{k: upd[c["act_id"]][k] for k in STATUS_KEYS if k in upd[c["act_id"]]}}
                if c.get("act_id") in upd else c for c in (_ACTS.get(account) or acts)]
        _ACTS[account] = acts
        try:
            from agapi import s2_memory as M
            await M.put_kind(account, "venue_acts", acts)
        except Exception as e:
            log.warning("[venue_submit] acts not kept: %s", type(e).__name__)
    # a cancellation the venue confirmed — or (Sasha 329 · CR 161) one AgAPI made itself on their own cancel page: its cancel act IS
    # "cancelled" (venue.cancel_booking's status), and venue.booking_status says the same of the booking
    cancelled = {a.get("cancels") for a in acts if a.get("cancels") and STATE.get(str(a.get("state") or "")) in ("confirmed", "cancelled")}
    out, overdue = [], []
    for a in acts:
        if a.get("cancels") or a.get("changes"):
            continue   # the cancellation (Sasha 300: or the change) itself is said on the booking it's about
        if a.get("question"):
            continue   # Sasha 328 · the platform walk stopped to ask the person (their "Zona"): not a booking — the question is on screen
        state = "cancelled" if a["act_id"] in cancelled else STATE.get(str(a.get("state") or "sent"), "requested")
        if state == "confirmed" and a.get("channel") in MESSAGE_CHANNELS and unclear(a.get("words")):
            state = "requested"   # Sasha 288 · "ok, we'll check" is never said as booked: what they wrote, and still a request
        pend = None if state == "cancelled" else \
            next((c for c in acts if c.get("cancels") == a["act_id"] and c["act_id"] not in cancelled), None)   # Sasha 329 · never "waiting" once cancelled
        when = str(a.get("when") or "")
        out.append({"trip_item_id": None, "act_id": a["act_id"], "venue": a.get("venue"), "date": when[:10] or None, "time": when[11:16] or None,
                    "party": a.get("party"), "status": state, "type": "venue", **({"country": a["country"]} if a.get("country") else {}),
                    **({"reference": a["reference"]} if a.get("reference") else {}),
                    **({"venue_said": {"untrusted_text": a["words"]}} if a.get("words") else {}),
                    **({"how": a["say_now"]} if a.get("say_now") and state in ("proposed", "no_answer") else {}),   # 265: never a "no answer
                    # yet" for a call not yet made (she said "they haven't picked up so far, I can try again now")
                    **({"next_call": a["next_call"]} if a.get("next_call") and state == "calling" else {}),   # Sasha 265 · item 4 (e)
                    **({"next_step": a["next_step"]} if a.get("next_step") and state == "no_answer" else {}),
                    # Sasha 269 · CR 100 §C: after a no-answer, the ONE question and its choices, and the calls made — AgAPI's, unchanged
                    **({k: a[k] for k in ("ask", "choices") if a.get(k)} if state == "no_answer" else {}),
                    **({"calls": a["calls"]} if a.get("calls") else {}),
                    **({"stay": stay_of(a["booking"])} if (a.get("booking") or {}).get("kind") == "stay" else {}),   # Sasha 271 · CR 102
                    **({"route": "call"} if a.get("route") == "call" else {}),
                    # Sasha 328 · AgAPI pressed Book on their platform page: the platform, the person's answers (their area), and the cancel
                    # link from the platform's own confirmation email (the ONE Gmail reader)
                    **({"route": "platform", **{k: a[k] for k in ("platform", "chosen", "cancel_link") if a.get(k)}}
                       if a.get("route") == "platform" else {}),
                    **({"wa": wa_line(a, state)} if a.get("channel") in MESSAGE_CHANNELS else {}),
                    **({"cancel": "asked — waiting for the venue"} if pend else {}),
                    **({"change": _change_of(acts, a["act_id"])} if _change_of(acts, a["act_id"]) else {})})
        if state == "requested" and not pend and no_answer_yet(a):   # Sasha 324 · past its channel's wait: never a silent "requested"
            out[-1].update(no_answer_yet=True, status_words="No answer yet")
            if not a.get("no_answer_told"):
                overdue.append(a)
    if overdue:
        await _told_no_answer(account, overdue)
    return out


def no_answer_yet(a: dict, now: Optional[float] = None) -> bool:
    """Sasha 324 · an act still waiting past its channel's expected wait (outcomes_week.WAIT_H, the one table): message acts by their
    channel, a call by the phone's, anything else as a web form (its confirmation email). A page handed over is his: never."""
    from agapi.outcomes_week import WAIT_H
    ch = "phone" if a.get("route") == "call" else str(a.get("channel") or "web_form")
    wait = WAIT_H.get(ch, 24)
    sent = float(a.get("at") or 0)
    return bool(wait is not None and sent and (now or time.time()) - sent > wait * 3600)


async def _told_no_answer(account: str, acts: List[dict]) -> None:
    """Said ONCE per booking (WhatsApp and /s2), and remembered on the act (no_answer_told) — never again on the next read."""
    from booking_signer import live_events as LE
    for a in acts:
        line = f"No answer yet from {a.get('venue') or 'them'} — it isn't confirmed. I'll tell you the moment they reply."
        try:
            from booking_signer import channel as CH   # Sasha 326 · one channel, never both
            await CH.tell(account, line)
        except Exception as e:
            log.warning("[venue_submit] the no-answer line wasn't said: %s", type(e).__name__)
        a["no_answer_told"] = time.time()
    keep = {a["act_id"]: a["no_answer_told"] for a in acts}
    _ACTS[account] = [{**c, "no_answer_told": keep[c["act_id"]]} if c.get("act_id") in keep else c for c in (_ACTS.get(account) or [])]
    try:
        from agapi import s2_memory as M
        await M.put_kind(account, "venue_acts", _ACTS[account])
    except Exception as e:
        log.warning("[venue_submit] the no-answer mark wasn't kept: %s", type(e).__name__)


def _change_of(acts: List[dict], act_id: str) -> Optional[dict]:
    """Sasha 300 · the newest change / running-late asked for this booking, as the itinerary shows it: what was asked, their answer."""
    c = next((x for x in reversed(acts) if x.get("changes") == act_id), None)
    if not c:
        return None
    return {"kind": c.get("kind") or "change", "state": STATE.get(str(c.get("state") or "sent"), "requested"),
            **({"venue_said": {"untrusted_text": c["words"]}} if c.get("words") else {})}


def _pointer_of(account: str, held: dict) -> dict:
    """Sasha 300 · what Sasha keeps beside an act — a POINTER, never its state: the venue's place ID (its map link; a place ID may be
    kept, the Maps terms) and the trip it is on (the newest plan whose days hold it is read at view time, so only an explicit one)."""
    return {**({"place_id": str(held["place_id"])} if held.get("place_id") else {}),
            **({"trip_id": str(held["trip_id"])} if held.get("trip_id") else {})}


#: Sasha 288 · the channels Kanoe writes to a venue on (venue.submit_booking's request_reply): their replies are said the same way
MESSAGE_CHANNELS = ("whatsapp", "email")
#: Sasha 288 · a reply that only PROMISES an answer ("ok, we'll check", "vale, lo miramos y te decimos") — AgAPI's YES reads a leading
#: "ok"/"vale" as a yes (CR 122 (a)); until it doesn't, such a reply is never said as confirmed here: she says what they wrote
_UNCLEAR = re.compile(r"\b(?:we(?:'ll| will)|i(?:'ll| will)|let me|let us|we need to|need to|have to|going to)\s+(?:check|see|look|ask|confirm|"
                      r"get back|come back|let you know|revert)|\bget back to you\b|\blet you know\b|\bcheck (?:and|availability|with)\b|"
                      r"\b(?:to be|will be|be) confirmed\b|\b(?:tbc|tba)\b|\bpending\b|\bmaybe\b|\bperhaps\b|\bnot sure\b|"
                      r"\b(?:lo|la|los) (?:miramos|mir[oa]|consulto|consultamos|compruebo|comprobamos|revisamos|reviso)\b|"
                      r"\b(?:te|os|le|les) (?:digo|decimos|confirmo|confirmamos|aviso|avisamos|contesto|contestamos|respondemos)\b|"
                      r"\b(?:comprobamos|consultamos|revisamos|miramos)\b|\bpendiente\b|\bquiz[aá]s?\b", re.I)
#: the reply SAYS it is booked — then a question after it ("Any allergies?") doesn't make it unclear
_SAYS_BOOKED = re.compile(r"\bconfirm(?:ed|ad[oa])\b|\bsee you\b|\blook forward\b|\b(?:te|os|le) esperamos\b|\bbooked\b|\breservad[oa]\b", re.I)


def unclear(words: Optional[str]) -> bool:
    """Their reply doesn't SAY it's booked — it promises to check, hedges, or only asks something back."""
    w = str(words or "")
    return bool(w) and (bool(_UNCLEAR.search(w)) or ("?" in w and not _SAYS_BOOKED.search(w)))


def wa_line(a: dict, state: str) -> str:
    """Sasha 287 · a message sent from Kanoe's channel (288: WhatsApp or email), in ONE line: "Asked at 21:04 · waiting for Casa"; their answer — "Casa said yes —
    Friday 21:00 for 2" / "Casa offered 21:30 — shall I take it?" / "Casa said no." — or their STOP. Times are the venue's local clock."""
    import re
    from datetime import datetime, timezone
    from app.agent import voice as V
    venue = str(a.get("venue") or "the venue")
    when = str(a.get("when") or "")
    if state == "stopped":
        return V.wa_stopped_line(venue)
    if state == "confirmed" and len(when) >= 16:
        return V.wa_yes_line(venue, V.day_words(when, _CLOCK.now(timezone.utc).date()), when[11:16], a.get("party"))
    if state == "proposed":   # the time THEY offered, from their words (data), else "another time"
        m = re.search(r"\b([01]?\d|2[0-3])[:.h]([0-5]\d)\b", str(a.get("words") or ""))
        return V.wa_offered_line(venue, f"{int(m.group(1)):02d}:{m.group(2)}" if m else None)
    if state == "declined":
        return V.wa_no_line(venue)
    if a.get("words"):
        return V.wa_replied_line(venue, a["words"])
    return V.wa_sent_line(local_hhmm(a.get("at"), a.get("country")), venue)


def local_hhmm(at: Any, country: Optional[str]) -> str:
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    try:
        from booking_signer import venue_read as VR
        tz = (VR.COUNTRIES.get(str(country or "").upper()) or (None, None, None, "Europe/Madrid"))[3]
        return datetime.fromtimestamp(float(at or time.time()), timezone.utc).astimezone(ZoneInfo(tz)).strftime("%H:%M")
    except Exception:
        return datetime.fromtimestamp(float(at or time.time()), timezone.utc).strftime("%H:%M")


# ── Sasha 256 · item 3 — MANAGE: cancel a booking sent through AgAPI (venue.cancel_booking, CR 94) — the same one-yes rule ──────

async def cancel_read_back(account: str, act_id: str) -> Dict[str, Any]:
    """venue.cancel_booking without an approval → its read-back ("Cancel: …"). A booking made on the venue's own form answers
    not_allowed with the person's take-over (their own page): said kindly, never an error."""
    uid = await end_user(account)
    if not uid:
        return {"ok": False, "error": {"code": "no_end_user", "message": "the venue booking service doesn't know this person yet"}}
    from agapi import agapi_route as AR, booking_request as BRQ
    key = BRQ.manage_key("cancel")   # P124 · this cancel's own key: kept with its read-back, sent again with the yes
    with AR.act_key(key):
        r = await _call(account, OP.VENUE_CANCEL_BOOKING, {"end_user": uid, "act_id": act_id})
    e = r.get("error") or {}
    res = r.get("result") or {}
    if r.get("ok") and str(res.get("status") or "") in ("not_allowed", "refused"):
        tk = res.get("takeover")
        return {"ok": False, "error": {"code": "not_allowed", "message": res.get("say") or "that booking is cancelled on their own page",
                                       "details": {"link": res.get("link") or (tk.get("link") if isinstance(tk, dict) else tk)
                                                   or res.get("manage_url") or res.get("prepared_link"),
                                                   **({"why": list(res["why"])} if isinstance(res.get("why"), list) else {})}}}
    if r.get("ok") and str(res.get("status") or "") == "already_cancelled":   # Sasha 317 · found by the proof: asked again → AgAPI's own line
        return {"ok": False, "error": {"code": "already_cancelled", "message": res.get("say") or "I already asked them to cancel it."}}
    if e.get("code") != ERR.APPROVAL_REQUIRED:
        return {"ok": False, "error": _err(r)} if not r.get("ok") else \
            {"ok": False, "error": {"code": "sent_without_yes", "message": "the service didn't ask for their yes"}}
    d = e.get("details") or {}
    lines = list((d.get("read_back") or {}).get("lines") or d.get("lines") or [])
    rid = d.get("read_back_id")
    if not rid or not lines:
        return {"ok": False, "error": {"code": "no_read_back", "message": "the service gave no read-back to ask them"}}
    # Sasha 314 · no link fallback (see read_back): the yes is the in-app tap or their verified WhatsApp reply
    return {"ok": True, "end_user": uid, "read_back_id": rid, "lines": lines, "act_id": act_id, "idempotency_key": key,
            **({"read_back_sha256": d["read_back_sha256"]} if d.get("read_back_sha256") else {})}


async def cancel_submit(account: str, held: dict, said: str) -> Dict[str, Any]:
    """On their yes (a later turn): the approval → venue.cancel_booking → {status sent, cancel_act_id}; the cancellation is kept as
    its own act (its reply comes through venue.booking_status, like any request)."""
    rid, act_id, uid = held["read_back_id"], held["act_id"], held.get("end_user") or await end_user(account)
    if door() is not None:   # Sasha 258 · in the app / 314 · on WhatsApp: their yes IS the approval, at once
        sha = held.get("read_back_sha256") or held.get("sha") or ""   # AgAPI's own hash of the card
        r = await (in_app_tap(account, rid, sha) if door()["kind"] == "in_app" else whatsapp_tap(account, rid, sha))
        if not r.get("ok") and door()["kind"] == "whatsapp" and r["error"]["code"] == ERR.APPROVAL_UNTRUSTED_ORIGIN \
                and not await whatsapp_verified(account, door()["wa_id"]):
            return {"ok": True, "status": "confirm_number"}   # Sasha 311's one-time code, never a link
        if not r.get("ok"):
            return r
        res = r.get("result") or {}
    else:
        approval = await _approval(account, rid, said)
        if isinstance(approval, dict):
            return approval
        from agapi import agapi_route as AR, booking_request as BRQ
        # P124 · the read-back's own key (one held from before this change has none: its request is made now)
        with AR.act_key(held.get("idempotency_key") or BRQ.manage_key("cancel")):
            r = await _call(account, OP.VENUE_CANCEL_BOOKING, {"end_user": uid, "act_id": act_id}, approval=approval)
        if not r.get("ok"):
            return {"ok": False, "error": _err(r)}
        res = r.get("result") or {}
    cid = res.get("cancel_act_id") or res.get("act_id")
    if cid:
        parent = next((a for a in await acts_of(account) if a.get("act_id") == act_id), {})
        await _remember(account, {"act_id": cid, "cancels": act_id, "venue": parent.get("venue"), "when": parent.get("when"),
                                  "party": parent.get("party"), "state": res.get("status") or "sent", "say": res.get("say")})
    return {"ok": True, **res}


# ── Sasha 300 · MANAGE: a change or "running late" for an act — venue.change_booking (CR 131 (c)), by the act's OWN route ──────

async def change_read_back(account: str, act_id: str, kind: str, **ask: Any) -> Dict[str, Any]:
    """venue.change_booking without an approval → its read-back. AgAPI without the op yet (unknown_operation) → not_yet: said
    plainly by the caller, nothing sent. A route that can't take it → not_allowed with their page, as a cancellation's.
    Sasha 306 · `ask` is whatever was asked (a table's at / party, a stay's check_in / nights / party, late's arrive): AgAPI's
    booking_kinds says what this booking's kind can change and refuses anything else by name — Sasha keeps no list of it."""
    uid = await end_user(account)
    if not uid:
        return {"ok": False, "error": {"code": "no_end_user", "message": "the venue booking service doesn't know this person yet"}}
    body = {"end_user": uid, "act_id": act_id, "kind": kind, **{k: v for k, v in ask.items() if v not in (None, "")}}
    from agapi import agapi_route as AR, booking_request as BRQ
    key = BRQ.manage_key("change")   # P124 · this change's own key: kept with its read-back, sent again with the yes
    with AR.act_key(key):
        r = await _call(account, OP.VENUE_CHANGE_BOOKING, body)
    e = r.get("error") or {}
    res = r.get("result") or {}
    if e.get("code") == ERR.UNKNOWN_OPERATION:
        return {"ok": False, "error": {"code": "not_yet", "message": "AgAPI doesn't change bookings yet (CR 131)"}}
    if r.get("ok") and str(res.get("status") or "") in ("not_allowed", "refused"):
        tk = res.get("takeover") or {}
        return {"ok": False, "error": {"code": "not_allowed", "message": res.get("say") or "that booking can't be changed from here",
                                       "details": {"link": tk.get("link") or res.get("manage_url") or res.get("link")}}}
    if e.get("code") != ERR.APPROVAL_REQUIRED:
        return {"ok": False, "error": _err(r)} if not r.get("ok") else \
            {"ok": False, "error": {"code": "sent_without_yes", "message": "the service didn't ask for their yes"}}
    d = e.get("details") or {}
    lines = list((d.get("read_back") or {}).get("lines") or d.get("lines") or [])
    rid = d.get("read_back_id")
    if not rid or not lines:
        return {"ok": False, "error": {"code": "no_read_back", "message": "the service gave no read-back to ask them"}}
    # Sasha 314 · no link fallback (see read_back)
    return {"ok": True, "end_user": uid, "read_back_id": rid, "lines": lines, "act_id": act_id, "idempotency_key": key,
            **({"read_back_sha256": d["read_back_sha256"]} if d.get("read_back_sha256") else {})}


async def change_submit(account: str, held: dict, said: str) -> Dict[str, Any]:
    """On his yes (a later turn): the approval → venue.change_booking → {status sent, change_act_id} | {status person_sends, message}.
    A change sent is kept as its own act (`changes`: its reply comes through venue.booking_status, like any request)."""
    rid, act_id, uid = held["read_back_id"], held["act_id"], held.get("end_user") or await end_user(account)
    if door() is not None:   # in the app / a signed WhatsApp reply: their yes is the approval
        sha = held.get("read_back_sha256") or held.get("sha") or ""
        r = await (in_app_tap(account, rid, sha) if door()["kind"] == "in_app" else whatsapp_tap(account, rid, sha))
        if not r.get("ok"):
            return r
        res = r.get("result") or {}
    else:
        approval = await _approval(account, rid, said)
        if isinstance(approval, dict):
            return approval
        # Sasha 302 · the approved call is read again (CR 132 venue_manage._ask): it carries what the read-back asked — or AgAPI refuses
        # it. Sasha 306 · ALL of it (a stay's nights / check_in too): the whitelist (at, party, arrive) dropped a stay's nights
        ask = {k: v for k, v in (held.get("ask") or {}).items() if v not in (None, "")}
        body = {"end_user": uid, "act_id": act_id, "kind": held.get("kind") or "change", **ask}
        from agapi import agapi_route as AR, booking_request as BRQ
        with AR.act_key(held.get("idempotency_key") or BRQ.manage_key("change")):   # P124 · the read-back's own key
            r = await _call(account, OP.VENUE_CHANGE_BOOKING, body, approval=approval)
        if not r.get("ok"):
            return {"ok": False, "error": _err(r)}
        res = r.get("result") or {}
    cid = res.get("change_act_id")
    if cid:
        parent = next((a for a in await acts_of(account) if a.get("act_id") == act_id), {})
        await _remember(account, {"act_id": cid, "changes": act_id, "kind": held.get("kind") or "change", "venue": parent.get("venue"),
                                  "when": parent.get("when"), "party": parent.get("party"), "state": res.get("status") or "sent",
                                  "say": res.get("say")})
    return {"ok": True, **res}


async def submit_instructed(account: str, held: dict, said: str) -> Dict[str, Any]:
    """Sasha 381 · CR 196 · THE INSTRUCTION IS THE APPROVAL: ONE venue.submit_booking {end_user, prepared_id, mandate_id (+ route "call",
    + the person's choices)} — AgAPI approves it BY the instruction when the prepared booking says exactly its terms, and acts at once
    (instructed.say: "Booking now: …"). Outside the instruction (another booking, party or time; already used) → nothing sent, each reason
    as AgAPI gives it. → {ok, status, instructed, …} | {ok: False, error: {code, message, outside?}}"""
    from agapi import agapi_route as AR, booking_request as BRQ
    uid = held.get("end_user") or await end_user(account)
    if not uid:
        return {"ok": False, "error": {"code": "no_end_user", "message": "the venue booking service doesn't know this person yet"}}
    # Sasha 436 · THE REQUEST, built once (booking_request.request): its body and its Idempotency-Key — a resend is these bytes again
    req = BRQ.request(held, uid)
    with AR.act_key(req["idempotency_key"]):
        r = await _call(account, OP.VENUE_SUBMIT_BOOKING, dict(req["body"]))
    if not r.get("ok"):
        e = r.get("error") or {}
        outside = ((e.get("details") or {}).get("mandate") or {}).get("outside")
        if e.get("code") == ERR.APPROVAL_REQUIRED and outside:   # never approved by the instruction: nothing reached the venue
            d = e.get("details") or {}
            lines = list((d.get("read_back") or {}).get("lines") or d.get("lines") or [])
            log.info("[venue_submit] outside the instruction: %s", [o.get("why") for o in outside])
            # CR 196 · its read-back keeps its own yes: AgAPI's read_back_id + its sha, for the person's yes to THESE terms
            return {"ok": False, "error": {"code": "outside_instruction", "message": "the booking came out different from what they said",
                                           "outside": list(outside), "read_back_id": d.get("read_back_id"), "lines": lines,
                                           "sha256": d.get("read_back_sha256") or hashlib.sha256("\n".join(str(x) for x in lines).encode()).hexdigest()}}
        return {"ok": False, "error": _err(r)}
    res = r.get("result") or {}
    if res.get("act_id"):
        await _remember(account, {"act_id": res["act_id"], "venue": res.get("venue") or held.get("venue"), "when": held.get("when"),
                                  "party": held.get("party"), "state": res.get("status"), "say": res.get("say"), **_follow_up_of(held),
                                  **({"country": held["country"]} if held.get("country") else {}),
                                  **({"route": "call"} if res.get("route") == "call" else {}), **_message_of(res, held, said),
                                  **_platform_of(res, held),
                                  **({"reference": res["reference"]} if res.get("reference") else {}), **_pointer_of(account, held)})
    return {"ok": True, **res}


def in_app_session() -> Optional[dict]:
    """This turn's session as in_app_tap takes it — None when there is none to give (the founder's proxy session: see below)."""
    s = TAP.get()
    if not s:
        return None
    if s.get("kind") == "supabase" and s.get("token"):
        return {"kind": "supabase", "token": s["token"]}
    # the founder's proxy session (no Supabase token): CR 97's signed path needs the founder's person_id, which Sasha can't read
    # yet (asked of CR, row 882) — nothing is guessed or signed; he's told to sign in with his email (a Supabase session)
    return None


async def in_app_tap(account: str, read_back_id: str, read_back_sha256: str) -> Dict[str, Any]:
    """Sasha 258 · THE ONE IN-APP YES: approvals.in_app_tap {read_back_id, read_back_sha256, session} — called once per yes, on the
    AgAPI the person's mode picks (client_for). → {ok, result: the act's own result} or {ok: False, error: {code, message}}."""
    sess = in_app_session()
    if not sess:
        return {"ok": False, "error": {"code": "approval_untrusted_origin", "message": "no signed-in session to confirm it's them"}}
    r = await _call(account, OP.APPROVALS_IN_APP_TAP, {"read_back_id": read_back_id, "read_back_sha256": read_back_sha256, "session": sess})
    if not r.get("ok"):
        e = _err(r)
        log.info("[venue_submit] in-app yes refused: %s", e["code"])   # the code only — never the session
        return {"ok": False, "error": e}
    return {"ok": True, "result": (r.get("result") or {}).get("result") or {}, "approval_id": (r.get("result") or {}).get("approval_id")}


def _wa_signed(tail: str, wa: Optional[dict] = None, t: Optional[int] = None, nonce: Optional[str] = None) -> Optional[dict]:
    """THE ONE WhatsApp signer: "t.nonce.whatsapp.<wa_id digits>.<message_id>.<tail>" with SASHA_AGAPI_TAP_SECRET (AgAPI's in_app
    signatures, byte for byte), t = now, a fresh nonce, the reply's own message id. None: no signed WhatsApp message here, or no secret."""
    import hmac as _hmac
    import os
    import re
    w = wa if wa is not None else WA.get()
    secret = os.getenv("SASHA_AGAPI_TAP_SECRET", "")
    if not w or not secret:
        return None
    wa_id, mid = re.sub(r"\D", "", str(w.get("wa_id") or "")), str(w.get("message_id") or "")
    if not wa_id or not mid:
        return None
    t = int(t if t is not None else time.time())
    nonce = nonce or secrets.token_hex(16)
    sig = _hmac.new(secret.encode(), f"{t}.{nonce}.whatsapp.{wa_id}.{mid}.{tail}".encode(), hashlib.sha256).hexdigest()
    return {"kind": "whatsapp", "t": t, "nonce": nonce, "wa_id": wa_id, "message_id": mid, "signature": sig}


def whatsapp_session(read_back_id: str, read_back_sha256: str, wa: Optional[dict] = None, t: Optional[int] = None,
                     nonce: Optional[str] = None) -> Optional[dict]:
    """Sasha 265 · item 4 (CR 99 §4d) · the WhatsApp tap's session for ONE read-back: signed over "<read_back_id>.<read_back_sha256>"."""
    return _wa_signed(f"{read_back_id}.{read_back_sha256}", wa, t, nonce)


def card_canonical(read_backs: List[dict]) -> str:
    """CR 190 · the card's canonical list: sorted by read_back_id, each {read_back_id, read_back_sha256}, sorted keys, no spaces, UTF-8
    (kanoe_contract/vectors/whatsapp_card.json). The order on the card never changes it."""
    import json as _json
    rows = sorted(({"read_back_id": str(x["read_back_id"]), "read_back_sha256": str(x["read_back_sha256"])} for x in read_backs),
                  key=lambda x: x["read_back_id"])
    return _json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def card_sha256(read_backs: List[dict]) -> str:
    return hashlib.sha256(card_canonical(read_backs).encode("utf-8")).hexdigest()


def whatsapp_card_session(read_backs: List[dict], wa: Optional[dict] = None, t: Optional[int] = None,
                          nonce: Optional[str] = None) -> Optional[dict]:
    """Sasha 378 · CR 190 · ONE WhatsApp yes on ONE card: the session signs the card's sha256 (its read-backs, together)."""
    return _wa_signed(card_sha256(read_backs), wa, t, nonce)


async def whatsapp_card_tap(account: str, read_backs: List[dict]) -> Dict[str, Any]:
    """Sasha 378 · CR 190 · their ONE WhatsApp reply to a card of several read-backs IS the approval of each: ONE approvals.in_app_tap
    {read_backs, session} (the message id is used once at AgAPI). → {ok, approvals {read_back_id: approval_id}, refused [{read_back_id,
    code, why}], say} — each read-back checked on its own by AgAPI."""
    rbs = [{"read_back_id": x["read_back_id"], "read_back_sha256": x["read_back_sha256"]} for x in read_backs]
    sess = whatsapp_card_session(rbs)
    if not sess:
        return {"ok": False, "error": {"code": "approval_untrusted_origin", "message": "no signed WhatsApp reply to confirm it's them"}}
    reg = await _call(account, OP.USERS_REGISTER, {"external_ref": f"sasha:{account}",
                                                  "destinations": [{"channel": "whatsapp", "value": "+" + sess["wa_id"]}]})
    if not reg.get("ok"):
        log.info("[venue_submit] WhatsApp destination not registered: %s", (reg.get("error") or {}).get("code"))
    r = await _call(account, OP.APPROVALS_IN_APP_TAP, {"read_backs": rbs, "session": sess})
    if not r.get("ok"):
        e = _err(r)
        log.info("[venue_submit] WhatsApp card yes refused: %s", e["code"])   # the code only — never the session
        return {"ok": False, "error": e}
    res = r.get("result") or {}
    return {"ok": True, "approvals": {a["read_back_id"]: a.get("approval_id") for a in res.get("approvals") or [] if a.get("read_back_id")},
            "refused": list(res.get("refused") or []), "say": res.get("say")}


async def whatsapp_tap(account: str, read_back_id: str, read_back_sha256: str) -> Dict[str, Any]:
    """Sasha 265 · item 4 · their WhatsApp reply to the read-back IS the approval: approvals.in_app_tap, session kind "whatsapp"."""
    sess = whatsapp_session(read_back_id, read_back_sha256)
    if not sess:
        return {"ok": False, "error": {"code": "approval_untrusted_origin", "message": "no signed WhatsApp reply to confirm it's them"}}
    # their WhatsApp number, as a destination of THEIR end user (CR 99: the tap counts only from a VERIFIED one — AgAPI's first approval
    # link verifies it; registering again changes nothing once it is)
    reg = await _call(account, OP.USERS_REGISTER, {"external_ref": f"sasha:{account}",
                                                  "destinations": [{"channel": "whatsapp", "value": "+" + sess["wa_id"]}]})
    if not reg.get("ok"):
        log.info("[venue_submit] WhatsApp destination not registered: %s", (reg.get("error") or {}).get("code"))
    r = await _call(account, OP.APPROVALS_IN_APP_TAP, {"read_back_id": read_back_id, "read_back_sha256": read_back_sha256, "session": sess})
    if not r.get("ok"):
        e = _err(r)
        log.info("[venue_submit] WhatsApp yes refused: %s", e["code"])   # the code only — never the session
        return {"ok": False, "error": e}
    return {"ok": True, "result": (r.get("result") or {}).get("result") or {}, "approval_id": (r.get("result") or {}).get("approval_id")}


async def call_attempt(account: str, act_id: str, outcome: str, venue_words: Optional[str] = None,
                       answered_by: Optional[str] = None) -> Dict[str, Any]:
    """Sasha 265 · item 4 (CR 99 §4c) · after EVERY call placed for a call act: venue.call_attempt {act_id, outcome ∈ confirmed | proposed |
    declined | no_answer, venue_words (their words — data), answered_by ∈ human | machine | none}. → {ok, result: {status recorded |
    refused, state, say, next_call?, next_step?}} — the act's own record decides R10 (a refused attempt means the dialler broke it)."""
    body = {"act_id": act_id, "outcome": outcome, **({"venue_words": venue_words[:600]} if venue_words else {}),
            **({"answered_by": answered_by} if answered_by else {})}
    r = await _call(account, OP.VENUE_CALL_ATTEMPT, body)
    if not r.get("ok"):
        return {"ok": False, "error": _err(r)}
    res = r.get("result") or {}
    for a in await acts_of(account):   # the act as get_status shows it, at once
        if a.get("act_id") == act_id and res.get("state"):
            await _remember(account, {**{k: v for k, v in a.items() if k not in ("ask", "choices")}, "state": res["state"], "say_now": res.get("say"),
                                      **{k: res[k] for k in ("next_call", "ask", "choices") if res.get(k)},
                                      **({"next_step": unkept(res["next_step"])} if res.get("next_step") else {})})
    return {"ok": True, "result": res}


async def call_again(account: str, act_id: str, reason: str) -> Dict[str, Any]:
    """Sasha 269 · CR 100 §A · venue.call_again {act_id, reason ∈ person_asked | R3 | R5 | R6} — a follow-up call is an act too, under the
    booking's ONE approval (inherited: no new card, nothing asked again). → {ok, result: {status calling | not_allowed, call_plan, say,
    approval, takeover?}} — Sasha dials ONLY that call_plan. Asking twice answers the SAME open call (its call_id).
    Sasha 272 · CR 103: no call object — the number is the booking record's (a listing's read fresh by AgAPI for this one call)."""
    body = {"act_id": act_id, "reason": reason}
    uid = await end_user(account)
    if uid:
        body["end_user"] = uid
    r = await _call(account, OP.VENUE_CALL_AGAIN, body)
    if not r.get("ok"):
        return {"ok": False, "error": _err(r)}
    res = r.get("result") or {}
    if res.get("status") == "calling":
        for a in await acts_of(account):
            if a.get("act_id") == act_id:
                await _remember(account, {**{k: v for k, v in a.items() if k not in ("ask", "choices", "next_step")}, "state": "calling",
                                          "say_now": res.get("say")})
    return {"ok": True, "result": res}


async def link_whatsapp(account: str, number: str) -> Dict[str, Any]:
    """Sasha 269 · CR 100 §E · users.link_whatsapp {end_user, number} → {state awaiting_message, code, text "Kanoe link 123456", expires_at}.
    The number is registered UNVERIFIED and NOTHING is sent to it — the person sends `text` from it to Kanoe's WhatsApp."""
    uid = await end_user(account)
    if not uid:
        return {"ok": False, "error": {"code": "no_end_user", "message": "the booking service doesn't know this person yet"}}
    r = await _call(account, OP.USERS_LINK_WHATSAPP, {"end_user": uid, "number": number})
    return {"ok": True, **(r.get("result") or {})} if r.get("ok") else {"ok": False, "error": _err(r)}


def whatsapp_link_signature(secret: str, t: int, nonce: str, wa_id: str, message_id: str, text: str) -> str:
    """CR 100 §F, byte for byte: HMAC-SHA256(SASHA_AGAPI_TAP_SECRET, "t.nonce.whatsapp_link.wa_id.message_id.sha256_hex(text)")."""
    import hmac as _hmac
    body = hashlib.sha256((text or "").encode()).hexdigest()
    return _hmac.new(secret.encode(), f"{t}.{nonce}.whatsapp_link.{wa_id}.{message_id}.{body}".encode(), hashlib.sha256).hexdigest()


async def confirm_whatsapp(account: str, wa_id: str, message_id: str, text: str, t: Optional[int] = None,
                           nonce: Optional[str] = None) -> Dict[str, Any]:
    """Sasha 269 · CR 100 §F · the linking code arrived FROM the number (Twilio's signature already checked by the webhook): users.confirm_whatsapp,
    Sasha-signed. → {ok, state "verified", …} — only then is anything ever sent to that number. No secret here: refused, nothing linked."""
    import os
    import re
    secret = os.getenv("SASHA_AGAPI_TAP_SECRET", "")
    if not secret:
        return {"ok": False, "error": {"code": "not_configured", "message": "WhatsApp linking isn't configured on this server"}}
    wa, t = re.sub(r"\D", "", str(wa_id or "")), int(t if t is not None else time.time())
    nonce = nonce or secrets.token_hex(16)
    body = {"t": t, "nonce": nonce, "wa_id": wa, "message_id": str(message_id or ""), "text": str(text or ""),
            "signature": whatsapp_link_signature(secret, t, nonce, wa, str(message_id or ""), str(text or ""))}
    r = await _call(account, OP.USERS_CONFIRM_WHATSAPP, body)
    return {"ok": True, **(r.get("result") or {})} if r.get("ok") else {"ok": False, "error": _err(r)}


async def whatsapp_verified(account: str, number: str) -> bool:
    """Sasha 311 · AgAPI's record READ BACK: is this WhatsApp number a VERIFIED destination of the person (users.register, no destinations
    given — nothing added, nothing sent)? Sasha says "confirmed" only on this."""
    import re
    uid = await end_user(account)
    r = await _call(account, OP.USERS_REGISTER, {"external_ref": f"sasha:{account}", "destinations": []}) if uid else {}
    want = re.sub(r"\D", "", str(number or ""))
    return any(d.get("channel") == "whatsapp" and d.get("verified") and re.sub(r"\D", "", str(d.get("value") or "")) == want
               for d in ((r.get("result") or {}).get("destinations") or []))


async def _approval(account: str, rid: str, said: str):
    """The approval for a read-back: sandbox — their own words, as AgAPI's rules judge them; live — their tap. → the approval id, or
    the answer to give instead (not a yes / still waiting for their tap)."""
    if await target(account) == "sandbox":
        a = await _call(account, OP.SANDBOX_SIMULATE_APPROVAL, {"read_back_id": rid, "said": (said or "")[:200] or "yes"})
        if not a.get("ok"):
            return {"ok": False, "error": {"code": (a.get("error") or {}).get("code") or "no_explicit_yes",
                                           "message": "that wasn't a clear yes — ask them again before sending"}}
        return a["result"]["approval_id"]
    st = await _call(account, OP.APPROVALS_STATUS, {"read_back_id": rid})
    ap = ((st.get("result") or {}).get("approval") or {}) if st.get("ok") else {}
    if not ap.get("approval_id") or ap.get("state") != "valid":   # Sasha 314 · no link was sent: never "waiting for their tap"
        return {"ok": False, "error": {"code": "no_yes_here", "message": "their yes can only be taken in the app or from their own WhatsApp — nothing was sent"}}
    return ap["approval_id"]


__all__ = ["prepare", "read_back", "submit", "status", "acts_of", "bookings", "end_user", "cancel_read_back", "cancel_submit", "CALL",
           "handed_over", "handed_over_later", "agapi_bookings",
           "TAP", "in_app_tap", "submit_instructed", "in_app_session", "TAP_REFUSALS", "WA", "whatsapp_session", "whatsapp_tap", "call_attempt",
           "call_again", "link_whatsapp", "confirm_whatsapp", "whatsapp_link_signature", "stay_of", "unkept"]


# Sasha 374 · CR 186 · a test double on CALL, _call may never answer a field AgAPI doesn't publish (agapi/contract_shape.py)
from agapi import contract_shape as _CONTRACT_SHAPE  # noqa: E402
_CONTRACT_SHAPE.guard(__name__, 'CALL', '_call')
