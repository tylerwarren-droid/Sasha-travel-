"""P262 · THE STAY DOOR'S STEPS ARE DECIDED BY CODE, NEVER BY THE MODEL — today's sequence on Tyler's WhatsApp (7 Dec), replayed
through the REAL WhatsApp turn (app.agent.sasha.turn, surface "wa") against a fake AgAPI on the contract's own transport
(tests/test_w5_stay_door's fixtures). What went wrong live, each now impossible:
  13:55–14:03Z  a bare "1" after "still checking" → "still checking" again, NO trip.hold call (the model answered).
  14:08:58Z     "YES" after a correct read-back → "Nothing is waiting for a yes" (pending knew flight/venue holds only).
  14:43:50Z     a full-sentence hold request → the model repeated "still checking", no call, though the seat had landed.
  14:44:49Z     "Rate 1 … check again" → check_stay overwrote the kept hold.

The replay: link → list → "1" → (AgAPI still doing the hold: "Stand by") → (the seat lands: the read-back sent UNPROMPTED) → "YES" → the
pay link. A bare "1" or "YES" never reaches the model on the stay door (the scripted model fails the test if it is asked).

    cd backend && python -m unittest tests.test_p262_stay_steps -v
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import unittest
from unittest import mock

import httpx

from agapi import pending as PEND, s2_memory as M, stay_door as SD, venue_submit as VS
from tests import test_p239_tool_surfaces as P239
from tests import test_w5_stay_door as W5
from tests.test_w5_stay_door import ACCOUNT, CHECK, ok

IN_FLIGHT = (409, {"ok": False, "error": {"code": "idempotency_in_flight",
                                          "message": "That request is still being processed (or its outcome is being checked).",
                                          "details": {"rule": None}}}, {"Retry-After": "2"})   # AgAPI's own shape: the time is a HEADER
PAY_URL = "https://luxuryoffseason.vercel.app/pay/TOKEN"
STAND_BY = "Stand by — I'll send you a message shortly."
RATES_SAID = ("Here's what Testhotel has for 3 nights from Sun 8 Nov 2037, 2 adults, checked just now: "
              "1. “Suite Testmar” (as listed), breakfast: €1240.00, taxes included. Free cancellation until 1 Nov 2037. "
              "2. “Room Testmar” (as listed), room only: €990.00, taxes included. Non-refundable. "
              "Reply with the number of the one you'd like.")
READ_BACK = ("To confirm: Testhotel, “Suite Testmar” (as listed), breakfast, 3 nights from Sun 8 Nov 2037 to Wed 11 Nov 2037, 2 adults. "
             "Total EUR 1,240.00, taxes included. Free cancellation until 1 Nov 2037. Reply YES to book it.")
PAY_SAID = (f"Thank you. Pay here to book it: {PAY_URL}. You'll see the same total on that page, and nothing is booked until you pay. "
            "This link is for you only.")


class Steps(unittest.TestCase):
    """One event loop for the whole conversation, so the step's watch runs as it does on the server; time is driven (SLEEP)."""

    def setUp(self):
        W5.StayDoor.setUp(self)
        self.fake.answers["trips.payment_page"] = ok({"hold_id": "hld_w5", "payment_url": PAY_URL, "expires_at": "2037-01-01T01:00:00Z"})
        handler = self.fake.handler

        def with_headers(request: httpx.Request) -> httpx.Response:   # an answer may carry AgAPI's headers (Retry-After)
            op = request.url.path.rsplit("/", 1)[-1]
            a = self.fake.answers[op]
            nxt = a[0] if isinstance(a, list) else a
            if len(nxt) == 3:
                self.fake.seen.append({"op": op, "headers": dict(request.headers), "body": json.loads(request.content or b"{}")})
                a.pop(0) if isinstance(a, list) else None
                return httpx.Response(nxt[0], json=nxt[1], headers=nxt[2])
            return handler(request)
        self.fake.handler = with_headers
        # the ONE pending record (s2_memory's row), in-process: what note_pending writes is what pending.now reads
        self.rows: dict = {}

        async def db_load(run, account):
            return json.loads(json.dumps(self.rows.get(account))) if account in self.rows else None

        async def db_save(run, account, m):
            self.rows[account] = json.loads(json.dumps(m, default=str))
        self.waits, self.sent, self.transcript = [], [], []

        async def sleep(s):
            self.waits.append(s)

        async def wa_send(account, text):
            self.sent.append(text)
            self.transcript.append(("Sasha (unprompted)", text))
            return "sent"
        from booking_signer import channel as CH, live_events as LE
        for p in (mock.patch.object(M, "_run", lambda: "rows"), mock.patch.object(M, "_db_load", db_load),
                  mock.patch.object(M, "_db_save", db_save), mock.patch.object(SD, "SLEEP", sleep),
                  mock.patch.object(LE, "WA_SEND", wa_send), mock.patch.object(CH, "last", mock.AsyncMock(return_value="wa")),
                  mock.patch.object(PEND, "payment", mock.AsyncMock(return_value=None))):
            p.start()
            self.addCleanup(p.stop)
        SD._WATCHING.clear()
        self.addCleanup(SD._WATCHING.clear)

    async def say(self, message, steps=None):
        """One WhatsApp message through the real turn. `steps`: the scripted model's calls — None means the model must NOT be asked."""
        import app.services.llm as LLM
        from app.agent import sasha as AG
        from app.agent.fakes import client
        seen, evs = [], []
        self.transcript.append(("Guest", message))
        tok = VS.WA.set(dict(W5.WA))
        try:
            with mock.patch.object(LLM, "client", client(steps or [], seen=seen)):
                async for ev in AG.turn(ACCOUNT, message, [], "p262-wa", None, "wa"):
                    evs.append(ev)
        finally:
            VS.WA.reset(tok)
        if steps is None:
            self.assertEqual(seen, [], f"the model was asked about {message!r}")
        text = next(e for e in evs if e["type"] == "done")["text"]
        self.transcript.append(("Sasha", text))
        return text, evs

    async def landed(self):
        t = SD._WATCHING.get(ACCOUNT)
        if t is not None:
            await t

    def run_(self, coro):
        return asyncio.run(coro)

    def link(self):
        from app.agent.fakes import Block
        return [[Block(type="tool_use", id="t1", name="check_stay", input=dict(CHECK))], [Block(type="text", text=RATES_SAID)]]

    # ── today's sequence ─────────────────────────────────────────────────────────────────────────────────────────────────────────
    def test_link_list_1_stand_by_read_back_unprompted_yes_pay_link(self):
        self.fake.answers["trip.hold"] = [IN_FLIGHT, IN_FLIGHT, self.fake.answers["trip.hold"]]

        async def go():
            said, _ = await self.say(P239.SAID, self.link())
            self.assertEqual(said, RATES_SAID)
            self.assertEqual((await PEND.now(ACCOUNT))["now"]["kind"], "stay_pick")
            said, evs = await self.say("1")                                   # a bare number: hold_stay(rate 1), by code
            self.assertEqual(said, STAND_BY)
            self.assertEqual([c["tool"] for c in next(e for e in evs if e["type"] == "done")["tools"]], ["hold_stay"])
            self.assertEqual((await PEND.now(ACCOUNT))["now"]["kind"], "stay_wait")
            said, _ = await self.say("1")                                     # again, while AgAPI is still doing it: no new act
            self.assertEqual(said, STAND_BY)
            said, _ = await self.say("YES")                                   # a yes while it is under way: never "nothing is waiting"
            self.assertEqual(said, STAND_BY)
            await self.landed()                                               # the seat lands: the read-back is SENT, unprompted
            self.assertEqual(self.sent, [READ_BACK])
            self.assertEqual((await PEND.now(ACCOUNT))["now"], {"kind": "yes", "scope": "stay", "at": mock.ANY})
            said, _ = await self.say("YES")                                   # the yes: stay_pay_link, by code
            self.assertEqual(said, PAY_SAID)
        self.run_(go())
        hold = self.fake.of("trip.hold")
        self.assertEqual(len(hold), 3)                                        # the turn's one, then the watch's two re-sends
        self.assertEqual(len({h["headers"]["idempotency-key"] for h in hold}), 1)   # the SAME act every time
        self.assertEqual(len({json.dumps(h["body"], sort_keys=True) for h in hold}), 1)
        self.assertEqual(self.waits, [2.0, 2.0])                              # AgAPI's own Retry-After, never Sasha's
        self.assertEqual(len(self.fake.of("trips.open_guest")), 1)
        self.assertEqual(self.fake.of("trips.payment_page")[0]["body"], {"hold_id": "hld_w5"})
        self.assertEqual(self.transcript, [
            ("Guest", P239.SAID), ("Sasha", RATES_SAID),
            ("Guest", "1"), ("Sasha", STAND_BY),
            ("Guest", "1"), ("Sasha", STAND_BY),
            ("Guest", "YES"), ("Sasha", STAND_BY),
            ("Sasha (unprompted)", READ_BACK),
            ("Guest", "YES"), ("Sasha", PAY_SAID)])
        out = __import__("os").environ.get("P262_TRANSCRIPT")   # a path: the WhatsApp transcript this run produced, for the report
        if out:
            pathlib.Path(out).write_text("\n".join(f"{who}: {text}" for who, text in self.transcript) + "\n")

    def test_the_rate_list_itself_still_being_read_is_delivered_unprompted(self):
        self.fake.answers["stays.check"] = [IN_FLIGHT, self.fake.answers["stays.check"]]

        async def go():
            from app.agent.fakes import Block
            said, _ = await self.say(P239.SAID, [[Block(type="tool_use", id="t1", name="check_stay", input=dict(CHECK))],
                                                 [Block(type="text", text=STAND_BY)]])
            self.assertEqual(said, STAND_BY)
            said, _ = await self.say("1")   # nothing to pick from yet: on its way — no hold, no model
            self.assertEqual(said, STAND_BY)
            await self.landed()
            self.assertEqual(self.sent, [RATES_SAID])
            said, _ = await self.say("1")
            self.assertEqual(said, STAND_BY)   # now a pick: hold_stay, and that hold is under way too
            await self.landed()
            self.assertEqual(self.sent, [RATES_SAID, READ_BACK])   # each answer delivered when AgAPI had it
        self.fake.answers["trip.hold"] = [IN_FLIGHT, self.fake.answers["trip.hold"]]
        self.run_(go())
        self.assertEqual(len({c["headers"]["idempotency-key"] for c in self.fake.of("stays.check")}), 1)
        self.assertEqual(len(self.fake.of("stays.check")), 2)
        self.assertEqual(len({c["headers"]["idempotency-key"] for c in self.fake.of("trip.hold")}), 1)
        self.assertEqual(len(self.fake.of("trip.hold")), 2)

    # ── a message while a step is under way, or a hold is kept, never starts a new check nor drops the hold ───────────────────────
    def test_check_again_for_the_same_stay_keeps_the_hold_and_says_its_read_back(self):
        async def go():
            from app.agent.fakes import Block
            await self.say(P239.SAID, self.link())
            said, _ = await self.say("1")
            self.assertEqual(said, READ_BACK)
            said, _ = await self.say("Rate 1 please, and check again it's still there",
                                     [[Block(type="tool_use", id="t3", name="check_stay", input=dict(CHECK))],
                                      [Block(type="text", text=READ_BACK)]])
            self.assertEqual(said, READ_BACK)
            self.assertEqual(self.mem[(ACCOUNT, SD.KIND)]["hold"]["hold_id"], "hld_w5")   # kept
            said, _ = await self.say("YES")
            self.assertEqual(said, PAY_SAID)
        self.run_(go())
        self.assertEqual(len(self.fake.of("stays.check")), 1)   # no new check for the same hotel, dates and party

    def test_other_dates_are_a_new_check_and_drop_the_hold(self):
        async def go():
            from app.agent.fakes import Block
            await self.say(P239.SAID, self.link())
            await self.say("1")
            await self.say("Actually 4 nights", [[Block(type="tool_use", id="t3", name="check_stay", input={**CHECK, "nights": 4})],
                                                 [Block(type="text", text="")]])
            self.assertNotIn("hold", self.mem[(ACCOUNT, SD.KIND)])
            self.assertEqual((await PEND.now(ACCOUNT))["now"]["kind"], "stay_pick")
        self.run_(go())
        self.assertEqual(len(self.fake.of("stays.check")), 2)

    def test_a_number_that_answers_another_question_still_reaches_the_model(self):
        async def go():
            from app.agent.fakes import Block
            await self.say("How many adults? I'll book", [[Block(type="text", text="How many adults?")]])
            said, _ = await self.say("2", [[Block(type="text", text="Got it, 2 adults.")]])
            self.assertEqual(said, "Got it, 2 adults.")
        self.run_(go())
        self.assertEqual(self.fake.of("trip.hold"), [])

    def test_a_refusal_after_waiting_is_delivered_too_never_silence(self):
        self.fake.answers["trip.hold"] = [IN_FLIGHT, W5.no(502, "upstream_failed", "x", {"rule": "seat_failed"})]

        async def go():
            await self.say(P239.SAID, self.link())
            self.assertEqual((await self.say("1"))[0], STAND_BY)
            await self.landed()
        self.run_(go())
        self.assertEqual(self.sent, [SD.W["unreachable"]])
        self.assertNotIn(SD.WAIT, self.mem[(ACCOUNT, SD.KIND)])

    def test_still_working_with_no_retry_after_is_never_a_guessed_wait(self):
        self.fake.answers["trip.hold"] = [(409, IN_FLIGHT[1], {})]

        async def go():
            await self.say(P239.SAID, self.link())
            await self.say("1")
            await self.landed()
        self.run_(go())
        self.assertEqual(self.waits, [])
        self.assertEqual(self.sent, [SD.W["unreachable"]])
        self.assertEqual(len(self.fake.of("trip.hold")), 1)

    def test_a_deploy_restores_the_watch(self):
        async def go():
            self.fake.answers["trip.hold"] = [IN_FLIGHT, self.fake.answers["trip.hold"]]
            await self.say(P239.SAID, self.link())
            await self.say("1")
            t = SD._WATCHING.pop(ACCOUNT)
            t.cancel()   # the process ended
            with mock.patch.object(M, "accounts_with", mock.AsyncMock(return_value=[(ACCOUNT, self.mem[(ACCOUNT, SD.KIND)])])):
                self.assertEqual(await SD.restore(), 1)
            await self.landed()
        self.run_(go())
        self.assertEqual(self.sent, [READ_BACK])

    # ── the words ────────────────────────────────────────────────────────────────────────────────────────────────────────────────
    def test_no_stay_door_line_asks_them_to_ask_again(self):
        src = pathlib.Path(SD.__file__).read_text()
        self.assertNotIn("Ask me again in a minute", src)
        self.assertEqual(SD.W["stand_by"], STAND_BY)

    def test_what_a_bare_reply_is(self):
        for said, n in (("1", 1), ("2.", 2), ("Rate 1", 1), ("rate 2", 2), ("number 3", 3), ("#1", 1), (" 1 ", 1)):
            self.assertEqual(SD.picked(said), n, said)
        for said in ("2 adults", "1 night", "Rate 1 please", "yes", "", "100"):
            self.assertIsNone(SD.picked(said), said)


if __name__ == "__main__":
    unittest.main()
