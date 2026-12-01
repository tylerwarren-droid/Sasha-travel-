"""Sasha 321 · THE VOICE-AVATAR PROOF, after the deploy gate's verdict (never part of it): one booking at Kanoe's sandbox test venue Taverna Correo (AgAPI's own fixture: books by
email, captured, answers by itself; the Sasha Test Venue form lives on Sasha's production host, which AgAPI's sandbox refuses an end user
with no venue access, 1 Nov) on the voice avatar's path (voice_turn.turn — what /api/voice/conductor calls), through the REAL AgAPI SANDBOX — no saved answers — by a scratch TEST
guest (a test person's acts go to the sandbox; nothing reaches a real venue, the sandbox captures every send). Prints AgAPI's act id.
A failure is printed, never a failed deploy: the sandbox being down must not block production. SASHA_GATE_VOICE_PROOF=off skips it.
    gate.py calls run(original_call) after its verdict, with AgAPI's real sender (the gate's fake is put back after).
    Sasha 433 · it RETURNS what happened — {"booked": True, "act_id"} only when AgAPI made an act; otherwise {"booked": False, "why"} —
    and the gate records exactly that: a proof that booked nothing is recorded as a failure, never as a run."""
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
    fake_engine = VTR.CALL
    if real_engine is not None:   # and AgAPI's real venue read (the gate's stand-in reads only saved sites)
        VTR.CALL = real_engine
    g, why = await GA.create_guest("voice-proof")
    if not g:
        VS.CALL, VTR.CALL = fake, fake_engine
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
        outcome = ({"booked": True, "act_id": acts[0], "handed_to_tyler": tyler} if acts
                   else {"booked": False, "why": ("no AgAPI act: " + " | ".join(seen))[-300:]})
    except Exception as e:
        print(f"voice proof: ⚠ {type(e).__name__}: {e}")
        outcome = {"booked": False, "why": f"{type(e).__name__}: {e}"[:300]}
    finally:
        VS.CALL, VTR.CALL = fake, fake_engine
        s, _ = await ops.ADMIN("DELETE", f"/admin/users/{a}", {})
        print(f"voice proof: scratch guest {a[:8]} deleted (HTTP {s})")
    return outcome
