"""P269 · ONE-SHOT: register Sasha's AgAPI webhook endpoint (webhooks.register) on ONE AgAPI and put its signing secret straight into
Doppler — the secret is shown by AgAPI ONCE, in this response only, and this script never prints, logs or writes it anywhere else.
Run by Tyler, on his go, AFTER the receiver is deployed (its URL must answer):

    cd backend && doppler run --project sasha --config prd -- python -m scripts.agapi_webhook_register live
    cd backend && doppler run --project sasha --config prd -- python -m scripts.agapi_webhook_register sandbox

It registers {url: inbound_phone.public_base() + agapi_webhook.PATH, events: stay_door.EVENTS} with that AgAPI's key (agapi_route.client_for under using(<target>)) and
sets the secret on Doppler "sasha"/"prd" under agapi_webhook.SECRET[<target>] (Doppler syncs it to Railway). It prints only the endpoint
id (whe_…), the URL and the events. AgAPI allows 2 active endpoints per account and mode (W0): running it twice for one target uses both;
a third is refused (webhook_limit_reached). The Idempotency-Key is fixed per target and URL, so a retry of the same run is the same act."""
from __future__ import annotations

import asyncio
import hashlib
import subprocess
import sys


async def main(target: str) -> int:
    from agapi import agapi_route as AR, stay_door as SD
    from booking_signer import agapi_webhook as AW
    from booking_signer.inbound_phone import public_base   # Sasha's ONE public URL (Twilio's routes are built from it too)
    from kanoe_contract import OP
    if target not in AW.SECRET:
        print(f"usage: python -m scripts.agapi_webhook_register {'|'.join(AW.SECRET)}")
        return 2
    from agapi import venue_submit as VS
    with AR.using(target):   # the AgAPI named on the command line; agapi_route still chooses its (url, key)
        url, key = await AR.client_for(VS.FAMILY)
    if not key:
        print(f"⛔ no AgAPI key for {target} in this environment — run it under doppler run (nothing sent)")
        return 2
    hook = public_base() + AW.PATH
    idem = "whreg_" + hashlib.sha256(f"{target}|{hook}".encode()).hexdigest()[:40]
    r = await AR.post(url, key, OP.WEBHOOKS_REGISTER, {"url": hook, "events": list(SD.EVENTS)}, 20.0, idempotency_key=idem)
    if not r.get("ok"):
        e = r.get("error") or {}
        print(f"⛔ webhooks.register refused: {e.get('code')} ({(e.get('details') or {}).get('rule')}) — nothing set")
        return 1
    res = r.get("result") or {}
    secret = str(res.pop("secret", "") or "")
    if not secret.startswith("whsec_"):
        print(f"⛔ no whsec_ secret in the answer — nothing set; revoke {res.get('endpoint_id')} and run again")
        return 1
    set_ = subprocess.run(["doppler", "secrets", "set", AW.SECRET[target], "--project", "sasha", "--config", "prd", "--silent"],
                          input=secret.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    del secret
    print(f"registered {res.get('endpoint_id')} → {res.get('url')} for {res.get('events')}")
    print(f"{AW.SECRET[target]}: {'set on Doppler sasha/prd' if set_.returncode == 0 else '⛔ NOT set (doppler exit ' + str(set_.returncode) + ') — revoke ' + str(res.get('endpoint_id')) + ' and run again'}")
    return 0 if set_.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "")))
