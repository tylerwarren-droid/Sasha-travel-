"""S-70 · SASHA'S OWN NUMBER ANSWERS: a venue's SMS or voicemail lands on the reservation it is about.

  POST /api/booking/twilio/sms        an SMS — or a WhatsApp message (S-71: Twilio posts both here, a WhatsApp sender as
                                      `whatsapp:+…`) — to Sasha's number → recorded on the reservation, read with the field checks
  POST /api/booking/twilio/voice      a call to Sasha's number → a short greeting, then the venue's message is recorded
  POST /api/booking/twilio/recording  Twilio's note that the recording is ready → filed with that call

  · Twilio-signed (X-Twilio-Signature, HMAC-SHA1 with the auth token over the exact public URL and the sorted form
    fields); an unsigned or wrongly signed request is refused, nothing recorded. Exempt from the booking key (gate.py).
  · Matched by the SENDER'S NUMBER to the most recent call Sasha placed to it (its digits, or — for a Google Maps
    listing number, Sasha 64 — the hash it is stored as). Never by guessing from the words.
  · Never stores a number's digits: the sender is kept as its sha256 key (places_terms.number_key).
  · A WhatsApp message follows exactly the SMS rules; only its channel (and the stop's `said_on`) says WhatsApp.
  · Never replies by itself. An SMS that restates the day, time and number with a clear yes CONFIRMS; another time is a
    PROPOSAL; a stop ends every channel (S-56); anything else is recorded and shown as written.
"""
from __future__ import annotations
import sasha_clock as _CLOCK  # Sasha 431 · the one clock

import asyncio
import base64
import hashlib
import hmac
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional
from xml.sax.saxutils import escape

from fastapi import APIRouter, Request
from fastapi.responses import Response

from . import places_terms as PT
from .store import StorageUnavailable, _row, _uuid_or_none

log = logging.getLogger("booking_signer.inbound_phone")
router = APIRouter(prefix="/twilio", tags=["booking-phone-inbound"])
MATCH_WINDOW = timedelta(days=30)
NOW = lambda: _CLOCK.real_now(timezone.utc)

_GREETING = ("Hola, ha llamado a Sasha, la concierge de inteligencia artificial de Kanoe. Si llama por una reserva, "
             "deje su mensaje después de la señal: queda grabado y llega a la reserva.",
             "Hello, you've reached Sasha, Kanoe's AI concierge. If you're calling about a booking, leave a message after "
             "the tone: it is recorded and goes to the booking.")


def public_base() -> str:
    return os.getenv("TWILIO_WEBHOOK_BASE", "https://sasha-travel-production.up.railway.app").rstrip("/")


def signature_ok(url: str, params: Mapping[str, str], signature: Optional[str], token: Optional[str] = None) -> bool:
    """Twilio's scheme: base64(HMAC-SHA1(auth token, url + every POST field name+value, sorted by name))."""
    token = token if token is not None else os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    if not (token and signature):
        return False
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    want = base64.b64encode(hmac.new(token.encode(), payload.encode(), hashlib.sha1).digest()).decode()
    return hmac.compare_digest(want, signature)


def _channel_and_number(sender: str):
    """Twilio writes a WhatsApp sender as `whatsapp:+447…`; an SMS sender is the bare number."""
    if sender.lower().startswith("whatsapp:"):
        return "whatsapp", sender[len("whatsapp:"):].strip()
    return "sms", sender


_ATTEMPT = {"email": ("email", "their email to Sasha's own address after the call, read with the field checks (Sasha 90)"),
            "sms": ("phone", "their SMS to Sasha's number, read with the field checks (S-70)"),
            "whatsapp": ("whatsapp", "their WhatsApp message to Sasha's number, read with the field checks (S-71)")}


def _twiml(inner: str = "") -> Response:
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><Response>{inner}</Response>', media_type="text/xml")


async def _verified(request: Request, path: str) -> Optional[Dict[str, str]]:
    form = await request.form()
    params = {k: str(v) for k, v in form.items()}
    if not signature_ok(f"{public_base()}/api/booking/twilio/{path}", params, request.headers.get("x-twilio-signature")):
        return None
    return params


# ── the store: Memory for tests, Postgres (sql/016) for real ────────────────────────────────────────────────────────

class MemoryInboundStore:
    def __init__(self, calls_store) -> None:
        self.rows: Dict[str, dict] = {}
        self.calls = calls_store

    async def calls_for_number(self, number: str, since: datetime) -> List[dict]:
        """Sasha 401 · EVERY booking call to this number in the window (never the latest): one_booking.reply_for decides."""
        keys = {number, PT.number_key(number)}
        out = []
        for c in self.calls.calls.values():
            if c.get("dialled_number") in keys and c.get("created_at") and c["created_at"] >= since \
                    and c.get("status") in ("placed", "answered", "not_reached"):
                item = self.calls.trip_items.get(c.get("trip_item_id")) or {}
                out.append({**dict(c), "venue": c.get("venue_name") or c.get("venue") or item.get("provider_name"),
                            "own_reference": (c.get("brief") or {}).get("own_reference"), "booking_reference": item.get("booking_reference"),
                            "local_date": c.get("local_date") or item.get("local_date"), "local_time": c.get("local_time") or item.get("local_time")})
        return out

    async def put(self, row: dict) -> bool:
        if row["provider_id"] in self.rows:
            return False
        self.rows[row["provider_id"]] = dict(row)
        return True

    async def get(self, provider_id: str) -> Optional[dict]:
        return dict(self.rows[provider_id]) if provider_id in self.rows else None

    async def set_recording(self, provider_id: str, url: str, seconds: Optional[int]) -> bool:
        r = self.rows.get(provider_id)
        if not r:
            return False
        r.update(recording_url=url, recording_seconds=seconds)
        return True

    async def set_reading(self, provider_id: str, reading: dict) -> None:
        self.rows[provider_id]["reading"] = reading

    async def outcome(self, trip_item_id: str, trip_status: str, attempt_status: str, text: str, now: datetime, channel: str = "sms") -> None:
        self.calls.trip_items[trip_item_id]["status"] = trip_status
        self.calls.attempts.append({"trip_item_id": trip_item_id, "method": _ATTEMPT[channel][0], "status": attempt_status,
                                    "response_received": text, "observed_by": _ATTEMPT[channel][1]})

    async def request_of(self, trip_item_id: str) -> Optional[dict]:
        return (self.calls.trip_items.get(trip_item_id) or {}).get("request")

    async def cancel_pending(self, trip_item_id) -> bool:
        from .cancel_routes import CANCEL_REQUESTED
        atts = [a for a in self.calls.attempts if a.get("trip_item_id") == trip_item_id]
        return bool(atts) and str(atts[-1].get("observed_by") or "").startswith(CANCEL_REQUESTED)

    candidates: List[dict] = []

    async def written_candidates(self, since: datetime, account: Optional[str] = None) -> List[dict]:
        """Sasha 118 · (tests set them) the bookings a written confirmation may belong to."""
        return [dict(c) for c in self.candidates if account is None or c.get("account_id") == account]

    async def booking_calls_since(self, since: datetime) -> List[dict]:
        return [dict(c) for c in self.calls.calls.values() if c.get("created_at") and c["created_at"] >= since
                and (c.get("brief") or {}).get("purpose", "book") == "book" and c.get("status") in ("answered", "placed")]


class PostgresInboundStore:
    def __init__(self, base) -> None:
        self._base = base

    async def _run(self, fn):
        try:
            return await self._base._run(fn)
        except StorageUnavailable as e:
            raise e.rehint("016_inbound_phone.sql") from None

    async def calls_for_number(self, number, since):
        """Sasha 401 · EVERY booking call to this number in the window (never the latest), with its booking's day, time, references and
        owner: one_booking.reply_for decides which one a reply answers."""
        rows = await self._run(lambda c: c.fetch(
            "select k.*, t.date_time, t.local_timezone, t.booking_reference, t.provider_name as venue, p.owner_id as owner_id, "
            "k.brief->>'own_reference' as own_reference "
            "from booking_calls k left join trip_items t on t.id = k.trip_item_id left join trips p on p.id = t.trip_id "
            "where k.dialled_number = any($1::text[]) and k.created_at >= $2 and k.status in ('placed','answered','not_reached')",
            [number, PT.number_key(number)], since))
        return [{**_row(r), "account_id": str(r["owner_id"]) if r["owner_id"] else _row(r).get("account_id")} for r in rows]

    async def put(self, row):
        r = await self._run(lambda c: c.fetchval(
            "insert into booking_inbound (provider_id, channel, from_key, to_number, body_text, call_id, trip_item_id, received_at) "
            "values ($1,$2,$3,$4,$5,$6,$7,$8) on conflict (provider_id) do nothing returning provider_id",
            row["provider_id"], row["channel"], row["from_key"], row.get("to_number"), row.get("body_text"),
            _uuid_or_none(row.get("call_id")), _uuid_or_none(row.get("trip_item_id")), row["received_at"]))
        return r is not None

    async def get(self, provider_id):
        return _row(await self._run(lambda c: c.fetchrow("select * from booking_inbound where provider_id = $1", provider_id)))

    async def set_recording(self, provider_id, url, seconds):
        n = await self._run(lambda c: c.execute("update booking_inbound set recording_url = $2, recording_seconds = $3 where provider_id = $1",
                                                provider_id, url, seconds))
        return n.endswith(" 1")

    async def set_reading(self, provider_id, reading):
        await self._run(lambda c: c.execute("update booking_inbound set reading = $2 where provider_id = $1", provider_id, reading))

    async def outcome(self, trip_item_id, trip_status, attempt_status, text, now, channel="sms"):
        method, observed_by = _ATTEMPT[channel]

        async def fn(conn):
            async with conn.transaction():
                await conn.execute("update trip_items set status = $2, updated_at = now() where id = $1", uuid_(trip_item_id), trip_status)
                await conn.execute("insert into booking_attempts (trip_item_id, method, attempted_at, status, response_received, response_at, observed_by) "
                                   "values ($1, $5, $2, $3, $4, $2, $6)",
                                   uuid_(trip_item_id), now, attempt_status, text[:4000], method, observed_by)
        await self._run(fn)

    async def request_of(self, trip_item_id):
        return await self._run(lambda c: c.fetchval("select request from trip_items where id = $1", uuid_(trip_item_id)))

    async def cancel_pending(self, trip_item_id):
        from .cancel_routes import CANCEL_REQUESTED
        last = await self._run(lambda c: c.fetchval("select observed_by from booking_attempts where trip_item_id = $1 "
                                                    "order by attempted_at desc limit 1", uuid_(trip_item_id)))
        return str(last or "").startswith(CANCEL_REQUESTED)

    async def written_candidates(self, since, account=None):
        """Sasha 118 · the bookings a written confirmation may belong to: still ahead (or today), not cancelled; with no
        account (a venue writing), only bookings SASHA made — a call, a form or an email; with one (the guest forwarding),
        any of theirs."""
        rows = await self._run(lambda c: c.fetch(
            "select t.id as trip_item_id, p.owner_id as account_id, t.provider_name as venue, t.date_time, t.local_timezone, "
            "t.party_size as party, t.status, t.booking_reference, t.request, k.call_id, k.brief->>'own_reference' as own_reference, "
            "k.brief->>'name' as guest_name "
            "from trip_items t join trips p on p.id = t.trip_id "
            "left join lateral (select call_id, brief from booking_calls z where z.trip_item_id = t.id "
            "  and coalesce(z.brief->>'purpose', 'book') = 'book' order by z.created_at desc limit 1) k on true "
            "where t.status not in ('cancelled', 'declined', 'failed') and t.created_at >= $1 "
            "and (t.date_time is null or t.date_time >= now() - interval '1 day') "
            "and (($2::uuid is not null and p.owner_id = $2::uuid) or ($2::uuid is null and (k.call_id is not null "
            "  or exists (select 1 from booking_forms f where f.trip_item_id = t.id) "
            "  or exists (select 1 from booking_emails e where e.trip_item_id = t.id))))", since, uuid_(account) if account else None))
        return [{**dict(r), "trip_item_id": str(r["trip_item_id"]), "account_id": str(r["account_id"]),
                 "call_id": str(r["call_id"]) if r["call_id"] else None} for r in rows]

    async def booking_calls_since(self, since):
        return [_row(r) for r in await self._run(lambda c: c.fetch(
            "select call_id, trip_item_id, brief, status, created_at from booking_calls where created_at >= $1 "
            "and coalesce(brief->>'purpose', 'book') = 'book' and status in ('answered', 'placed')", since))]


def uuid_(v):
    return _uuid_or_none(str(v))


STORE: Any = None


# ── the routes ──────────────────────────────────────────────────────────────────────────────────────────────────────

def provider_id(p: dict) -> str:
    """Sasha 374 · CR 186 (a) · THE ONE reader of the provider's message id: Twilio's MessageSid, else its SmsSid (a delivery may carry only
    that). Read in the webhook and carried on the payload as p["_message_id"]; every reader asks THIS function. Never made up."""
    return str(p.get("_message_id") or p.get("MessageSid") or p.get("SmsSid") or "")


@router.post("/sms")
async def sms(request: Request):
    p = await _verified(request, "sms")
    if p is None:
        return Response("not a verified request from Twilio", status_code=403)
    from products import tools as _TL
    p = _TL.normalized(p)   # Sasha 344 · a list row's tap as its exact title + id (never Twilio's joined title + description)
    channel, sender = _channel_and_number(p.get("From", ""))
    body, sid = p.get("Body", ""), provider_id(p)
    if not sid:
        return Response("no message id", status_code=400)
    p = {**p, "_message_id": sid}   # Sasha 374 · CR 186 (a): the provider's id, read ONCE here and carried — every reader reads p["_message_id"]
    if channel != "whatsapp" or not sender:
        return await _sms(p, channel, sender, body, sid)   # an SMS: answered in-band, exactly as before (a 503 is Twilio's retry)
    # Sasha 379a · A WHATSAPP MESSAGE IS ACKNOWLEDGED AT ONCE (empty TwiML), and its ONE decision runs after it, in the background —
    # AgAPI first, then the router — replying by REST. Found live (12 Nov 14:48, "es"): AgAPI → AD took ~19 s, Twilio gave up at 15 s and
    # posted the same message to a fallback (an old service, retired since) that answered it again. Twilio never waits on Sasha now, so
    # no fallback can fire, and the message has ONE answer.
    from . import guest_whatsapp as _GWk, wa_working as WK
    held = sid if WK.start(_GWk.wa_key(sender), sid) else None   # Sasha 350 · the dots, from here until its reply leaves
    t = asyncio.ensure_future(_whatsapp(p, channel, sender, body, sid, held))
    _INBOUND.add(t)
    t.add_done_callback(_INBOUND.discard)
    if ACK_WAIT_S:   # tests only: see the message's outcome before the answer (production answers Twilio at once)
        await asyncio.wait({t}, timeout=ACK_WAIT_S)
    return _twiml()


#: Sasha 379a · how long the webhook waits for a WhatsApp message's work before it answers Twilio. Production: 0 (at once — Twilio's
#: 15 s can never pass). Tests set it to see the outcome before the answer; it never changes WHAT is answered, or how (always REST).
ACK_WAIT_S = 0.0
_INBOUND: set = set()   # the WhatsApp messages being worked on (held so they finish; never awaited by the webhook's answer)


async def settled() -> None:
    """Every WhatsApp message being worked on, finished (tests; a graceful shutdown)."""
    while True:
        pending = [t for t in list(_INBOUND) if not t.done()]
        if not pending:
            return
        await asyncio.gather(*pending, return_exceptions=True)


async def _whatsapp(p: dict, channel: str, sender: str, body: str, sid: str, held: Optional[str]) -> None:
    """Sasha 379a · THE WhatsApp message's ONE decision and ONE answer, after Twilio has been answered: _sms as before (AgAPI's inbound
    first — CR 118/186 — then Sasha's own paths); whatever it would have said in-band goes by REST instead (reply_by_rest). Its failure
    is TOLD (Sasha 357), never dropped."""
    from . import wa_working as WK
    try:
        r = await _sms(p, channel, sender, body, sid)
        await reply_by_rest(p, sender, said_in(r))
    except Exception as e:   # Sasha 357 · THE boundary: a WhatsApp message that failed is TOLD, never dropped (inbound_outcome)
        from . import guest_whatsapp as _GWo, inbound_outcome as OC
        line = OC.words_for(e, body, where="the webhook")
        ch = None
        try:
            ch = await _GWo.STORE.channel_for(_GWo.wa_key(sender)) if _GWo.STORE is not None else None
        except Exception:
            pass   # the record is what failed: the line is still said (its cause is already named)
        await OC.record((ch or {}).get("account_id"), line)
        try:
            await reply_by_rest(p, sender, [line])
        except Exception as e2:
            log.error("[inbound_phone] the failed line couldn't be sent either: %s", type(e2).__name__)
    finally:
        if held:
            WK.settle(held)   # its answer has left (a guest's background turn keeps the hold until its own reply leaves: deliver)


async def _after_ad(sender: str, got: dict) -> str:
    """Sasha 379b · AgAPI took the message (CR 192). AD answered from Kanoe's number → that IS its one answer, kept on Sasha's ONE record
    (Sasha 349: the tool that spoke last). AD closed to this number (outside its beta) → AgAPI writes nothing: said here, once."""
    ad = got.get("ad")
    if not ad:
        return ""
    from products import diligence as DG
    from . import guest_whatsapp as GW
    if ad == "closed":
        return GW._twiml_message(DG.CLOSED)
    try:
        ch = await GW.STORE.channel_for(GW.wa_key(sender)) if GW.STORE is not None else None
        if ch and ch.get("account_id"):
            from agapi import s2_memory as MEM
            await MEM.record(ch["account_id"], MEM.message("out", "wa", "[Applied Diligence answered on Kanoe's number]", "diligence"))
    except Exception as e:   # the record unread: AD's answer has gone regardless
        log.warning("[inbound_phone] AD's answer not kept on the record: %s", type(e).__name__)
    return ""


async def for_ad(sender: str, p: dict) -> dict:
    """Sasha 379b · CR 192 · what AD may need, on the ONE call (never a second one): the message's files (Twilio's media URLs), the
    message it answers, and — for a linked guest — their own Kanoe email (CR 165: AgAPI offers it, "Is this you?", to link AD)."""
    from products import diligence as DG, whatsapp as PW
    from . import guest_whatsapp as GW
    out: Dict[str, Any] = {}
    files = [{"url": m["url"], "type": m.get("type") or ""} for m in PW._media(p) if str(m.get("url") or "").startswith("http")]
    if files:
        out["media"] = files
    if p.get("OriginalRepliedMessageSid"):
        out["replied_to"] = p["OriginalRepliedMessageSid"]
    try:
        ch = await GW.STORE.channel_for(GW.wa_key(sender)) if GW.STORE is not None else None
        email = await DG._account_email(ch.get("account_id")) if ch else None
        if email:
            out["account_email"] = email
    except Exception as e:   # the record unread: the message still goes to AgAPI, once — without the email
        log.warning("[inbound_phone] the guest's email wasn't read for AgAPI's call: %s", type(e).__name__)
    return out


def said_in(r: Any) -> List[str]:
    """What a TwiML answer would have said: its <Message> texts, unescaped. A non-2xx (a store that failed) is logged — the message is
    AgAPI's record already (CR 118), and Twilio, answered at once, has nothing to retry."""
    import re
    from xml.sax.saxutils import unescape
    if not isinstance(r, Response):
        return []
    if r.status_code >= 300:
        log.error("[inbound_phone] a WhatsApp message's own record failed (HTTP %s) — AgAPI's record holds it", r.status_code)
        return []
    xml = r.body.decode("utf-8", "replace") if isinstance(r.body, (bytes, bytearray)) else str(r.body)
    return [unescape(m) for m in re.findall(r"<Message>(.*?)</Message>", xml, re.S)]


async def reply_by_rest(p: dict, sender: str, lines: List[str]) -> None:
    """Sasha 379a · the in-band answer, sent by REST from the number they wrote to (GW.SENDER — the ONE sender; recorded on the
    conversation by deliver when the number is linked)."""
    if not lines:
        return
    from . import guest_whatsapp as GW
    frm = _channel_and_number(p.get("To", ""))[1] or ""
    try:
        ch = await GW.STORE.channel_for(GW.wa_key(sender)) if GW.STORE is not None else None
    except Exception as e:   # the record is what failed (Sasha 357): the line still goes — to the number that just wrote
        log.warning("[inbound_phone] the channel wasn't read for the reply (%s) — sent to the number that wrote", type(e).__name__)
        ch = None
    for line in lines:
        if ch:
            await GW.deliver(ch, frm, GW.Out().text(line), NOW())
        else:
            await GW.answer_who_wrote(frm, sender, line)


async def _sms(p: dict, channel: str, sender: Optional[str], body: str, sid: str):
    if channel == "whatsapp" and sender:
        # Sasha 285 · CR 118 (b) · ONE WHATSAPP PATH: AgAPI's ONE inbound op FIRST — a venue's reply to Kanoe's number lands on ITS booking
        # record there. Sasha 294 · for EVERY sender, guests too (Tyler is one: his "investigate …" must reach AgAPI's classifier, CR 127's
        # door to Applied Diligence), with Twilio's MessageSid. Matched → AgAPI has it; nothing here answers it. Unmatched → the guest flow
        # and the paths below, exactly as before. A Twilio retry is decided ONCE: AgAPI is asked on the first delivery only, and its
        # verdict is kept (guest_message_steps: agapi_took, Sasha 355) — a retry of a message AgAPI took stops here; any other retry goes on.
        from . import guest_whatsapp as GW
        from agapi import venue_submit as VS
        from products import tools as TL
        to = TL.switched_to(p)
        if to:   # Sasha 383 · CR 202 · an explicit switch (keyword, tool row, back row): AgAPI's record knows BEFORE its inbound reads this
            from products import space as SPC
            w_tok = VS.WA.set({"wa_id": sender, "message_id": sid})
            try:
                await SPC.conversation_switched(to)
            finally:
                VS.WA.reset(w_tok)
        tap = TL.switch_tap(p)
        ad_tap = tap is not None and tap[0] == "tool" and TL.product_of(tap[1]) == "diligence"
        if tap is not None and not ad_tap:   # Sasha 344 · the ONE switch: "← Everything I can do" / one of SASHA's own tools' rows —
            pass                             # hers (the guest flow below answers it), never AgAPI's door
        elif await GW.first_step(sid, "agapi_in"):   # Sasha 355 · each step of THIS message once, in its own record (sql/058)
            # Sasha 379b · CR 192 · AgAPI decides WHOSE message this is ONCE, on this call, from AD's own reading — the Due diligence row
            # reaches it as AD's own word (AD then asks its own question, and its answer is AD's). Everything AD may need goes on THIS call.
            got = await VS.whatsapp_inbound(sender, tap[1]["word"] if ad_tap else body, message_id=sid, guest=await GW.linked(sender),
                                            twilio=p, **(await for_ad(sender, p)))
            owner = VS.inbound_owner(got)   # Sasha 394 · CR 206 · THE one decision of whose message this is
            from . import redeliver as RD
            if owner == VS.UNDECIDED:   # "deliver again": nothing of Sasha's answers it — its step released, delivered again later
                await GW.release_step(sid, "agapi_in")
                await RD.hold(sid, p, got.get("why"))
                return None
            await RD.done(sid)   # decided (a redelivery that's now decided ends here)
            if owner == VS.AGAPI:
                await GW.first_step(sid, "agapi_took")
                return _twiml(await _after_ad(sender, got))
            if isinstance(got.get("conversation_role"), dict):   # AgAPI's answer, passed on as it came: the router reads it (TL.route)
                p = {**p, "_conversation_role": got["conversation_role"]}
        elif await GW.step_done(sid, "agapi_took"):   # a retry of a message AgAPI took: it stops here, nothing else answers it
            return _twiml()
    if channel == "whatsapp":
        # S-75 · a GUEST on a guest number (the sandbox's, SASHA_GUEST_WHATSAPP_TO): linked → their booking turn; "LINK
        # 123456" → linking; anyone else → one fixed sentence. None (every other number, or a venue): the code below,
        # byte for byte — a venue is never answered.
        from . import guest_whatsapp as GW
        from agapi import venue_submit as VS
        # Sasha 265 · item 4 (CR 99 §4d): THIS message passed the webhook's signature check (Twilio's X-Twilio-Signature, above — the
        # provider Sasha's WhatsApp actually arrives through): its sender and message id may sign the person's yes to a read-back
        # (approvals.in_app_tap, session kind "whatsapp"). Set for this message's handling only.
        wa_tok = VS.WA.set({"wa_id": sender, "message_id": sid})
        try:   # Sasha 357 · a failure here (the database) reaches the webhook's ONE outcome above: told, never an empty answer
            inner = await GW.dispatch(p, lambda n: STORE.calls_for_number(n, NOW() - MATCH_WINDOW))   # a venue we called? (yes/no)
        finally:
            VS.WA.reset(wa_tok)
        if inner is not None:
            return _twiml(inner)
    now = NOW()
    try:
        call, held = await reply_call(sender, body, now)   # Sasha 401 · the ONE rule — never the latest call to this number
        if call is None and channel == "sms" and body:
            # Sasha 118 · a venue texting from a number Sasha did not call (the manager's mobile): matched by what it says
            from . import written as W
            if await W.file(sid, "sms", sender, None, body, now):
                return _twiml()
        row = {"provider_id": sid, "channel": channel, "from_key": PT.number_key(sender) if sender else "unknown",
               "to_number": _channel_and_number(p.get("To", ""))[1] or None,
               "body_text": body, "call_id": str(call["call_id"]) if call else None,
               "trip_item_id": str(call["trip_item_id"]) if call else None, "received_at": now}
        fresh = await STORE.put(row)
        if fresh and call:
            await _read_sms(row, call, body, now)
        elif fresh and held:   # held (this row, unattached) and said to each person it might be for
            from . import one_booking as OB
            await OB.say_held(held[0], held[1])
    except StorageUnavailable as e:
        log.error("[inbound_phone] %s %s not recorded: %s", channel, sid, e.detail)
        return Response(e.detail, status_code=503)   # non-2xx: Twilio retries, nothing is lost
    return _twiml()   # never an automatic reply


async def _read_sms(row: dict, call: dict, body: str, now: datetime) -> None:
    from . import followup as FU, stop as S
    brief = call.get("brief") or {}
    if S.STOP_STORE is not None and S.detect(body):
        await S.on_venue_words(brief.get("venue_ids"), row["channel"], row["from_key"], body,
                               {"provider_id": row["provider_id"], "call_id": row["call_id"]}, now)
        return
    if await STORE.cancel_pending(row["trip_item_id"]):
        # Sasha 99 · the venue answering Sasha's cancellation: cancelled only if their words say so
        from .cancel_routes import cancel_reading, _record
        r = cancel_reading(body)
        await STORE.set_reading(row["provider_id"], {**r, "about": "cancellation"})
        await _record(str(call.get("account_id")), str(row["trip_item_id"]), "phone", r, body,
                      f"their {row['channel']} reply to Sasha's cancellation: {r['why']}", now)
        return
    o = (brief.get("followup") or {}).get("request") or await STORE.request_of(row["trip_item_id"])
    if not isinstance(o, dict):
        return
    r = FU.reply_reading(body, o)
    await STORE.set_reading(row["provider_id"], r)
    status = {"confirmed": "confirmed", "proposed": "proposed", "declined": "unclear"}.get(r["result"])
    if status:
        await STORE.outcome(row["trip_item_id"], status, "confirmed" if status == "confirmed" else "unclear", body, now, row["channel"])
    log.info("[inbound_phone] %s %s on reservation %s read as %s", row["channel"], row["provider_id"], row["trip_item_id"], r["result"])


@router.post("/voice")
async def voice(request: Request):
    p = await _verified(request, "voice")
    if p is None:
        return Response("not a verified request from Twilio", status_code=403)
    sender, sid = p.get("From", ""), p.get("CallSid")
    now = NOW()
    try:
        call, held = await reply_call(sender, None, now)   # Sasha 401 · a voicemail: the only booking it can answer, else held
        fresh = await STORE.put({"provider_id": sid, "channel": "voicemail", "from_key": PT.number_key(sender) if sender else "unknown",
                         "to_number": p.get("To"), "body_text": None, "call_id": str(call["call_id"]) if call else None,
                         "trip_item_id": str(call["trip_item_id"]) if call else None, "received_at": now})
        if fresh and held:
            from . import one_booking as OB
            await OB.say_held(held[0], held[1])
    except StorageUnavailable as e:
        log.error("[inbound_phone] call %s not recorded: %s", sid, e.detail)
    es, en = _GREETING
    cb = escape(f"{public_base()}/api/booking/twilio/recording")
    return _twiml(f'<Say language="es-ES">{escape(es)}</Say><Say language="en-GB">{escape(en)}</Say>'
                  f'<Record maxLength="120" playBeep="true" recordingStatusCallback="{cb}" recordingStatusCallbackMethod="POST"/>'
                  f'<Say language="es-ES">Gracias.</Say>')


@router.post("/recording")
async def recording(request: Request):
    p = await _verified(request, "recording")
    if p is None:
        return Response("not a verified request from Twilio", status_code=403)
    sid, url = p.get("CallSid"), p.get("RecordingUrl")
    if not (sid and url):
        return Response("no call or recording", status_code=400)
    try:
        secs = int(p.get("RecordingDuration") or 0) or None
        if not await STORE.set_recording(sid, url, secs):
            log.error("[inbound_phone] a recording for unknown call %s: %s", sid, url)
    except StorageUnavailable as e:
        return Response(e.detail, status_code=503)
    return Response("", status_code=204)


async def reply_call(sender: Optional[str], words: Optional[str], now: datetime):
    """Sasha 401 · the booking call a reply from this number answers — (call, None) by the ONE rule; (None, (candidates, why)) when several
    fit (held and said); (None, None) when no booking was called at this number."""
    from . import one_booking as OB
    if not sender:
        return None, None
    cands = await STORE.calls_for_number(sender, now - MATCH_WINDOW)
    if not cands:
        return None, None
    got, why, ok = OB.reply_for(cands, words, now, key=lambda c: str(c.get("trip_item_id") or c.get("call_id")))
    return (got, None) if ok else (None, (cands, why))


# ── Sasha 90 (a) · a written confirmation EMAILED to Sasha's own address after a call ─────────────────────────────

WRITTEN_WINDOW = timedelta(days=14)


def _surname(brief: Mapping[str, Any]) -> str:
    words = str(brief.get("name") or "").split()
    return words[-1] if words else ""


async def match_written(subject: Optional[str], text: Optional[str], now: datetime) -> Optional[dict]:
    """The booking call an email to Sasha's own address is about — by HER reference (K-XXXX) when it is quoted, else by
    the guest's surname when exactly one recent call asked for a confirmation under it. Never by guessing: two
    candidates, or none, is None (the mail is quarantined, as before)."""
    import re
    hay = f"{subject or ''}\n{text or ''}"
    calls = [c for c in await STORE.booking_calls_since(now - WRITTEN_WINDOW) if (c.get("brief") or {}).get("sasha_email")]
    from .one_booking import decide   # Sasha 401 · the ONE rule (it took the newest call when several named the surname)
    by_ref = [c for c in calls if (c["brief"].get("own_reference") or "") and re.search(rf"\b{re.escape(c['brief']['own_reference'])}\b", hay, re.I)]
    by_name = [c for c in calls if len(_surname(c["brief"])) >= 3 and re.search(rf"\b{re.escape(_surname(c['brief']))}\b", hay, re.I)]
    got, _, ok = decide([("Sasha's reference", by_ref), ("the guest's surname", by_name)], key=lambda c: str(c["trip_item_id"]))
    return got if ok else None


async def on_written_email(provider_id: str, sender: Optional[str], subject: Optional[str], text: Optional[str], now: datetime) -> bool:
    """File a venue's email to Sasha's address on the booking it confirms, and read it like an SMS. False: not matched."""
    call = await match_written(subject, text, now)
    if call is None:
        return False
    key = "sha256:" + hashlib.sha256(sender.strip().lower().encode()).hexdigest() if sender else "unknown"   # the sender, hashed
    row = {"provider_id": provider_id, "channel": "email", "from_key": key,
           "to_number": None, "body_text": text, "call_id": str(call["call_id"]), "trip_item_id": str(call["trip_item_id"]),
           "received_at": now}
    if await STORE.put(row) and text:
        await _read_sms(row, call, text, now)
    return True


def status() -> dict:
    """For /api/booking/health: can Sasha's number receive? Never a secret, never the token."""
    return {"number": os.getenv("SASHA_PHONE_NUMBER") or None, "webhooks_verifiable": bool(os.getenv("TWILIO_AUTH_TOKEN", "").strip()),
            "account_set": bool(os.getenv("TWILIO_ACCOUNT_SID", "").strip())}


__all__ = ["router", "signature_ok", "MemoryInboundStore", "PostgresInboundStore", "status", "public_base"]
