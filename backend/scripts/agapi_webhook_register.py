"""P269 · P284 · register Sasha's AgAPI webhook endpoint (webhooks.register) on ONE AgAPI and put its signing secret straight into
Doppler — the secret is shown by AgAPI ONCE, in this response only, and this script never prints, logs or writes it anywhere else.
Run by Tyler, on his go, AFTER the receiver is deployed (its URL must answer):

    cd backend && doppler run --project sasha --config prd -- python -m scripts.agapi_webhook_register live    [--replace whe_…]
    cd backend && doppler run --project sasha --config prd -- python -m scripts.agapi_webhook_register sandbox [--replace whe_…]

It registers {url: inbound_phone.public_base() + agapi_webhook.PATH, events: stay_door.EVENTS + stay_door.JOB_EVENT} with that AgAPI's
key (agapi_route.client_for under using(<target>)) and sets the secret on Doppler "sasha"/"prd" under agapi_webhook.SECRET[<target>]
(Doppler syncs it to Railway, which restarts Sasha). It prints only endpoint ids (whe_…), the URL and the events.
P284 · AgAPI has NO update of an endpoint (only webhooks.register / webhooks.revoke) and allows 2 active per account and mode (W0): a
change of events is a NEW endpoint, then the old one revoked (--replace, its whe_ id from the earlier run's output) — so there are never
more than 2, and after the run there is 1. Safe to run again: the Idempotency-Key is fixed per target, URL and events, so the same run is
the same act (AgAPI replays its answer, no new endpoint), and revoking an endpoint already revoked is said and skipped. If the secret can't
be set, the NEW endpoint is revoked and the old one is left as it was."""
from __future__ import annotations

import asyncio
import hashlib
import subprocess
import sys


async def main(target: str, replace: str = "") -> int:
    from agapi import agapi_route as AR, stay_door as SD
    from booking_signer import agapi_webhook as AW
    from booking_signer.inbound_phone import public_base   # Sasha's ONE public URL (Twilio's routes are built from it too)
    from kanoe_contract import ERR, OP
    if target not in AW.SECRET or (replace and not replace.startswith("whe_")):
        print(f"usage: python -m scripts.agapi_webhook_register {'|'.join(AW.SECRET)} [--replace whe_…]")
        return 2
    from agapi import venue_submit as VS
    with AR.using(target):   # the AgAPI named on the command line; agapi_route still chooses its (url, key)
        url, key = await AR.client_for(VS.FAMILY)
    if not key:
        print(f"⛔ no AgAPI key for {target} in this environment — run it under doppler run (nothing sent)")
        return 2
    hook, events = public_base() + AW.PATH, list(SD.EVENTS) + [SD.JOB_EVENT]
    idem = "whreg_" + hashlib.sha256(f"{target}|{hook}|{','.join(events)}".encode()).hexdigest()[:40]

    async def revoke(eid: str) -> str:
        rv = await AR.post(url, key, OP.WEBHOOKS_REVOKE, {"endpoint_id": eid}, 20.0, idempotency_key="whrev_" + hashlib.sha256(
            f"{target}|{eid}".encode()).hexdigest()[:40])
        if rv.get("ok"):
            return f"revoked {eid}"
        e = rv.get("error") or {}
        return f"{eid} was already revoked" if e.get("code") == ERR.NOT_FOUND else f"⛔ {eid} NOT revoked: {e.get('code')}"

    r = await AR.post(url, key, OP.WEBHOOKS_REGISTER, {"url": hook, "events": events}, 20.0, idempotency_key=idem)
    if not r.get("ok"):
        e = r.get("error") or {}
        print(f"⛔ webhooks.register refused: {e.get('code')} ({(e.get('details') or {}).get('rule')}) — nothing set, nothing revoked")
        return 1
    res = r.get("result") or {}
    secret = str(res.pop("secret", "") or "")
    if not secret.startswith("whsec_"):
        if r.get("replayed"):   # this exact run happened before: its endpoint stands and its secret was set then
            print(f"already registered {res.get('endpoint_id')} → {res.get('url')} for {res.get('events')} (nothing new)")
            print(await revoke(replace) if replace and replace != res.get("endpoint_id") else "nothing to revoke")
            return 0
        print(f"⛔ no whsec_ secret in the answer — nothing set; {await revoke(str(res.get('endpoint_id')))}")
        return 1
    set_ = subprocess.run(["doppler", "secrets", "set", AW.SECRET[target], "--project", "sasha", "--config", "prd", "--silent"],
                          input=secret.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    del secret
    print(f"registered {res.get('endpoint_id')} → {res.get('url')} for {res.get('events')}")
    if set_.returncode != 0:   # the old endpoint stays as it was, with its own signing key; the new one goes
        print(f"⛔ {AW.SECRET[target]} NOT set (doppler exit {set_.returncode}) — {await revoke(str(res.get('endpoint_id')))}; run again")
        return 1
    print(f"{AW.SECRET[target]}: set on Doppler sasha/prd")
    print(await revoke(replace) if replace and replace != res.get("endpoint_id") else
          "nothing revoked (no --replace given): the earlier endpoint, if any, still stands — 2 of AgAPI's 2")
    return 0


def _args(argv: list) -> tuple:
    target = argv[1] if len(argv) > 1 else ""
    replace = argv[argv.index("--replace") + 1] if "--replace" in argv and argv.index("--replace") + 1 < len(argv) else ""
    return target, replace


if __name__ == "__main__":
    sys.exit(asyncio.run(main(*_args(sys.argv))))
