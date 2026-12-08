"""P269 · AgAPI → Sasha: THE WEBHOOK RECEIVER (spec/v1/04-product.md §4, W0–W7). AgAPI tells Sasha that an act ended (act.confirmed /
act.failed); the paid stay's door (agapi.stay_door.landed) tells the guest. P284 · and (v1.4, W7, opt-in) that a seat job a request of
Sasha's opened has ended (job.finished): the stay door's wait for that act asks it again and says its answer (stay_door.job_finished).
Nothing else is read from an event.

  W3  every delivery carries `AgAPI-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>`: checked over the RAW bytes, in
      constant time, and refused when t is more than 5 minutes old (vector W-3). Unsigned, malformed, mismatched or stale → 401, nothing read.
  W6  each AgAPI (live, sandbox) has its own endpoint and its own secret (webhooks.register shows it ONCE): the secret that verifies the
      body names the AgAPI — THE proof of which AgAPI sent it. P288 · the body's `mode` is NOT read for that: AgAPI writes config.MODE
      there, a constant "test" on every host (agapi_service/config.py MODE = "test"; webhooks.emit), so agapi-live's genuine ending of
      Tyler's paid stay (8 Dec 17:34:55Z) carried mode "test" and was refused as wrong_mode. An event acts only on a stay made on the
      AgAPI that signed it (stay_door: venue_submit.target of the account — the route that made the hold); another host's is ignored.
  ⛔  fails CLOSED: no secret configured → 503, nothing read. The secrets are env vars by NAME only (SECRET below), set by Tyler from the
      one-shot registration (scripts/agapi_webhook_register.py); never logged, never printed.
  W4  at least once, no order: the door tells each hold's ending once (its own record), so a repeat is answered 200 and does nothing.
      AgAPI couldn't be asked how the act stands → 503, so AgAPI delivers again (its back-off, 24 h).
  W5  a webhook is a notification, not proof: the door reads acts.status before anything is said.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import time
from typing import Any, Dict, Optional, Tuple

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

log = logging.getLogger("booking_signer.agapi_webhook")
PATH = "/api/booking/agapi/webhook"   # what webhooks.register is given (scripts/agapi_webhook_register.py)
router = APIRouter(prefix="/agapi", tags=["agapi"])

#: which AgAPI → the env var NAME of its endpoint's signing secret (agapi_route.ENDPOINTS' key names, the same pair)
SECRET = {"live": "SASHA_AGAPI_WEBHOOK_SECRET", "sandbox": "SASHA_AGAPI_TEST_WEBHOOK_SECRET"}
MODE = {"live": "live", "sandbox": "test"}   # W6 · the body's `mode` each AgAPI sends
TOLERANCE_S = 300                            # W3 · "reject if t is more than 5 minutes old" — the spec's own figure
HEADER = "AgAPI-Signature"
_SIG = re.compile(r"t=(\d+),v1=([0-9a-f]{64})")


class Refused(Exception):
    def __init__(self, status: int, rule: str):
        super().__init__(rule)
        self.status, self.rule = status, rule


def configured() -> Dict[str, str]:
    """{target: secret} for each AgAPI whose secret is set. Values are never returned to a caller outside this module's check."""
    return {t: os.getenv(v, "").strip() for t, v in SECRET.items() if os.getenv(v, "").strip()}


def verify(secret: str, header: Optional[str], raw: bytes, now: Optional[float] = None) -> Tuple[bool, Optional[str]]:
    """W3, as AgAPI's own rules.webhook_verify: (valid, reason) — malformed | mismatch | stale."""
    m = _SIG.fullmatch((header or "").strip())
    if not m:
        return False, "malformed"
    t = int(m.group(1))
    want = hmac.new(secret.encode("utf-8"), f"{t}.".encode("utf-8") + raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, m.group(2)):
        return False, "mismatch"
    if (now if now is not None else time.time()) - t > TOLERANCE_S:
        return False, "stale"
    return True, None


def open_(raw: bytes, header: Optional[str], now: Optional[float] = None) -> Tuple[str, Dict[str, Any]]:
    """→ (the AgAPI whose secret verified it, the event), or Refused."""
    secrets_ = configured()
    if not secrets_:
        raise Refused(503, "webhook_secret_not_configured")
    why = "unsigned" if not header else None
    for target, secret in secrets_.items():
        ok, why = verify(secret, header, raw, now)
        if ok:
            try:
                ev = json.loads(raw)
            except Exception:
                raise Refused(400, "bad_body") from None
            if not isinstance(ev, dict):
                raise Refused(400, "bad_body")
            if ev.get("mode") != MODE[target]:   # AgAPI's own label (a constant "test" today, P288): logged, never the proof
                log.info("[agapi_webhook] signed by %s's secret; the body says mode %s", target, str(ev.get("mode"))[:8])
            return target, ev
        if why == "stale":   # the MAC matched: it is this AgAPI's, only too old — never tried against the other secret
            break
    raise Refused(401, why or "unsigned")


async def receive(raw: bytes, header: Optional[str]) -> Tuple[int, Dict[str, Any]]:
    """The route's one call → (status, body). Logs the event and what was done — never a secret, an id of a person, or a number."""
    from agapi import stay_door as SD
    try:
        target, ev = open_(raw, header)
    except Refused as e:
        log.warning("[agapi_webhook] refused: %s", e.rule)
        return e.status, {"ok": False, "rule": e.rule}
    if ev.get("event") == SD.JOB_EVENT:   # P284 · a seat job of Sasha's ended (W7): its wait's act is asked again and said once
        try:
            done = await SD.job_finished(ev, target)
        except Exception as e:   # not handled (it is marked handled only once it is): AgAPI delivers it again (W4)
            log.warning("[agapi_webhook] %s not handled (%s): AgAPI delivers again", ev.get("event"), type(e).__name__)
            return 503, {"ok": False, "rule": "not_yet"}
        log.info("[agapi_webhook] %s (%s) → %s", ev.get("event"), done.get("state") or "-", done.get("why"))
        return 200, {"ok": True}
    try:
        done = await SD.landed(ev, target)
    except SD.NotYet as e:
        log.warning("[agapi_webhook] %s not told yet (%s): AgAPI delivers again", ev.get("event"), e)
        return 503, {"ok": False, "rule": "not_yet"}
    log.info("[agapi_webhook] %s → %s", ev.get("event"), done.get("why") or ("told " + str(done.get("kind"))))
    return 200, {"ok": True}


@router.post("/webhook")
async def agapi_webhook(request: Request):
    status, body = await receive(await request.body(), request.headers.get(HEADER))
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


__all__ = ["PATH", "router", "SECRET", "MODE", "TOLERANCE_S", "HEADER", "Refused", "configured", "verify", "open_", "receive"]
