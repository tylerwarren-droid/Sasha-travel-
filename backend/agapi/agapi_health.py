"""Sasha 261 · AN AGAPI OUTAGE, NAMED (rows 897/900: from 16:59 UTC on 13 Oct the sandbox key's monthly budget was spent — every
paid AgAPI call answered 402 budget_exhausted — and she said "didn't work", or offered a bank statement in its place). AgAPI is
Kanoe's own service, and when IT is out the person is told so in one plain line, and the founder is told by email — the way
model_health names the model's credit. In ONE place, used by the one transport (agapi_route.post) every family's client calls:

  kind_of(envelope)   "limit" (402 budget_exhausted, 429 rate_limited) | "slow" (a timeout, AgAPI unreachable) | None
  note(kind, …)       recorded on the tool call in progress (watching) + ONE email to the founder, at most once an hour per process
  watching()          sasha.turn's window around one tool: the outages its AgAPI calls met (the turn says voice.outage_line)

A venue's own upstream being down (upstream_unreachable) is NOT an AgAPI outage — that's the venue, said by its tool as before."""
from __future__ import annotations
import sasha_clock as _CLOCK  # Sasha 431 · the one clock

import contextvars
import hashlib
import logging
import os
import time
from datetime import datetime, timezone
from typing import List, Optional

log = logging.getLogger("agapi_health")

LIMIT, SLOW = "limit", "slow"
_KINDS = {"budget_exhausted": LIMIT, "rate_limited": LIMIT, "timeout": SLOW, "unreachable": SLOW}
ALERT_EVERY_S = 3600
_LAST: dict = {}
SEND = None   # tests replace it: (msg) → {"sent": bool, "why": str}
_SEEN: contextvars.ContextVar = contextvars.ContextVar("agapi_outages", default=None)
#: Sasha 325 · the email says WHICH outage it was (Tyler, 2 Nov: "budget is spent or rate-limited (402/429)" told him neither)
OUTAGE_WORDS = {"rate_limited": "AgAPI's per-minute rate limit (429) — too many calls in one minute; the key's budget is fine and it clears by itself within a minute",
                "budget_exhausted": "the key's monthly budget is spent (402)",
                LIMIT: "the key's budget is spent (402) or its per-minute rate limit was hit (429)",
                SLOW: "it didn't answer in time / was unreachable"}
SUBJECT = {"rate_limited": "too many calls a minute (429)", "budget_exhausted": "the key's budget is spent (402)",
           LIMIT: "the key's budget or rate limit", SLOW: "it isn't answering"}
FIX = {"rate_limited": "To fix: nothing to raise — find what is calling AgAPI so often (its op is above); the limit clears within a minute.",
       "budget_exhausted": "To fix: raise the key's budget (AgAPI's signed admin action).",
       LIMIT: "To fix: raise the key's budget (AgAPI's signed admin action), or find what is calling AgAPI so often.",
       SLOW: "To fix: check the AgAPI service on Railway."}


def kind_of(env: dict) -> Optional[str]:
    """An AgAPI answer (or the transport's own envelope) → the outage it is, else None."""
    if not isinstance(env, dict) or env.get("ok"):
        return None
    return _KINDS.get(str((env.get("error") or {}).get("code") or ""))


class watching:
    """with watching() as seen: r = await run(...) — `seen` is the outages the tool's AgAPI calls met (kinds, in order)."""

    def __enter__(self) -> List[str]:
        self.seen: List[str] = []
        self.tok = _SEEN.set(self.seen)
        return self.seen

    def __exit__(self, *exc):
        _SEEN.reset(self.tok)
        return False


def key_print(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:12] if key else "unset"


async def note(kind: str, op: str, url: str, key: str, code: Optional[str] = None) -> dict:
    """An outage met: on the tool call in progress, and the founder told — at most once an hour (per process). Awaited."""
    seen = _SEEN.get()
    if seen is not None:
        seen.append(kind)
    now = time.time()
    if now - _LAST.get("at", 0) < ALERT_EVERY_S:
        return {"sent": False, "why": "already told within the hour"}
    _LAST["at"] = now
    from app.services import model_health as MH
    to = await MH._founder_address()
    where = f"{op} on {url.split('//')[-1].split('/')[0]}"
    what = OUTAGE_WORDS.get(code or "", OUTAGE_WORDS[kind])   # Sasha 325 · which it was, in one sentence (never "402/429")
    if not to:
        log.error("[agapi_health] AGAPI OUTAGE (%s: %s) — no founder address to tell", where, kind)
        return {"sent": False, "why": "no founder address"}
    at = _CLOCK.real_now(timezone.utc).strftime("%d %b %Y %H:%M UTC")
    msg = {"from": os.getenv("SASHA_EMAIL_FROM", "").strip(), "to": to,
           "subject": "Sasha can't reach AgAPI — " + SUBJECT.get(code or "", SUBJECT[kind]),
           "text": "\n".join([
               f"At {at} one of Sasha's AgAPI calls failed: {what}.",
               f"Where it was seen: {where}. Key fingerprint (sha256): {key_print(key)} — the key itself is never sent.",
               "", "People are being told plainly that it can't be done right now; nothing is sent or booked on their behalf.",
               "", FIX.get(code or "", FIX[kind]),
               "You'll hear at most once an hour.", "", "— Sasha's health check"])}
    try:
        if SEND is not None:
            r = await SEND(msg)
        else:
            from booking_signer import live_events as LE
            r = await LE.send_email(msg)
    except Exception as e:
        r = {"sent": False, "why": type(e).__name__}
    log.error("[agapi_health] AGAPI OUTAGE (%s: %s) — founder told: %s", where, kind, r)
    return r


__all__ = ["LIMIT", "SLOW", "kind_of", "watching", "note", "key_print", "ALERT_EVERY_S"]
