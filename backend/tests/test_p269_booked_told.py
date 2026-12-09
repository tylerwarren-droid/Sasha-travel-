"""P269 · A PAID STAY'S ENDING, TOLD ON ITS DOOR — AgAPI (1.146.8) drives a paid stay to booked or failed and says so by webhook
(act.confirmed / act.failed, data.read_back_id: engine._confirm / record_outcome, P266). Sasha's receiver checks AgAPI's signature (W3),
maps the read-back to the hold whose pay link it sent, reads the truth (acts.status, W5) and tells the guest once (W4) on their door.

The conversation is the REAL WhatsApp turn (P262's replay: link → "1" → read-back → "YES" → pay link) against the fake AgAPI on the
contract's own transport; the webhook is posted through the REAL booking router (its gate included), as AgAPI's webhooks.emit writes the
body (compact JSON, nulls dropped) and signs it (rules.webhook_signature).

    cd backend && python -m unittest tests.test_p269_booked_told -v
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import time
import unittest
from unittest import mock

import httpx

from agapi import pending as PEND, stay_door as SD
from booking_signer import agapi_webhook as AW
from booking_signer.routes import router as BOOKING   # imported first: mounting the booking routes sets guest_whatsapp's STORE
from tests import test_p262_stay_steps as P262
from tests import test_w5_stay_door as W5
from tests.test_w5_stay_door import ACCOUNT, LINES, MONEY, ok

SECRET = "whsec_" + "T" * 40          # a test value, made here
TEST_SECRET = "whsec_" + "S" * 40
RB = "rbk_01KP000000000000000000W269"
CONFIRMED_SAID = ("You're booked at Testhotel, 3 nights from 8 Nov 2037. Your reservation number is 7K3Q-9TXM; we've emailed you a link "
                  "to manage it. You can also open your booking here: " + W5.MANAGE_URL + ". Please keep this link to yourself.")

# AgAPI's own vector (agapi spec/v1/vectors/webhook-signature.json, main 141f933): W-1 valid, W-2 one byte changed, W-3 stale at receipt
VECTOR = {"secret": "whsec_test_vector_secret_not_a_real_key", "t": 1791468300,
          "raw_body": "{\"webhook_id\":\"whk_01J9Z3ZP0G6D8X2Q4R5S6T7V8W\",\"event\":\"act.confirmed\"}",
          "header": "t=1791468300,v1=1fd28463a982b07f8cf7badb115fe386238d1ebca05b491c193bf27a6eef54e8",
          "changed": "{\"webhook_id\":\"whk_01J9Z3ZP0G6D8X2Q4R5S6T7V8W\",\"event\":\"act.confirmeD\"}", "received_at_unix": 1791468601}


def emitted(event: str, data: dict, mode: str = "live", webhook_id: str = "whk_01KP0000000000000000000269") -> str:
    """The body exactly as AgAPI's webhooks.emit writes it: {webhook_id, event, created_at, account, mode, data}, data's None dropped,
    json.dumps(separators=(",", ":"), ensure_ascii=False)."""
    keys = ("intent_id", "read_back_id", "approval_id", "act_id", "evidence_id", "outcome_kind", "void_reason", "reference", "reply_id")
    payload = {"webhook_id": webhook_id, "event": event, "created_at": "2037-01-01T00:10:00Z", "account": "acc_sasha", "mode": mode,
               "data": {k: v for k, v in data.items() if k in keys and v is not None}}
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def signed(secret: str, raw: str, t: int = None) -> str:
    """AgAPI's rules.webhook_signature: t=<unix>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>."""
    t = int(time.time()) if t is None else t
    return f"t={t},v1=" + hmac.new(secret.encode(), f"{t}.{raw}".encode(), hashlib.sha256).hexdigest()


CONFIRMED = lambda rb=RB: {"intent_id": "int_w5", "act_id": "act_w5", "evidence_id": "evd_w5", "outcome_kind": "CONFIRMED",
                           "reference": W5.REF, "read_back_id": rb}
FAILED = lambda rb=RB: {"intent_id": "int_w5", "act_id": "act_w5", "evidence_id": "evd_w5", "outcome_kind": "FAILED", "read_back_id": rb}


class Signature(unittest.TestCase):
    """W3 against AgAPI's own vector."""

    def test_w1_valid_w2_one_byte_w3_stale(self):
        raw = VECTOR["raw_body"].encode()
        self.assertEqual(AW.verify(VECTOR["secret"], VECTOR["header"], raw, now=VECTOR["t"]), (True, None))
        self.assertEqual(AW.verify(VECTOR["secret"], VECTOR["header"], VECTOR["changed"].encode(), now=VECTOR["t"]), (False, "mismatch"))
        self.assertEqual(AW.verify(VECTOR["secret"], VECTOR["header"], raw, now=VECTOR["received_at_unix"]), (False, "stale"))
        self.assertEqual(AW.verify(VECTOR["secret"], None, raw), (False, "malformed"))
        self.assertEqual(AW.verify(VECTOR["secret"], "v1=" + "0" * 64, raw), (False, "malformed"))

    def test_fails_closed_with_no_secret(self):
        with mock.patch.dict(os.environ, {AW.SECRET["live"]: "", AW.SECRET["sandbox"]: ""}):
            with self.assertRaises(AW.Refused) as e:
                AW.open_(VECTOR["raw_body"].encode(), VECTOR["header"])
        self.assertEqual((e.exception.status, e.exception.rule), (503, "webhook_secret_not_configured"))

    def test_the_secret_names_the_agapi_never_the_body_s_mode(self):
        """P288 · AgAPI writes mode = config.MODE, "test" on EVERY host — agapi-live's genuine event carries it. The secret is the proof."""
        raw = emitted("act.confirmed", CONFIRMED(), mode="test")
        with mock.patch.dict(os.environ, {AW.SECRET["live"]: SECRET, AW.SECRET["sandbox"]: TEST_SECRET}):
            self.assertEqual(AW.open_(raw.encode(), signed(TEST_SECRET, raw))[0], "sandbox")
            self.assertEqual(AW.open_(raw.encode(), signed(SECRET, raw))[0], "live")     # agapi-live's own shape: accepted, as live
            for header in (None, signed("whsec_" + "F" * 40, raw)):                      # unsigned, forged: refused
                with self.assertRaises(AW.Refused) as e:
                    AW.open_(raw.encode(), header)
                self.assertEqual(e.exception.status, 401)


class Told(unittest.TestCase):
    """The whole path: the guest's WhatsApp to the pay link, then AgAPI's webhook through the booking router."""

    def setUp(self):
        P262.Steps.setUp(self)
        self.fake.answers["trip.hold"] = ok({"hold_id": "hld_w5", "intent_id": "int_w5", "items": [], "expires_at": "2037-01-01T01:00:00Z",
                                             "total": {"amount_minor": 124000, "currency": "EUR"},
                                             "read_back": {"read_back_id": RB, "read_back_sha256": "a" * 64, "lines": LINES(MONEY)}})
        from booking_signer import guest_whatsapp as GW
        linked = {"account_id": ACCOUNT, "wa_id_sha256": "x", "number_e164": W5.WA["wa_id"]}   # the verified link: the inbound sender
        store = mock.Mock(channel_of_account=mock.AsyncMock(side_effect=lambda a: dict(linked) if a == ACCOUNT else None))
        from agapi import s2_memory as M

        async def accounts_with(name):   # s2_memory's own listing, over the kinds W5's fake keeps (M.kind / M.put_kind)
            return [(a, v) for (a, n), v in self.mem.items() if n == name and v]
        for p in (mock.patch.object(GW, "STORE", store), mock.patch.object(M, "accounts_with", accounts_with),
                  mock.patch.dict(os.environ, {AW.SECRET["live"]: SECRET, AW.SECRET["sandbox"]: ""})):
            p.start()
            self.addCleanup(p.stop)

    say, landed, link = P262.Steps.say, P262.Steps.landed, P262.Steps.link

    async def paid(self):
        """link → rates → "1" → read-back → "YES" → the pay link (P262's sequence, AgAPI answering at once)."""
        await self.say(P262.P239.SAID, self.link())
        await self.say("1")
        said, _ = await self.say("YES")
        self.assertEqual(said, P262.PAY_SAID)

    async def post(self, raw: str, header=None):
        """POST /api/booking/agapi/webhook through the REAL booking router — its gate decides, as on the server."""
        from fastapi import FastAPI
        app = FastAPI()
        app.include_router(BOOKING)
        with mock.patch.dict(os.environ, {"SASHA_BOOKING_KEY": "k" * 32}):   # the gate is ON: this route must pass it by its own key
            from httpx._client import AsyncClient as Client   # the class itself: W5's fixture patches httpx.AsyncClient to reach fake AgAPI
            async with Client(transport=httpx.ASGITransport(app=app), base_url="http://sasha.test") as c:
                return await c.post(AW.PATH, content=raw.encode(), headers={**({AW.HEADER: header} if header else {}),
                                                                            "Content-Type": "application/json"})

    def test_booked_told_once_with_the_confirmation_on_their_whatsapp(self):
        async def go():
            await self.paid()
            raw = emitted("act.confirmed", CONFIRMED())
            r = await self.post(raw, signed(SECRET, raw))
            self.assertEqual(r.status_code, 200)
            self.assertEqual(self.sent, [CONFIRMED_SAID])                        # §4.5 Confirmed: the reservation number, never TAAP's ref
            self.assertNotIn(W5.REF, json.dumps(self.sent))
            self.assertEqual(self.fake.of("acts.status")[-1]["body"], {"intent_id": "int_w5"})   # W5: the truth read, not the event's word
            self.assertEqual(self.fake.of("stays.manage")[-1]["body"]["door"], {"person_ref": "usr_w5", "wa_id": W5.WA["wa_id"]})
            again = await self.post(raw, signed(SECRET, raw))                    # W4: delivered again → answered, nothing said twice
            self.assertEqual(again.status_code, 200)
            self.assertEqual(self.sent, [CONFIRMED_SAID])
        asyncio.run(go())

    def test_failed_told_by_section_4_5_card_not_charged(self):
        self.fake.answers["acts.status"] = ok({"acts": [{"act_id": "act_w5", "intent_id": "int_w5", "outcome": {"kind": "FAILED", "why": "gone"}}]})

        async def go():
            await self.paid()
            raw = emitted("act.failed", FAILED())
            r = await self.post(raw, signed(SECRET, raw))
            self.assertEqual(r.status_code, 200)
            self.assertEqual(self.sent, [SD.W["gone"] + " " + SD.PENDING])   # P272: a paid stay's "gone" adds the pending sentence
            self.assertIn("your card was not charged", self.sent[0])
            self.assertEqual(self.fake.of("stays.manage"), [])
        asyncio.run(go())

    def test_a_new_ask_after_paying_does_not_lose_the_hold(self):
        """check_stay replaces `hold` on a different ask; the paid hold is kept by its read-back (SENT), so its ending is still told."""
        async def go():
            await self.paid()
            await SD._keep(ACCOUNT, hold=None, check=None)
            raw = emitted("act.confirmed", CONFIRMED())
            self.assertEqual((await self.post(raw, signed(SECRET, raw))).status_code, 200)
            self.assertEqual(self.sent, [CONFIRMED_SAID])
        asyncio.run(go())

    def test_unsigned_forged_or_stale_is_refused_and_nothing_is_read(self):
        async def go():
            await self.paid()
            raw = emitted("act.confirmed", CONFIRMED())
            self.assertEqual((await self.post(raw)).status_code, 401)                                     # unsigned
            self.assertEqual((await self.post(raw, signed("whsec_" + "X" * 40, raw))).status_code, 401)   # another secret
            self.assertEqual((await self.post(raw, signed(SECRET, raw, t=int(time.time()) - 301))).status_code, 401)   # stale
            self.assertEqual((await self.post(raw.replace("act_w5", "act_w6"), signed(SECRET, raw))).status_code, 401)  # body changed
            self.assertEqual(self.sent, [])
            self.assertEqual(self.fake.of("acts.status"), [])
        asyncio.run(go())

    def test_an_event_that_is_not_ours_is_answered_and_ignored(self):
        async def go():
            await self.paid()
            for raw in (emitted("act.confirmed", CONFIRMED(rb="rbk_01KP00000000000000000OTHER")),        # no hold of Sasha's
                        emitted("act.confirmed", {k: v for k, v in CONFIRMED().items() if k != "read_back_id"}),   # not a stay's
                        emitted("approval.given", {"intent_id": "int_w5", "read_back_id": RB, "approval_id": "apr_w5"})):
                self.assertEqual((await self.post(raw, signed(SECRET, raw))).status_code, 200)   # 2xx: AgAPI doesn't retry for 24 h
            self.assertEqual(self.sent, [])
            self.assertEqual(self.fake.of("acts.status"), [])
        asyncio.run(go())

    def test_not_settled_yet_tells_nothing_and_acts_status_down_asks_for_redelivery(self):
        async def go():
            await self.paid()
            raw = emitted("act.confirmed", CONFIRMED())
            self.fake.answers["acts.status"] = ok({"acts": [{"act_id": "act_w5", "outcome": {"kind": "UNKNOWN"}}]})
            self.assertEqual((await self.post(raw, signed(SECRET, raw))).status_code, 200)
            self.assertEqual(self.sent, [])
            self.fake.answers["acts.status"] = W5.no(503, "upstream_unreachable", "down", {})
            self.assertEqual((await self.post(raw, signed(SECRET, raw))).status_code, 503)   # W4: AgAPI delivers again
            self.assertEqual(self.sent, [])
            self.fake.answers["acts.status"] = ok({"acts": [{"act_id": "act_w5", "outcome": {"kind": "CONFIRMED", "reference": W5.REF}}]})
            self.assertEqual((await self.post(raw, signed(SECRET, raw))).status_code, 200)
            self.assertEqual(self.sent, [CONFIRMED_SAID])
        asyncio.run(go())

    def test_the_read_back_id_is_kept_with_the_hold_and_the_pending_record_clears(self):
        async def go():
            await self.paid()
            door = await SD._kept(ACCOUNT)
            self.assertEqual(door["hold"]["read_back_id"], RB)
            self.assertEqual(door[SD.SENT][RB], {"hold_id": "hld_w5", "intent_id": "int_w5", "item_ref": W5.ITEM, "read_back_id": RB,
                                                 "body": door["check"]["body"]})   # P272: its own ask, for a price_changed re-check
            raw = emitted("act.confirmed", CONFIRMED())
            await self.post(raw, signed(SECRET, raw))
            self.assertEqual((await SD._kept(ACCOUNT))[SD.SENT][RB]["told"], "CONFIRMED")
            self.assertIsNone((await PEND.now(ACCOUNT))["now"])
        asyncio.run(go())


class Wiring(unittest.TestCase):
    def test_the_route_is_open_by_name_and_mounted(self):
        from booking_signer import gate
        from booking_signer.routes import router
        self.assertIn(("POST", AW.PATH), gate.EXEMPT)
        self.assertIn(AW.PATH, {r.path for r in router.routes})

    def test_registration_names_the_two_endings_and_never_prints_the_secret(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "scripts", "agapi_webhook_register.py")) as f:
            src = f.read()
        self.assertEqual(SD.EVENTS, ("act.confirmed", "act.failed", "act.cancelled", "approval.given"))   # P298: a cancel's tap and end
        self.assertIn("list(SD.EVENTS)", src)
        self.assertIn("stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL", src)
        self.assertNotRegex(src, r"\{secret|secret\)|log\.", "the secret is never formatted, printed or logged")


if __name__ == "__main__":
    unittest.main()


class PaidNotBooked(unittest.TestCase):
    """P272 · DESIGN §4.5 "Paid, not booked" (EU P271) and Tyler's YES: what a PAID stay's ending says, on its door (the webhook)."""

    setUp, paid, post = Told.setUp, Told.paid, Told.post   # Told's path, not its tests
    say, landed, link = Told.say, Told.landed, Told.link

    def told(self, outcome: dict) -> list:
        self.fake.answers["acts.status"] = ok({"acts": [{"act_id": "act_w5", "intent_id": "int_w5", "outcome": outcome}]})

        async def go():
            await self.paid()
            raw = emitted("act.failed", FAILED())
            self.assertEqual((await self.post(raw, signed(SECRET, raw))).status_code, 200)
        asyncio.run(go())
        return self.sent

    def test_the_words_are_eus_exactly(self):
        self.assertEqual(SD.W["paid_not_booked"],
                         "That booking didn't go through, so your card was not charged. If your bank shows a pending amount, it will drop "
                         "off within a few days. Would you like me to try again, or look at other dates or hotels?")
        self.assertEqual(SD.PENDING, "If your bank shows a pending amount, it will drop off within a few days.")

    # each ending its own test (one paid sequence per test): AgAPI's WHY for a paid hold (stay_booking.WHY), and no why at all
    def test_not_pressed_is_paid_not_booked(self):
        self.assertEqual(self.told({"kind": "FAILED", "why": "not_pressed"}), [SD.W["paid_not_booked"]])

    def test_hold_expired_is_paid_not_booked(self):
        self.assertEqual(self.told({"kind": "FAILED", "why": "hold_expired"}), [SD.W["paid_not_booked"]])

    def test_seat_unavailable_is_paid_not_booked(self):
        self.assertEqual(self.told({"kind": "FAILED", "why": "seat_unavailable"}), [SD.W["paid_not_booked"]])

    def test_no_why_is_paid_not_booked(self):
        self.assertEqual(self.told({"kind": "FAILED"}), [SD.W["paid_not_booked"]])

    def test_unreachable_kind_after_paying_is_paid_not_booked_never_the_unreachable_words(self):
        self.assertEqual(self.told({"kind": "UNREACHABLE"}), [SD.W["paid_not_booked"]])

    def test_gone_adds_the_one_pending_sentence(self):
        self.assertEqual(self.told({"kind": "FAILED", "why": "gone"}), [SD.W["gone"] + " " + SD.PENDING])

    def test_refused_adds_the_one_pending_sentence(self):
        self.assertEqual(self.told({"kind": "REFUSED", "why": "refused"}), [SD.W["refused"] + " " + SD.PENDING])

    def test_price_changed_adds_it_and_offers_todays_price_from_that_holds_own_ask(self):
        said = self.told({"kind": "FAILED", "why": "price_changed"})
        self.assertEqual(len(said), 1)
        self.assertTrue(said[0].startswith(SD.W["price_changed"] + " " + SD.PENDING + " Here's what Testhotel has for 3 nights"), said[0])
        self.assertEqual(len({x["headers"]["idempotency-key"] for x in self.fake.of("stays.check")}), 2)   # today's price: a new read

    def test_payment_declined_is_its_own_row_and_says_nothing_of_a_pending_amount(self):
        said = self.told({"kind": "FAILED", "why": "payment_declined"})
        self.assertEqual(said, [SD.W["payment_declined"]])

    def test_unpaid_endings_are_unchanged_the_unreachable_words(self):
        """Before anything was paid, AgAPI refuses the op (there is no booking act): §4.5's Unreachable words, no pending sentence."""
        self.assertEqual(SD._refused({"ok": False, "error": {"code": "upstream_unreachable", "message": "down"}})["say"], SD.W["unreachable"])
        self.assertNotIn(SD.PENDING, SD.W["unreachable"])
        self.assertEqual(SD.outcome_say({"kind": "AWAITING_PAYMENT"}), SD.W["AWAITING_PAYMENT"])

