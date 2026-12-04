"""P239 · WHERE S2'S BRAIN OFFERS A TOOL — one source: each tool's own definition (agapi.v0._t's `surfaces`), and S2's lists derived from it
(agapi.v0.offered_on → app/agent/s2.tools_on → the turn's selection in app/agent/sasha.turn).

Found live, 4 Dec: W-5's five stay tools and P201's flight answer were registered (agapi.v0.TOOLS) but missing from the hand-kept S2_TOOLS,
so WhatsApp's model was never given them — a hotel link went down the venue path ("isn't a booking form") instead of check_stay. #18's tests
called the door's functions directly, beside the real path. These tests go THROUGH it: AG.turn(surface="wa") with the real per-turn
selection (tool_need), a scripted model, and a fake AgAPI on the contract's own transport (tests/test_w5_stay_door's fixtures).

    cd backend && python -m unittest tests.test_p239_tool_surfaces -v

A scripted model proves the tool is OFFERED and runs end to end on WhatsApp's path; it cannot prove the real model CHOOSES it.
"""
from __future__ import annotations

import asyncio
import pathlib
import unittest
from unittest import mock

from agapi import v0 as API, venue_submit as VS
from tests import test_w5_stay_door as W5

STAY = ("check_stay", "hold_stay", "stay_pay_link", "stay_status", "cancel_stay")
# Tyler's own message shape (4 Dec), on the test hotel: the page link (with the %3A the site's links carry), the dates, the party
SAID = "https://luxuryoffseason.vercel.app/d/seed%3A8/h/h1234567 3 nights from Sunday 8 November 2037, 2 adults, no children, 1 room"


def registry():
    return API.TOOLS + API.KEEP_TOOLS + API.HOME_TOOLS + API.MANAGE_TOOLS


class OneSource(unittest.TestCase):
    def test_every_tool_declares_its_surfaces_and_the_lists_are_derived(self):
        from app.agent import s2 as S2
        for t in registry():
            self.assertTrue(t["surfaces"] and set(t["surfaces"]) <= set(API.S2_BRAIN), t["name"])
        for surface in API.S2_BRAIN:
            self.assertEqual(set(S2.tools_on(surface)), {t["name"] for t in registry() if surface in t["surfaces"]}, surface)
        self.assertEqual(S2.S2_TOOLS, S2.tools_on("s2"))

    def test_no_hand_kept_list_of_names_comes_back(self):   # the class: a list of names beside the registry drifts from it
        src = pathlib.Path(__import__("app.agent.s2", fromlist=["x"]).__file__).read_text()
        self.assertNotIn('S2_TOOLS = ("', src)
        self.assertNotIn("_group_family", src)
        turn = pathlib.Path(__import__("app.agent.sasha", fromlist=["x"]).__file__).read_text()
        self.assertIn('S2.tools_on("wa" if wa else "s2")', turn)
        self.assertNotIn('t["name"] in S2.S2_TOOLS', turn)

    def test_forgetting_to_declare_offers_the_tool_and_a_wrong_surface_refuses(self):
        async def fn(ctx, a):
            return {}
        self.assertEqual(API._t("x_tool", "M", fn, "d", {}, [], {}, [])["surfaces"], API.S2_BRAIN)
        for bad in ((), ("s1",), ("wa", "web")):
            with self.assertRaises(ValueError):
                API._t("x_tool", "M", fn, "d", {}, [], {}, [], surfaces=bad)
        with self.assertRaises(ValueError):
            API.offered_on("s1")

    def test_whatsapp_offers_the_stay_door_and_the_flight_answer_the_page_does_not(self):
        from app.agent import s2 as S2
        for n in STAY + ("flight_offseason",):
            self.assertIn(n, S2.tools_on("wa"), n)
            self.assertNotIn(n, S2.tools_on("s2"), n)   # the door is a verified WhatsApp number: on the page they could only refuse
        self.assertLessEqual(set(S2.tools_on("s2")), set(S2.tools_on("wa")))   # nothing the page offers is lost on WhatsApp

    def test_every_group_tool_is_still_offered(self):   # Sasha 351's derivation, now the same declaration
        from app.agent import s2 as S2
        for n in (t["name"] for t in API.TOOLS if t["name"].startswith("group_")):
            self.assertIn(n, S2.tools_on("s2"), n)
            self.assertIn(n, S2.tools_on("wa"), n)


class ThroughTheTurn(unittest.TestCase):
    """The real path: sasha.turn(surface="wa") — WhatsApp is S2's brain — with the REAL per-turn selection (tool_need.select)."""
    setUp = W5.StayDoor.setUp

    def turn(self, message, steps, history=None):
        import app.services.llm as LLM
        from app.agent import sasha as AG
        from app.agent.fakes import client
        seen, evs = [], []

        async def go():
            tok = VS.WA.set(dict(W5.WA))   # the signed message's door, as guest_whatsapp sets it
            try:
                async for ev in AG.turn(W5.ACCOUNT, message, history or [], "p239-wa", None, "wa"):
                    evs.append(ev)
            finally:
                VS.WA.reset(tok)
        with mock.patch.object(LLM, "client", client(steps, seen=seen)):
            asyncio.run(go())
        return seen, evs

    def offered(self, seen):
        return [t["name"] for t in seen[0]["tools"]]

    def test_tylers_link_message_is_offered_check_stay_and_its_rates_come_back(self):
        from app.agent.fakes import Block
        seen, evs = self.turn(SAID, [[Block(type="tool_use", id="t1", name="check_stay", input=dict(W5.CHECK))],
                                     [Block(type="text", text="")]])
        for n in STAY:
            self.assertIn(n, self.offered(seen), n)   # the model is GIVEN the door on WhatsApp, after the per-turn selection
        tools = [(e["name"], e["ok"]) for e in evs if e["type"] == "tool"]
        self.assertEqual(tools, [("check_stay", True)])
        self.assertEqual(len(self.fake.of("stays.check")), 1)   # through AgAPI's contract transport, once
        done = next(e for e in evs if e["type"] == "done")
        self.assertIn("1. “Suite Testmar” (as listed)", done["text"])   # the numbered live rates, said
        self.assertIn("Free cancellation until 1 Nov 2037", done["text"])

    def test_the_picked_rate_holds_through_the_turn(self):
        from app.agent.fakes import Block
        self.turn(SAID, [[Block(type="tool_use", id="t1", name="check_stay", input=dict(W5.CHECK))], [Block(type="text", text="")]])
        seen, evs = self.turn("1", [[Block(type="tool_use", id="t2", name="hold_stay", input={"rate": 1, "idempotency_key": "p239-hold-1"})],
                                    [Block(type="text", text="")]])
        self.assertIn("hold_stay", self.offered(seen))
        self.assertEqual([(e["name"], e["ok"]) for e in evs if e["type"] == "tool"], [("hold_stay", True)])
        self.assertEqual(len(self.fake.of("trip.hold")), 1)
        done = next(e for e in evs if e["type"] == "done")
        self.assertTrue(done["text"].startswith("To confirm: Testhotel, “Suite Testmar” (as listed)"), done["text"])   # §4.5's read-back
        self.assertTrue(done["text"].endswith("Reply YES to book it."), done["text"])


if __name__ == "__main__":
    unittest.main()
