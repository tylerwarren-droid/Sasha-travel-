"""P288 · "STAND BY" OWES ONE FOLLOW-UP, AND IT IS SENT — Tyler's WhatsApp, 8 Dec (Railway logs):
  16:35:49Z  the hotel link → "Stand by — I'll send you a message shortly."
  16:37:55Z  stays.check → 200 with the rates (the job lifecycle worked through a TAAP sign-out)
  16:38:04Z  "[guest_whatsapp] a second answer to one inbound (…d900b252) — refused, not sent" — the rates never reached him.

The wait that delivers the answer runs in a task the turn started, so it still carried that inbound's message id, and guest_whatsapp.deliver
(T37 / Sasha 388: one inbound, one answer) counted the promised message as the inbound's second answer. Now the follow-up a Stand by owes
is its own outbound (guest_whatsapp.follow_up), sent once per wait (live_events' said-once record); T37 stays for every answer.

Through the REAL WhatsApp turn (test_p262's harness) and the REAL WhatsApp send (live_events._tell_whatsapp → guest_whatsapp, Twilio faked).

    cd backend && python -m unittest tests.test_p288_owed_follow_up -v
"""
from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from agapi import stay_door as SD
from booking_signer import channel as CH, guest_whatsapp as GW, live_events as LE
from tests import test_p239_tool_surfaces as P239
from tests import test_p262_stay_steps as P262
from tests import test_p284_job_finished as P284
from tests.test_s388_one_answer import Sender
from tests.test_w5_stay_door import ACCOUNT, WA

MID = WA["message_id"]   # the inbound the link came in on: its ONE answer is "Stand by"


class _Harness(unittest.TestCase):   # test_p262's harness, borrowed — subclassing would run its tests twice
    setUp0, say, landed, run_, link = (P262.Steps.setUp, P262.Steps.say, P262.Steps.landed, P262.Steps.run_, P262.Steps.link)


class OwedFollowUp(_Harness):
    def setUp(self):
        self.setUp0()
        self.twilio = Sender()
        self.window = datetime.now(timezone.utc) - timedelta(minutes=2)   # the guest wrote 2 minutes ago: inside the 24 hours
        ch = {"number_e164": "+" + WA["wa_id"], "wa_id_sha256": "k288"}

        class Store:   # guest_whatsapp's store, as the real send reads it
            async def channel_of_account(_, account):
                return ch if account == ACCOUNT else None

            async def get_state(_, key):
                return {"last_inbound_at": self.window}
        for p in (mock.patch.object(LE, "WA_SEND", None), mock.patch.object(GW, "STORE", Store()), mock.patch.object(GW, "SENDER", self.twilio),
                  mock.patch.object(GW, "_record_out", mock.AsyncMock()), mock.patch.object(CH, "_wa_linked", mock.AsyncMock(return_value=True)),
                  mock.patch.object(CH, "s2_open", lambda a: False),
                  mock.patch.dict(os.environ, {"SASHA_GUEST_WHATSAPP_TO": "whatsapp:+14155238886"})):   # the guest line (a test value)
            p.start()
            self.addCleanup(p.stop)
        GW._ANSWERED.pop(MID, None)
        self.addCleanup(GW._ANSWERED.pop, MID, None)
        LE._CLOSED.clear()
        self.addCleanup(LE._CLOSED.clear)
        self.ch = ch

    async def stand_by(self):
        """The link → "Stand by", and that answer SENT for the inbound (as the WhatsApp route does): the inbound is now answered."""
        said, _ = await self.say(P239.SAID, self.link())
        self.assertEqual(said, P262.STAND_BY)
        tok = GW_WA.set(dict(WA))
        try:
            await GW.deliver(self.ch, "whatsapp:+14155238886", GW.Out().text(said), self.window)
        finally:
            GW_WA.reset(tok)
        self.assertIn(MID, GW._ANSWERED)
        self.assertEqual(self.twilio.sent, [P262.STAND_BY])

    # ── Stand by → the result delivered, once ────────────────────────────────────────────────────────────────────────────────────
    def test_stand_by_then_the_rates_are_sent(self):   # 16:38:04Z, now sent
        self.fake.answers["stays.check"] = [P262.IN_FLIGHT, self.fake.answers["stays.check"]]

        async def go():
            await self.stand_by()
            await self.landed()                                       # the wait's task — it carries the inbound's id, as live
            self.assertEqual(self.twilio.sent, [P262.STAND_BY, P262.RATES_SAID])
        self.run_(go())

    def test_a_hold_s_read_back_is_sent_after_its_stand_by(self):
        self.fake.answers["trip.hold"] = [P262.IN_FLIGHT, self.fake.answers["trip.hold"]]

        async def go():
            said, _ = await self.say(P239.SAID, self.link())
            self.assertEqual(said, P262.RATES_SAID)
            said, _ = await self.say("1")
            self.assertEqual(said, P262.STAND_BY)
            GW._ANSWERED[MID] = None                                  # "Stand by" went out as that inbound's answer
            await self.landed()
            self.assertEqual(self.twilio.sent, [P262.READ_BACK])
        self.run_(go())

    def test_the_timeout_line_is_sent_too(self):   # a wait that ends with no answer: its ending reaches the guest
        self.fake.answers["stays.check"] = [P284.in_flight(deadline_min=-0.01), (503, {"not": "AgAPI"}, {}), (503, {"not": "AgAPI"}, {})]

        async def go():
            await self.stand_by()
            await self.landed()
            self.assertEqual(self.twilio.sent, [P262.STAND_BY, SD.W["unreachable"]])
        self.run_(go())

    # ── a duplicate result → not sent twice ──────────────────────────────────────────────────────────────────────────────────────
    def test_the_same_follow_up_twice_is_sent_once(self):
        self.fake.answers["stays.check"] = [P262.IN_FLIGHT, self.fake.answers["stays.check"]]

        async def go():
            await self.stand_by()
            await self.landed()
            key = self.fake.of("stays.check")[0]["headers"]["idempotency-key"]
            again = await CH.tell(ACCOUNT, P262.RATES_SAID, owed=f"stay:{key}")     # the same follow-up, a second time
            self.assertEqual(again["wa"], "not sent: the follow-up was already sent")
            self.assertEqual(self.twilio.sent, [P262.STAND_BY, P262.RATES_SAID])
        self.run_(go())

    # ── T37 stays for everything else ────────────────────────────────────────────────────────────────────────────────────────────
    def test_an_unrelated_second_answer_to_the_inbound_is_still_refused(self):
        async def go():
            self.fake.answers["stays.check"] = [P262.IN_FLIGHT, self.fake.answers["stays.check"]]
            await self.stand_by()
            tok = GW_WA.set(dict(WA))
            try:
                got = await GW.deliver(self.ch, "whatsapp:+14155238886", GW.Out().text("a second answer"), self.window)
                told = await CH.tell(ACCOUNT, "an outcome nobody owed")              # no `owed`: an answer, under T37
            finally:
                GW_WA.reset(tok)
            self.assertEqual(got, ["not sent: this message was already answered"])
            self.assertIn("already answered", str(told["wa"]))
            self.assertEqual(self.twilio.sent, [P262.STAND_BY])
            await self.landed()
        self.run_(go())

    # ── the 24-hour window: outside it, never on WhatsApp — kept for their return (S2 news) ─────────────────────────────────────
    def test_outside_the_window_it_is_kept_not_sent(self):
        self.window = datetime.now(timezone.utc) - timedelta(hours=25)
        self.fake.answers["stays.check"] = [P262.IN_FLIGHT, self.fake.answers["stays.check"]]
        kept = []

        async def keep_news(account, key, text, url=None):
            kept.append((key, text))

        async def go():
            with mock.patch.object(LE, "keep_news", keep_news):
                await self.say(P239.SAID, self.link())
                await self.landed()
            self.assertEqual(self.twilio.sent, [])
            self.assertEqual([t for _, t in kept], [P262.RATES_SAID])
        self.run_(go())


class PickCarriesTheList(_Harness):
    """P288 addendum · live 16:43Z: the list's delivery was refused, and "any news?" heard only "Reply with the number of the one you'd
    like." — the pick step entered with no list ever shown. Every "pick a number" message now carries the kept list."""
    setUp = P262.Steps.setUp

    async def listed_but_never_seen(self):
        self.fake.answers["stays.check"] = [P262.IN_FLIGHT, self.fake.answers["stays.check"]]
        said, _ = await self.say(P239.SAID, self.link())
        self.assertEqual(said, P262.STAND_BY)
        self.sent.clear()
        await self.landed()                                       # the rates landed and were kept; say we never saw them
        self.sent.clear()

    def test_any_news_with_nothing_held_says_the_list(self):   # 16:43Z
        from app.agent.fakes import Block

        async def go():
            await self.listed_but_never_seen()
            said, _ = await self.say("any news?", [[Block(type="tool_use", id="t9", name="stay_status", input={})],
                                                   [Block(type="text", text="")]])
            self.assertEqual(said, P262.RATES_SAID)
            self.assertNotEqual(said, SD.W["rates_tail"])
        self.run_(go())

    def test_a_yes_to_the_rate_list_says_the_list(self):
        async def go():
            await self.listed_but_never_seen()
            said, _ = await self.say("Yes")
            self.assertEqual(said, P262.RATES_SAID)
        self.run_(go())

    def test_a_number_not_on_the_list_says_the_list(self):
        async def go():
            await self.listed_but_never_seen()
            said, _ = await self.say("7")
            self.assertEqual(said, P262.RATES_SAID)
            said, _ = await self.say("1")                         # and a number on it holds, as ever
            self.assertEqual(said, P262.READ_BACK)
        self.run_(go())

    def test_any_news_while_held_and_unpaid_repeats_the_read_back(self):   # addendum 2 · live 16:56Z
        from app.agent.fakes import Block
        status_tool = [[Block(type="tool_use", id="t9", name="stay_status", input={})], [Block(type="text", text="")]]

        async def go():
            await self.say(P239.SAID, self.link())
            said, _ = await self.say("1")
            self.assertEqual(said, P262.READ_BACK)
            said, _ = await self.say("any news?", status_tool)
            self.assertEqual(said, P262.READ_BACK)                     # the hold's own read-back, ending "Reply YES to book it."
            self.assertTrue(said.endswith("Reply YES to book it."))
            self.assertEqual(self.fake.of("acts.status"), [])         # no act exists before payment: never asked
            door = await SD._kept(ACCOUNT)                            # its window ran out: the hold_expired telling, never Unreachable
            await SD._keep(ACCOUNT, hold={**door["hold"], "expires_at": "2020-01-01T00:00:00Z"})
            said, _ = await self.say("any news?", status_tool)
            self.assertEqual(said, SD.W["hold_expired"])
        self.run_(go())

    def test_any_news_after_the_pay_link_with_nothing_paid_is_not_paid_yet(self):
        from app.agent.fakes import Block
        self.fake.answers["acts.status"] = (404, {"ok": False, "error": {"code": "not_found", "message": "No such act.",
                                                                          "details": {"rule": "unknown_act"}}})

        async def go():
            await self.say(P239.SAID, self.link())
            await self.say("1")
            said, _ = await self.say("YES")
            self.assertEqual(said, P262.PAY_SAID)
            said, _ = await self.say("any news?", [[Block(type="tool_use", id="t9", name="stay_status", input={})],
                                                   [Block(type="text", text="")]])
            self.assertEqual(said, SD.W["AWAITING_PAYMENT"])
        self.run_(go())

    def test_the_bare_ask_is_never_a_message_on_its_own(self):
        import inspect
        from agapi import pending as PEND
        uses = [l.strip() for m in (SD, PEND) for l in inspect.getsource(m).splitlines() if 'W["rates_tail"]' in l]
        self.assertEqual(uses, ['return " ".join([head] + [rate_line(i + 1, r) for i, r in enumerate(rates)] + [W["rates_tail"]])'])
        self.assertEqual(SD.to_pick({})["say"], SD.ASK["hotel_id"])   # no list kept: their hotel is asked, never a number


from agapi.venue_submit import WA as GW_WA   # noqa: E402 — the inbound's door (its message_id), as the WhatsApp route sets it


if __name__ == "__main__":
    unittest.main()


class PaidEndingFromAgapiLive(unittest.TestCase):
    """P288 addendum 3 · live 8 Dec 17:34:55Z (retried 17:45:45Z): agapi-live's act.failed for Tyler's paid, unpressed stay was refused
    "wrong_mode" → 401, so "Paid, not booked" never reached him. Its EXACT shape: webhooks.emit's compact JSON, mode = config.MODE
    ("test", a constant on every AgAPI host), signed with the LIVE endpoint's secret. Replayed through the real booking router and the
    real WhatsApp send, with the guest's inbound already answered (the one-answer rule must not block an ending)."""

    def setUp(self):
        from tests import test_p269_booked_told as P269
        self.P269 = P269
        P269.Told.setUp(self)
        self.twilio = Sender()
        window = datetime.now(timezone.utc) - timedelta(minutes=30)

        async def get_state(key):
            return {"last_inbound_at": window}
        GW.STORE.get_state = get_state
        for p in (mock.patch.object(LE, "WA_SEND", None), mock.patch.object(GW, "SENDER", self.twilio),
                  mock.patch.object(GW, "_record_out", mock.AsyncMock()), mock.patch.object(CH, "_wa_linked", mock.AsyncMock(return_value=True)),
                  mock.patch.object(CH, "s2_open", lambda a: False),
                  mock.patch.dict(os.environ, {"SASHA_GUEST_WHATSAPP_TO": "whatsapp:+14155238886",
                                               self.P269.AW.SECRET["sandbox"]: self.P269.TEST_SECRET})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(GW._ANSWERED.pop, MID, None)

    say, landed, link, paid, post = (P262.Steps.say, P262.Steps.landed, P262.Steps.link, None, None)

    def test_agapi_live_s_act_failed_reaches_the_guest_once(self):
        P269 = self.P269
        self.fake.answers["acts.status"] = W5ok({"acts": [{"act_id": "act_w5", "intent_id": "int_w5", "updated_at": "2037-01-01T00:00:00Z",
                                                       "outcome": {"kind": "FAILED", "why": "not_pressed"}, "evidence_id": "evd_w5"}]})

        async def go():
            await P269.Told.paid(self)                                     # link → rates → 1 → read-back → YES → the pay link
            GW._ANSWERED[MID] = None                                       # that inbound was answered (the pay link)
            raw = P269.emitted("act.failed", P269.FAILED(), mode="test")   # agapi-live's own body: mode "test"
            tok = GW_WA.set(dict(WA))                                      # even inside the answered inbound's context
            try:
                r = await P269.Told.post(self, raw, P269.signed(P269.SECRET, raw))
                self.assertEqual((r.status_code, r.json()), (200, {"ok": True}))
                self.assertEqual(self.twilio.sent, [SD.W["paid_not_booked"]])            # "Paid, not booked", sent
                again = await P269.Told.post(self, raw, P269.signed(P269.SECRET, raw))   # 17:45:45Z's retry
                self.assertEqual(again.status_code, 200)
                self.assertEqual(self.twilio.sent, [SD.W["paid_not_booked"]])            # once
            finally:
                GW_WA.reset(tok)
        self.run_(go())

    def test_another_host_s_event_for_this_stay_is_ignored_and_forgeries_refused(self):
        P269 = self.P269

        async def go():
            await P269.Told.paid(self)
            raw = P269.emitted("act.failed", P269.FAILED(), mode="test")
            r = await P269.Told.post(self, raw, P269.signed(P269.TEST_SECRET, raw))   # the sandbox's signature: this stay is on live
            self.assertEqual(r.status_code, 200)
            for header in (None, P269.signed("whsec_" + "F" * 40, raw)):              # unsigned, forged
                self.assertEqual((await P269.Told.post(self, raw, header)).status_code, 401)
            self.assertEqual(self.twilio.sent, [])
            self.assertEqual(self.fake.of("acts.status"), [])                         # nothing was even read for them
        self.run_(go())

    def run_(self, coro):
        import asyncio
        return asyncio.run(coro)


from tests.test_w5_stay_door import ok as W5ok   # noqa: E402
from tests import test_w5_stay_door as W5        # noqa: E402
