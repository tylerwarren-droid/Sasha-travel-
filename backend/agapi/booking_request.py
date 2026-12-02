"""Sasha 436 · THE BOOKING REQUEST HAS ONE OWNER — built once, a retry resends it, its terms are never derived twice.

Found (Sasha 434, the sandbox booking of 1 Dec 19:16): after an instructed booking went unsent (the contract package refused it before
the transport — CR's fix is 1.129.0), her retry sent approvals.mandate with scope.booking {} and asked "for how many, which day, and what
time?" again. Everything the booking request WAS had been torn down before anyone knew whether it was sent:
  · venues._act closed THIS request's words (request_closed) before the send — the retry's said_terms read only "yes": {};
  · venues._finish popped the held booking (_HELD) before the send — the retry's book_venue found "nothing waiting for a yes";
  · and every send was given a fresh random Idempotency-Key by the builder, so AgAPI could never tell a resend from a new booking.
The retry then rebuilt the request from the new turn (said_terms → approvals.mandate → venue.prepare_booking), never from the original.

THE OWNER: the held booking (venues._HELD[account]) carries its request, built ONCE at the send from the prepared booking and the
instruction's mandate:  {"body": venue.submit_booking's input, "idempotency_key", "terms": {party, date, time}}. The body is the ONLY
source of what is sent; the terms are the prepared booking's (AgAPI binds them to prepared_id + mandate_id) — never re-read from words.
  · sent → AgAPI answered (an act, a refusal, a timeout that may have acted): settled — the held booking and THIS request's words close.
  · NOT SENT (nothing reached AgAPI, or AgAPI acted on nothing: UNSENT) → the held booking stays, its request open: the person's retry
    (hold_venue / book_venue, the same booking) RESENDS THIS REQUEST — the same bytes, the same Idempotency-Key. No second prepare, no
    second mandate, no term derived again.
  · Not a retry: another venue, a term THIS turn's words name differently, or the instruction's mandate expired (MANDATE_S) — settled,
    and a new request starts (its terms its own, asked if not said).
  · Never a booking made twice (KANOE SCALE, 20 Nov): an answer that might have acted (timeout, unreachable, outcome_unknown, upstream_*)
    is NEVER resent — it settles as before and is said as it is."""
from __future__ import annotations

import json
import secrets
import time
from typing import Any, Dict, Optional

#: Codes that say AgAPI acted on NOTHING — the request never reached it (the contract package refused to build it; no key here; no end
#: user; AgAPI's own "wait" held it) or AgAPI refused it before any act. Only these keep the request open for a resend.
UNSENT = frozenset({"approval_required", "unknown_operation", "not_configured", "no_end_user", "rate_limited", "version_unsupported"})

MANDATE_S = 30 * 60   # agapi_mandate.BOOKING_MIN: the instruction approves its ONE booking for 30 minutes — after that, a new request


def _key() -> str:
    return manage_key("submit")


def manage_key(what: str) -> str:
    """P124 (CR, agapi #222: the venue acts dedupe by key) · a change's or a cancel's OWN key, made ONCE with its read-back and kept on
    what's held: the read-back, the approved send and every retry carry it (AgAPI never stores a read-back for replay). A new read-back
    is a new request, with a new key. what: "submit" | "change" | "cancel" (the submit's own request key is made here too)."""
    return f"v{what}_" + secrets.token_hex(16)


def body_of(held: Dict[str, Any], end_user: str) -> Dict[str, Any]:
    """venue.submit_booking's input for THIS held booking: the prepared booking, the instruction's mandate, the route and the person's
    choices on it. Nothing else — party / date / time are AgAPI's, on prepared_id and mandate_id."""
    route = {"route": "call"} if held.get("rung") == "agapi_call" else {}
    picked = {"choices": dict(held["choices"])} if held.get("choices") else {}   # Sasha 329 · CR 161 · the person's answer, on THIS booking
    return {"end_user": end_user, "prepared_id": held["prepared_id"], "mandate_id": held["mandate_id"], **route, **picked}


def request(held: Dict[str, Any], end_user: str) -> Dict[str, Any]:
    """THE ONE builder: held's request, built once. The same body again is the same request (its key kept, the bytes as they were); a
    different body (the platform's answer added as choices) is a new request with its own key — AgAPI: same key + other input = conflict."""
    body = body_of(held, end_user)
    got = held.get("request")
    if got and got["body"] == body:
        got.pop("unsent", None)   # sending it now: only THIS attempt's answer may mark it unsent again
        return got
    req = {"body": body, "idempotency_key": _key(), "built_at": time.time(),
           "terms": {"party": held.get("party"), "date": str(held.get("when") or "")[:10], "time": str(held.get("when") or "")[11:16]}}
    held["request"] = req
    return req


def unsent(err: Optional[Dict[str, Any]]) -> bool:
    """AgAPI acted on nothing: the request may be resent as it is."""
    return str((err or {}).get("code") or "") in UNSENT


def pending(held: Optional[Dict[str, Any]], now: Optional[float] = None) -> bool:
    """A built request that went unsent and whose instruction still stands: the one a retry resends."""
    req = (held or {}).get("request") or {}
    return bool(req.get("unsent")) and ((now or time.time()) - float(req.get("built_at") or 0)) < MANDATE_S


def fingerprint(req: Dict[str, Any]) -> str:
    """What reached the transport, as bytes (the replay test's measure): the body and its key."""
    return json.dumps({"body": req["body"], "idempotency_key": req["idempotency_key"]}, sort_keys=True, ensure_ascii=False)


__all__ = ["UNSENT", "MANDATE_S", "body_of", "request", "unsent", "pending", "fingerprint", "manage_key"]
