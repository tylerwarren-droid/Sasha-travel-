"""P246 · W-6 step 2 on Tyler's WhatsApp (4 Dec): a hold the seat is still reading, and a pick after it.

1. trip.hold answered 409 idempotency_in_flight while the seat read the checkout; hold_stay said the Unreachable words. Now it says it is
   still checking and the SAME key goes next time (the key is this pick's: item_ref | observation_id) — as check_stay already does.
   (P262: the words are "Stand by", and the read-back is delivered unprompted by the step's watch.)
2. The next pick ("No. Book rate 2 from the … list") reached no tool: the turn answered "We can't book right now" from the two earlier
   replies. hold_stay's own description (the one source of when the model calls it) now says every pick is a call, and the pick goes
   through the real WhatsApp turn to trip.hold.

    cd backend && python -m unittest tests.test_p246_hold_in_flight -v

A scripted model proves the tool is offered, described and runs end to end; it cannot prove the real model chooses it (Tyler's resend does).
"""
from __future__ import annotations

import unittest

from agapi import stay_door as SD
from tests import test_p239_tool_surfaces as P239
from tests import test_w5_stay_door as W5
from tests.test_w5_stay_door import CHECK, no

STILL = "Stand by — I'll send you a message shortly."   # P262 · its read-back is then delivered unprompted (tests/test_p262_stay_steps)
PICK = "No. Book rate 2 from the Testhotel list: “Room Testmar” (as listed), €990.00."   # Tyler's 19:54 shape, test names


class HoldInFlight(unittest.TestCase):
    setUp, turn = W5.StayDoor.setUp, W5.StayDoor.turn

    def test_a_hold_still_being_read_says_so_and_the_same_key_holds_next_time(self):
        held = self.fake.answers["trip.hold"]
        self.fake.answers["trip.hold"] = [no(409, "idempotency_in_flight", "in flight", {"retry_after_s": 20}), held]
        self.turn(SD.check_stay, CHECK)
        r = self.turn(SD.hold_stay, {"rate": 1})
        self.assertEqual((r["status"], r["say"]), ("checking", STILL))
        self.assertIsNone((self.mem.get((W5.ACCOUNT, SD.KIND)) or {}).get("hold"))   # nothing held is kept
        r = self.turn(SD.hold_stay, {"rate": 1})
        self.assertEqual(r["status"], "read_back")
        keys = [s["headers"]["idempotency-key"] for s in self.fake.of("trip.hold")]
        self.assertEqual(len(keys), 2)
        self.assertEqual(len(set(keys)), 1)   # I12 → I9: the same act, read when the seat has it

    def test_any_other_refusal_is_still_the_unreachable_words(self):
        self.fake.answers["trip.hold"] = no(403, "mode_not_available", "x", {"rule": "not_connected"})
        self.turn(SD.check_stay, CHECK)
        r = self.turn(SD.hold_stay, {"rate": 1})
        self.assertEqual((r["status"], r["say"]), ("refused", SD.W["unreachable"]))


class APickAfterRefusals(unittest.TestCase):
    setUp = W5.StayDoor.setUp
    turn = P239.ThroughTheTurn.turn
    offered = P239.ThroughTheTurn.offered

    def test_every_pick_is_a_hold_stay_call_even_after_it_couldnt_book(self):
        from app.agent.fakes import Block
        self.turn(P239.SAID, [[Block(type="tool_use", id="t1", name="check_stay", input=dict(CHECK))], [Block(type="text", text="")]])
        history = [{"role": "user", "content": "2"}, {"role": "assistant", "content": SD.W["unreachable"]},
                   {"role": "user", "content": "2"}, {"role": "assistant", "content": SD.W["unreachable"]}]
        seen, evs = self.turn(PICK, [[Block(type="tool_use", id="t2", name="hold_stay", input={"rate": 2, "idempotency_key": "p246-hold-2"})],
                                     [Block(type="text", text="")]], history)
        given = {t["name"]: t for t in seen[0]["tools"]}
        self.assertIn("hold_stay", given)   # offered on this message, after the per-turn selection
        self.assertIn("Call it for EVERY pick, even when an earlier hold said it couldn't book", given["hold_stay"]["description"])
        self.assertEqual([(e["name"], e["ok"]) for e in evs if e["type"] == "tool"], [("hold_stay", True)])
        self.assertEqual(len(self.fake.of("trips.open_guest")), 1)
        hold = self.fake.of("trip.hold")
        self.assertEqual(len(hold), 1)
        self.assertEqual(hold[0]["body"]["items"][0]["observation_id"], SD.ordered(list(W5.RATES))[1]["observation_id"])   # rate 2 as offered


if __name__ == "__main__":
    unittest.main()
