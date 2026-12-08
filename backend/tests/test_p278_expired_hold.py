"""P278 · A KEPT STAY HOLD IS NEVER SAID OR ACTED ON ONCE ITS WINDOW HAS RUN OUT — Tyler's WhatsApp, 8 Dec (Railway logs):
  13:34:50Z  the hotel link → the full read-back of a hold kept from an earlier session, long expired; NO stays.check, NO trip.hold.
  13:36:11Z  "YES" → trips.payment_page 409 hold_expired → "We can't book right now…" (the Unreachable words).

The one source is AgAPI's own expires_at on trip.hold's answer, kept with the hold; stay_door.live is the one test of it. Replayed through
the REAL WhatsApp turn (app.agent.sasha.turn, surface "wa") on test_p262's harness, against the fake AgAPI on the contract's transport.

    cd backend && python -m unittest tests.test_p278_expired_hold -v
"""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from agapi import pending as PEND, stay_door as SD
from tests import test_p239_tool_surfaces as P239
from tests import test_p262_stay_steps as P262
from tests.test_w5_stay_door import ACCOUNT, ok

class _Harness(unittest.TestCase):   # test_p262's harness, borrowed — subclassing Steps would run its tests twice
    setUp, say, landed, run_, link = (P262.Steps.setUp, P262.Steps.say, P262.Steps.landed, P262.Steps.run_, P262.Steps.link)


PAST = "2020-01-01T00:00:00Z"
EXPIRED_409 = (409, {"ok": False, "error": {"code": "hold_expired", "message": "The hold has expired.", "details": {"rule": None}}}, {})


class ExpiredHold(_Harness):
    def ops(self, op):
        return [s for s in self.fake.seen if s["op"] == op]

    async def held(self):
        """link → rates → "1" → the read-back, as on 7–8 Dec."""
        said, _ = await self.say(P239.SAID, self.link())
        self.assertEqual(said, P262.RATES_SAID)
        said, _ = await self.say("1")
        self.assertEqual(said, P262.READ_BACK)
        self.assertTrue(SD.live((await SD._kept(ACCOUNT))["hold"]))

    async def expire(self, expires_at=PAST):
        door = await SD._kept(ACCOUNT)
        hold = {k: v for k, v in door["hold"].items() if k != "expires_at"}
        await SD._keep(ACCOUNT, hold={**hold, **({"expires_at": expires_at} if expires_at else {})})

    # ── A · the link (or any new ask for that stay) after expiry: a FRESH check, never the kept read-back ─────────────────────────
    def test_the_link_after_expiry_is_a_fresh_check_not_the_old_read_back(self):
        async def go():
            await self.held()
            await self.expire()
            said, _ = await self.say(P239.SAID, self.link())          # 13:34:50Z's message: the same hotel, dates and party
            self.assertEqual(said, P262.RATES_SAID)
            self.assertNotIn("Reply YES to book it", said)
            self.assertEqual(len(self.ops("stays.check")), 2)          # a new check went to AgAPI
            self.assertIsNone((await SD._kept(ACCOUNT)).get("hold"))   # the expired hold is gone
            self.assertEqual((await PEND.now(ACCOUNT))["now"]["kind"], "stay_pick")
            said, _ = await self.say("1")                              # and a fresh hold through AgAPI on their pick
            self.assertEqual(said, P262.READ_BACK)
            self.assertEqual(len(self.ops("trip.hold")), 2)
        self.run_(go())

    def test_the_link_while_the_hold_stands_still_says_it(self):   # P262 unchanged while the window is open
        async def go():
            await self.held()
            said, _ = await self.say(P239.SAID, self.link())
            self.assertEqual(said, P262.READ_BACK)
            self.assertEqual(len(self.ops("stays.check")), 1)
        self.run_(go())

    def test_a_hold_kept_before_p278_has_no_expires_at_and_is_never_replayed(self):   # C: Tyler's stale hold, cleared by the rule
        async def go():
            await self.held()
            await self.expire(expires_at=None)
            self.assertFalse(SD.live((await SD._kept(ACCOUNT))["hold"]))
            said, _ = await self.say(P239.SAID, self.link())
            self.assertEqual(said, P262.RATES_SAID)
            self.assertEqual(len(self.ops("stays.check")), 2)
        self.run_(go())

    # ── B · YES after expiry: the hold_expired words, not "unreachable" — and a yes then runs the fresh check ───────────────────
    def test_yes_after_expiry_says_hold_expired_then_yes_rechecks(self):
        async def go():
            await self.held()
            await self.expire()
            said, _ = await self.say("YES")
            self.assertEqual(said, SD.W["hold_expired"])
            self.assertNotEqual(said, SD.W["unreachable"])
            self.assertEqual(self.ops("trips.payment_page"), [])       # never sent to AgAPI as if it stood
            self.assertIsNone((await SD._kept(ACCOUNT)).get("hold"))
            now = (await PEND.now(ACCOUNT))["now"]
            self.assertEqual((now["kind"], now["args"]["hotel"]), ("stay_recheck", SD.hotel_of(P262.CHECK["hotel"])))
            said, _ = await self.say("Yes")                            # "try again?" → yes: the same ask, checked fresh
            self.assertEqual(said, P262.RATES_SAID)
            self.assertEqual(len(self.ops("stays.check")), 2)
            self.assertEqual(self.ops("stays.check")[-1]["body"], self.ops("stays.check")[0]["body"])
            self.assertEqual((await PEND.now(ACCOUNT))["now"]["kind"], "stay_pick")
        self.run_(go())

    def test_agapis_own_hold_expired_gets_the_same_words(self):   # the clock says open, AgAPI says it ran out: AgAPI's word wins
        async def go():
            await self.held()
            self.fake.answers["trips.payment_page"] = [EXPIRED_409]
            said, _ = await self.say("YES")
            self.assertEqual(said, SD.W["hold_expired"])
            self.assertEqual(len(self.ops("trips.payment_page")), 1)
            self.assertEqual((await PEND.now(ACCOUNT))["now"]["kind"], "stay_recheck")
        self.run_(go())

    def test_the_interim_words_are_paid_not_booked_s_named_row(self):   # §4.5 has no row: EU asked (P278); one copy of the words
        self.assertIs(SD.W["hold_expired"], SD.W["paid_not_booked"])


class Live(unittest.TestCase):
    def test_live_is_agapis_expires_at_only(self):
        soon = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        self.assertTrue(SD.live({"hold_id": "h", "expires_at": soon}))
        self.assertTrue(SD.live({"hold_id": "h", "expires_at": "2037-01-01T01:00:00Z"}))
        for h in ({"hold_id": "h", "expires_at": PAST}, {"hold_id": "h"}, {"hold_id": "h", "expires_at": "soon"},
                  {"hold_id": "h", "expires_at": "2037-01-01T01:00:00"}, {"expires_at": soon}, {}, None):
            self.assertFalse(SD.live(h), h)


class ReadBackPastItsWindow(_Harness):
    def test_a_replayed_hold_answer_past_its_window_is_never_said(self):   # restore/_watch resend the SAME act: its stored answer
        res = dict(self.fake.answers["trip.hold"][1]["result"])
        self.fake.answers["trip.hold"] = ok({**res, "expires_at": PAST})

        async def go():
            await self.say(P239.SAID, self.link())
            said, _ = await self.say("1")
            self.assertEqual(said, SD.W["hold_expired"])
            self.assertIsNone((await SD._kept(ACCOUNT)).get("hold"))
        self.run_(go())


if __name__ == "__main__":
    unittest.main()
