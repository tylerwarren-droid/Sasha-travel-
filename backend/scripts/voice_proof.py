"""Sasha 321 · THE VOICE-AVATAR PROOF, after the deploy gate's verdict (never part of it): one booking at Kanoe's sandbox test venue Taverna Correo (AgAPI's own fixture: books by
email, captured, answers by itself; the Sasha Test Venue form lives on Sasha's production host, which AgAPI's sandbox refuses an end user
with no venue access, 1 Nov) on the voice avatar's path (voice_turn.turn — what /api/voice/conductor calls), through the REAL AgAPI SANDBOX — no saved answers — by a scratch TEST
guest (a test person's acts go to the sandbox; nothing reaches a real venue, the sandbox captures every send). Prints AgAPI's act id.
A failure is printed, never a failed deploy: the sandbox being down must not block production. SASHA_GATE_VOICE_PROOF=off skips it.
    gate.py calls run(original_call) after its verdict, with AgAPI's real sender (the gate's fake is put back after).
    Sasha 433 · it RETURNS what happened — {"booked": True, "act_id"} only when AgAPI made an act; otherwise {"booked": False, "why"} —
    and the gate records exactly that: a proof that booked nothing is recorded as a failure, never as a run.
    Sasha 437 · ONE FORCED FIRST FAILURE, here in the proof (never a flag in the product): the guest's first venue.submit_booking is
    held back AT THE TRANSPORT (agapi_route.post) with approval_required — AgAPI acted on nothing, as on 1 Dec 19:16 — so the retry path
    runs for real: her "try again?", the guest's bare yes, the SAME request resent. The proof passes only when the retry put the same
    Idempotency-Key on the wire and AgAPI made exactly one act. (It proves Sasha's half — one key, one act; whether AgAPI would dedupe
    a second send of that key is AgAPI's, not exercised here.)"""
from __future__ import annotations

import os
import secrets


async def run(real_call, real_engine=None) -> dict:
    if os.getenv("SASHA_GATE_VOICE_PROOF", "on").strip().lower() == "off":
        print("voice proof: SKIPPED (SASHA_GATE_VOICE_PROOF=off)")
        return {"booked": False, "why": "skipped (SASHA_GATE_VOICE_PROOF=off)"}
    from agapi import venue_submit as VS
    from booking_signer import guest_accounts as GA, ops, voice_turn as VT
    from agapi.booking_rules import booking_rules as BR
    from scripts.core_suites import _book_by_voice
    from agapi import venue_truth as VTR
    fake, VS.CALL = VS.CALL, real_call   # the real AgAPI for this proof only (a test person → the sandbox)
    from agapi import agapi_route as AR
    from kanoe_contract import OP
    real_post, keys = AR.post, []

    async def first_held_back(url, key, op, body, timeout, **kw):   # Sasha 437 · the forced first failure (see above)
        if op == OP.VENUE_SUBMIT_BOOKING:
            keys.append(kw.get("idempotency_key") or AR._ACT_KEY.get())
            if len(keys) == 1:
                return {"ok": False, "error": {"code": "approval_required",
                                               "message": "voice proof: the first submit held back before the transport; nothing sent"}}
        return await real_post(url, key, op, body, timeout, **kw)
    AR.post = first_held_back
    fake_engine = VTR.CALL
    if real_engine is not None:   # and AgAPI's real venue read (the gate's stand-in reads only saved sites)
        VTR.CALL = real_engine
    g, why = await GA.create_guest("voice-proof")
    if not g:
        VS.CALL, VTR.CALL, AR.post = fake, fake_engine, real_post
        print(f"voice proof: ⚠ no scratch guest ({why}) — not run")
        return {"booked": False, "why": f"no scratch guest ({why})"}
    a = g["account_id"]
    outcome: dict = {"booked": False, "why": "not run"}
    try:
        assert await VS.target(a) == "sandbox", "a scratch guest must book on the sandbox"
        from booking_signer import test_identity as TI   # Sasha 386 · the ONE test source: the sandbox's own range AND NANP fiction
        guest = TI.sandbox_guest(secrets.randbelow(100))   # never a STOP
        made, seen = await _book_by_voice(a, ("Book a table for two at Taverna Correo in Madrid on Saturday at 9pm, please.",),
                                          VT, BR, contact=f"Proof Guest {guest}")
        tyler = any("hand this to Tyler" in x for x in seen)
        for m in made:
            print(f"voice proof: {'✅' if not tyler else '⚠'} AgAPI act {m.get('act_id')} · {m.get('venue')} · state {m.get('state')} (sandbox)")
        if not made:
            print(f"voice proof: ⚠ no AgAPI act — {' | '.join(seen)[-200:]}")
        acts = [m.get("act_id") for m in made if m.get("act_id")]
        same = len(keys) >= 2 and len(set(keys)) == 1
        print(f"voice proof: forced first failure → {len(keys)} submit(s), "
              f"{'the SAME Idempotency-Key each time ✅' if same else '⚠ the retry did not resend the same request'} · {len(acts)} act(s)")
        if acts and same and len(acts) == 1:
            outcome = {"booked": True, "act_id": acts[0], "handed_to_tyler": tyler, "retry": {"submits": len(keys), "same_key": True}}
        elif acts:
            outcome = {"booked": False, "why": f"booked, but the retry path failed: {len(keys)} submit(s), same key {same}, {len(acts)} act(s)"}
        else:
            outcome = {"booked": False, "why": ("no AgAPI act: " + " | ".join(seen))[-300:]}
    except Exception as e:
        print(f"voice proof: ⚠ {type(e).__name__}: {e}")
        outcome = {"booked": False, "why": f"{type(e).__name__}: {e}"[:300]}
    finally:
        VS.CALL, VTR.CALL, AR.post = fake, fake_engine, real_post
        s, _ = await ops.ADMIN("DELETE", f"/admin/users/{a}", {})
        print(f"voice proof: scratch guest {a[:8]} deleted (HTTP {s})")
    return outcome
