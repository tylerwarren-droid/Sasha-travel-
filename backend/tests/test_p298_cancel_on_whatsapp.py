"""P298 · ONE REAL CANCEL ON WHATSAPP, AGAINST AgAPI #248 (1.149.0) — the guest's own tap on their manage link is the cancel's yes.

  1. "cancel" on a booked stay → trip.cancel without an approval → AgAPI's quote (its read-back lines: the hotel and dates, the refund and
     the free-cancellation day) + "Tap here to cancel: <the fresh manage link stays.manage minted>". Nothing is cancelled by a reply.
  2. Their tap (approvals.in_app_tap, session manage_link, on the site) → AgAPI's signed approval.given → trip.cancel with that Approval,
     the quote's own key → "Cancelling now — I'll message you here when it's done."
  3. The ending, signed, keyed on the act (a cancel has no read_back_id): act.cancelled (the BOOKING's act) → the refund, or that nothing is
     returned; act.failed (the CANCEL's act) → the booking stands. The truth is the cancel act's own answer, never the event's word.

Through the REAL WhatsApp turn (test_p262's harness), the REAL booking router (signed webhooks) and the REAL WhatsApp send (Twilio faked),
with the guest's inbound already answered: every later message is its own follow-up, sent once.

    cd backend && python -m unittest tests.test_p298_cancel_on_whatsapp -v
"""
from __future__ import annotations

import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from agapi import stay_door as SD
from booking_signer import channel as CH, guest_whatsapp as GW, live_events as LE
from tests import test_p262_stay_steps as P262
from tests import test_p269_booked_told as P269
from tests.test_s388_one_answer import Sender
from tests.test_w5_stay_door import MANAGE_URL, MANAGED, WA, no, ok

MID = WA["message_id"]
RBC = "rbk_01KP000000000000000000C298"          # the cancel quote's read-back
APV = "apv_01KP000000000000000000C298"          # the guest's tap's Approval
CANCEL_ACT = "act_c298"                         # the cancel's own act
LINES = ["Cancel: Testhotel, 3 nights from Sun 8 Nov 2037 to Wed 11 Nov 2037, 2 adults",
         "Refund: EUR 1,240.00, all that was paid (free cancellation until Sun 1 Nov 2037)."]   # stay_booking.cancel_quote's shape (#248)
QUOTE_SAID = " ".join(LINES) + " Tap here to cancel: " + MANAGE_URL
CANCELLING = "Cancelling now — I'll message you here when it's done."
CANCELLED = "Cancelled. €1240.00 is on its way back to your card; banks take 5–7 working days."
NO_REFUND = "Cancelled. This rate had no refund, so nothing is returned."
STANDS = "That cancel didn't go through, so your booking stands."


def quote():
    return no(409, "approval_required", "Approval required.", {"read_back_id": RBC, "read_back_sha256": "c" * 64,
                                                               "read_back": {"lines": LINES}})


def answered(kind, refund):
    return 201, {"ok": True, "result": {"act_id": CANCEL_ACT, "outcome": {"kind": kind}, "refund": refund, "evidence_id": "evd_c"}}


class Cancel(unittest.TestCase):
    def setUp(self):
        P269.Told.setUp(self)
        self.twilio = Sender()
        window = datetime.now(timezone.utc) - timedelta(minutes=5)

        async def get_state(key):
            return {"last_inbound_at": window}
        GW.STORE.get_state = get_state
        for p in (mock.patch.object(LE, "WA_SEND", None), mock.patch.object(GW, "SENDER", self.twilio),
                  mock.patch.object(GW, "_record_out", mock.AsyncMock()), mock.patch.object(CH, "_wa_linked", mock.AsyncMock(return_value=True)),
                  mock.patch.object(CH, "s2_open", lambda a: False),
                  mock.patch.dict(os.environ, {"SASHA_GUEST_WHATSAPP_TO": "whatsapp:+14155238886",
                                               P269.AW.SECRET["sandbox"]: P269.TEST_SECRET})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(GW._ANSWERED.pop, MID, None)
        self.fake.answers["stays.manage"] = ok(MANAGED)
        from agapi import s2_memory as M   # the one conversation record's in-process copy: this test's own
        M._MEM.pop(P262.ACCOUNT, None)
        self.addCleanup(M._MEM.pop, P262.ACCOUNT, None)
        from agapi import v0 as API   # the tools' once-only answers (Sasha 258): each test's "cancel" is its own turn
        for k in [k for k in API._IDEM if k.startswith(P262.ACCOUNT + ":cancel_stay:")]:
            API._IDEM.pop(k)

    say, run_, link, landed = P262.Steps.say, P262.Steps.run_, P262.Steps.link, P262.Steps.landed

    def hook(self, event, data, secret=None):
        raw = P269.emitted(event, data, mode="test")
        return P269.Told.post(self, raw, P269.signed(secret or P269.SECRET, raw))

    async def quoted(self):
        """booked (P262's sequence to the pay link, then act.confirmed) → "cancel" → the quote and the tap link."""
        from app.agent.fakes import Block
        await P269.Told.paid(self)
        self.fake.answers["trip.cancel"] = [quote()]
        said, evs = await self.say("cancel", [[Block(type="tool_use", id="t298", name="cancel_stay", input={})], [Block(type="text", text="")]])
        GW._ANSWERED[MID] = None   # that inbound was answered
        return said

    async def tapped(self, then):
        self.fake.answers["trip.cancel"] = [no(502, "outcome_unknown", "The seat is cancelling.", {"act_id": CANCEL_ACT})] + then
        r = await self.hook("approval.given", {"intent_id": "int_c", "read_back_id": RBC, "approval_id": APV})
        self.assertEqual(r.status_code, 200)

    def test_1_cancel_says_the_quote_and_the_tap_link_and_cancels_nothing(self):
        async def go():
            said = await self.quoted()
            self.assertEqual(said, QUOTE_SAID)
            sent = self.fake.of("trip.cancel")
            self.assertEqual([s["body"] for s in sent], [{"act_id": "act_w5"}])          # stays.manage's act_id: the booking
            self.assertNotIn("agapi-approval-id", sent[0]["headers"])                     # no yes yet: AgAPI quotes
            self.assertEqual(self.twilio.sent, [])                                         # nothing else went out
        self.run_(go())

    def test_2_the_tap_cancels_with_that_approval_and_says_cancelling_once(self):
        async def go():
            await self.quoted()
            await self.tapped([])
            sent = self.fake.of("trip.cancel")
            self.assertEqual(sent[1]["headers"]["agapi-approval-id"], APV)                # the guest's own tap
            self.assertEqual(sent[1]["headers"]["idempotency-key"], sent[0]["headers"]["idempotency-key"])   # the quote's act, one act
            self.assertEqual(self.twilio.sent, [CANCELLING])
            again = await self.hook("approval.given", {"intent_id": "int_c", "read_back_id": RBC, "approval_id": APV})   # W4: again
            self.assertEqual(again.status_code, 200)
            self.assertEqual((len(self.fake.of("trip.cancel")), self.twilio.sent), (2, [CANCELLING]))
        self.run_(go())

    def test_3_act_cancelled_says_the_refund_once(self):
        async def go():
            await self.quoted()
            await self.tapped([answered("CONFIRMED", {"amount_minor": 124000, "currency": "EUR"})] * 2)
            data = {"intent_id": "int_w5", "act_id": "act_w5", "evidence_id": "evd_c", "reference": "73595686634035"}   # the BOOKING's
            self.assertEqual((await self.hook("act.cancelled", data)).status_code, 200)
            self.assertEqual(self.twilio.sent, [CANCELLING, CANCELLED])
            self.assertEqual((await self.hook("act.cancelled", data)).status_code, 200)   # delivered again: nothing said twice
            self.assertEqual(self.twilio.sent, [CANCELLING, CANCELLED])
            self.assertEqual(self.fake.of("trip.cancel")[-1]["headers"]["agapi-approval-id"], APV)   # the truth: the act's own answer
        self.run_(go())

    def nothing_back(self, refund):
        async def go():
            await self.quoted()
            await self.tapped([answered("CONFIRMED", refund)])
            await self.hook("act.cancelled", {"intent_id": "int_w5", "act_id": "act_w5", "evidence_id": "evd_c"})
            self.assertEqual(self.twilio.sent, [CANCELLING, NO_REFUND])
        self.run_(go())

    def test_4a_a_cancel_that_refunds_zero_says_nothing_is_returned(self):
        self.nothing_back({"amount_minor": 0, "currency": "EUR"})   # non-refundable: the rate kept it all

    def test_4b_a_cancel_that_promised_no_refund_says_nothing_is_returned(self):
        self.nothing_back(None)                                      # past the free day, no penalty stated: no refund promised

    def test_5_act_failed_on_the_cancel_says_the_booking_stands_never_nothing_was_booked(self):
        async def go():
            await self.quoted()
            await self.tapped([answered("FAILED", None)])
            r = await self.hook("act.failed", {"intent_id": "int_c", "act_id": CANCEL_ACT, "evidence_id": "evd_c", "outcome_kind": "FAILED"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(self.twilio.sent, [CANCELLING, STANDS])
            self.assertNotIn("Nothing was booked", json.dumps(self.twilio.sent))
        self.run_(go())

    def test_6_the_tap_refused_by_agapi_says_the_booking_stands(self):
        async def go():
            await self.quoted()
            self.fake.answers["trip.cancel"] = [no(409, "approval_expired", "The approval expired.")]
            await self.hook("approval.given", {"intent_id": "int_c", "read_back_id": RBC, "approval_id": APV})
            self.assertEqual(self.twilio.sent, [STANDS])
        self.run_(go())

    def test_7_unsigned_forged_or_another_hosts_events_cancel_nothing(self):
        async def go():
            await self.quoted()
            raw = P269.emitted("approval.given", {"intent_id": "int_c", "read_back_id": RBC, "approval_id": APV}, mode="test")
            for header in (None, P269.signed("whsec_" + "F" * 40, raw)):
                self.assertEqual((await P269.Told.post(self, raw, header)).status_code, 401)
            self.assertEqual((await self.hook("approval.given", {"intent_id": "int_c", "read_back_id": RBC, "approval_id": APV},
                                              secret=P269.TEST_SECRET)).status_code, 200)   # the sandbox's: this stay is on live
            self.assertEqual((len(self.fake.of("trip.cancel")), self.twilio.sent), (1, []))   # only the quote was ever sent
        self.run_(go())

    def test_8_a_cancel_s_events_never_touch_a_booking_s_paid_ending(self):
        async def go():
            await self.quoted()
            await self.tapped([answered("FAILED", None)])
            await self.hook("act.failed", {"intent_id": "int_c", "act_id": CANCEL_ACT, "outcome_kind": "FAILED"})
            self.assertNotIn(SD.W["paid_not_booked"], self.twilio.sent)
        self.run_(go())


if __name__ == "__main__":
    unittest.main()
