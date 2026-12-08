"""W-5 · the WhatsApp door books a stay (agapi/stay_door.py) against a FAKE AgAPI in-process: the real transport (agapi_route.post →
kanoe_contract.build_request → httpx) posts to an httpx MockTransport that answers AgAPI's envelope, so every request, key and header is
the contract's own. No traffic leaves the process; nothing is sent to a phone. Placeholders only.

    cd backend && python -m unittest tests.test_w5_stay_door -v
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import httpx

from agapi import agapi_route as AR, s2_home as HOME, s2_memory as M, stay_door as SD, venue_submit as VS
from agapi.v0 import Ctx
from booking_signer import test_identity as TI

ACCOUNT = "00000000-0000-4000-8000-0000000000w5".replace("w5", "05")
WA = {"wa_id": TI.number(5).lstrip("+"), "message_id": "SMw5test"}   # Sasha 386 · the one test identity
LINK = "https://luxuryoffseason.vercel.app/d/test-dest/h/h1234567"
ITEM = "lst_01KP0000000000000000000005"
REF = "TAAPREF-SENTINEL"
MONEY = "Total EUR 1,240.00, taxes included"   # AgAPI's money_line for a rate with nothing paid at the hotel
LINES = lambda money: ["Testhotel, “Suite Testmar” (as listed), breakfast", "3 nights from Sun 8 Nov 2037 to Wed 11 Nov 2037, 2 adults",
                       "Guest: Testguest Testname", money, "Free cancellation until Sun 1 Nov 2037"]   # stay_booking.stay_terms' order
RATES = [{"observation_id": "rob_01KP00000000000000000000A1", "room_name": "Suite Testmar", "room_name_lang": "es", "board": "breakfast",
          "refundable": "yes", "free_until": "2037-11-01T23:00:00Z", "free_until_date": "2037-11-01", "total": {"amount_minor": 124000, "currency": "EUR"},
          "pay_option": "now", "local_tax": None, "taxes_basis": None},
         {"observation_id": "rob_01KP00000000000000000000A2", "room_name": "Room Testmar", "room_name_lang": "es", "board": "room_only",
          "refundable": "no", "free_until": None, "free_until_date": None, "total": {"amount_minor": 99000, "currency": "EUR"},
          "pay_option": "now", "local_tax": None, "taxes_basis": None}]
MANAGE_URL = "https://luxuryoffseason.vercel.app/m/" + "T" * 43
MANAGED = {"item_ref": ITEM, "reservation_number": "7K3Q-9TXM", "act_id": "act_w5", "outcome": {"kind": "CONFIRMED", "reference": REF},
           "hotel_name": "Testhotel", "stay": {"check_in": "2037-11-08", "check_out": "2037-11-11", "nights": 3, "room_name": "Suite Testmar",
                                               "room_name_lang": "es", "board": "breakfast", "adults": 2, "children": 0, "rooms": 1},
           "paid": {"amount_minor": 124000, "currency": "EUR", "state": "taken"}, "facts": [],
           "cancel_cost": {"kind": "free", "amount_minor": None, "currency": None, "until": "2037-11-01T23:00:00Z",
                           "deadline_local": "2037-11-02T00:00", "words": "x", "fact_ids": ["fpf_1"]},
           "cancellation": None, "can_cancel": True, "manageable": True, "manage_until": "2037-12-11", "manage_url": MANAGE_URL}
CHECK = {"hotel": LINK, "check_in": "2037-11-08", "nights": 3, "adults": 2, "children": 0, "rooms": 1}


def ok(result):
    return 200, {"ok": True, "result": result, "request_id": "req_x"}


def no(status, code, message, details=None):
    return status, {"ok": False, "error": {"code": code, "message": message, "details": details or {}}}


class Fake:
    """AgAPI, in-process: one answer per op (a list is answered in order), and every request it saw."""
    def __init__(self, answers):
        self.answers, self.seen = answers, []

    def handler(self, request: httpx.Request) -> httpx.Response:
        op = request.url.path.rsplit("/", 1)[-1]
        self.seen.append({"op": op, "headers": dict(request.headers), "body": json.loads(request.content or b"{}")})
        a = self.answers[op]
        status, env = a.pop(0) if isinstance(a, list) else a
        return httpx.Response(status, json=env)

    def of(self, op):
        return [s for s in self.seen if s["op"] == op]


class StayDoor(unittest.TestCase):
    def setUp(self):
        self.mem, self.noted = {}, []
        self.fake = Fake({
            "stays.check": ok({"item_ref": ITEM, "measured_at": "2037-01-01T00:00:00Z", "availability": "available", "rates": RATES,
                               "recheck": "same_or_lower", "min_stay_nights_read": None, "compared_to": None,
                               "hotel_name": "Testhotel", "check_out": "2037-11-11"}),   # contract 1.145.0 · stays_check_out's own
            "trips.open_guest": ok({"trip_ref": "trip:00000000-0000-4000-8000-000000000005", "end_user": "usr_w5"}),
            "trip.hold": ok({"hold_id": "hld_w5", "intent_id": "int_w5", "items": [], "total": {"amount_minor": 124000, "currency": "EUR"},
                             "expires_at": "2037-01-01T01:00:00Z",
                             "read_back": {"read_back_id": "rb_w5", "lines": LINES(MONEY)}}),   # AgAPI's stay_terms shape (P259)
            "acts.status": ok({"acts": [{"act_id": "act_w5", "intent_id": "int_w5", "updated_at": "2037-01-01T00:00:00Z",
                                         "outcome": {"kind": "CONFIRMED", "reference": REF}, "evidence_id": "evd_w5"}], "coverage": {}}),
            "stays.manage": ok(MANAGED),
        })
        real = httpx.AsyncClient

        async def kept(account, name):
            return self.mem.get((account, name))

        async def put(account, name, value):
            self.mem[(account, name)] = json.loads(json.dumps(value))
            return True

        async def note(account, asked):
            self.noted.append(asked)
            return {"noted": True}

        async def end_user(account, *a, **k):
            return "usr_w5"
        for p in (mock.patch.object(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(self.fake.handler), **kw)),
                  mock.patch.object(AR, "client_for", mock.AsyncMock(return_value=("https://agapi.invalid", "agp_test_w5"))),
                  mock.patch.object(VS, "end_user", end_user), mock.patch.object(M, "kind", kept), mock.patch.object(M, "put_kind", put),
                  mock.patch.object(VS, "target", mock.AsyncMock(return_value="live")),   # P288 · the AgAPI this guest's stay is on
                  mock.patch.object(HOME, "note", note)):
            p.start()
            self.addCleanup(p.stop)
        from booking_signer import live_events as LE   # P288 · its said-once cache reads this test's memory, not an earlier test's
        LE._CLOSED.clear()
        self.addCleanup(LE._CLOSED.clear)
        self.clock = datetime(2037, 1, 1, tzinfo=timezone.utc)

    def turn(self, fn, a=None, said="", wa=True):
        """One WhatsApp turn: the signed message's door (venue_submit.WA, as guest_whatsapp sets it), a LATER start each time."""
        self.clock += timedelta(minutes=1)
        ctx = Ctx(account=ACCOUNT, surface="wa", user_said=said, started=self.clock)

        async def go():
            tok = VS.WA.set(dict(WA) if wa else None)
            try:
                return await fn(ctx, a or {})
            finally:
                VS.WA.reset(tok)
        return asyncio.run(go())

    # ── §4.5's words, filled only from the op's answer ─────────────────────────────────────────────────────────────────────────
    def test_the_rates_offer_is_section_4_5_exactly_refundable_first(self):
        res = {"hotel_name": "Testhotel", "rates": [RATES[1], {**RATES[0], "local_tax": {"amount_minor": 1200, "currency": "EUR"}},
                                                    {**RATES[0], "refundable": "unknown", "room_name": "Loft Testmar", "board": "unknown"}]}
        self.assertEqual(SD.offer(res, {"nights": 3, "check_in": "2037-11-08", "adults": 2}),
                         "Here's what Testhotel has for 3 nights from Sun 8 Nov 2037, 2 adults, checked just now: "
                         "1. “Suite Testmar” (as listed), breakfast: €1240.00, taxes included, plus €12.00 local tax paid at the hotel. "
                         "Free cancellation until 1 Nov 2037. "
                         "2. “Loft Testmar” (as listed): €1240.00, taxes included. Cancellation terms not stated. "
                         "3. “Room Testmar” (as listed), room only: €990.00, taxes included. Non-refundable. "
                         "Reply with the number of the one you'd like.")
        self.assertEqual(SD._terms({**RATES[0], "free_until_date": None}), "Free cancellation; the deadline is confirmed before you pay.")

    def test_none_left_and_min_stay_are_section_4_words(self):
        self.fake.answers["stays.check"] = [ok({"item_ref": ITEM, "measured_at": "x", "availability": "sold_out", "rates": [], "recheck": "gone",
                                                "min_stay_nights_read": None, "compared_to": None}),
                                            ok({"item_ref": ITEM, "measured_at": "x", "availability": "available", "rates": [],
                                                "recheck": "min_stay", "min_stay_nights_read": 4, "compared_to": None})]
        self.assertEqual(self.turn(SD.check_stay, CHECK)["say"], "We've just checked: there are no rooms left for these dates.")
        self.assertEqual(self.turn(SD.check_stay, {**CHECK, "nights": 2})["say"], "This hotel requires at least 4 nights for these dates.")

    def test_a_null_hotel_name_has_no_section_4_5_row_so_the_unreachable_words(self):
        self.fake.answers["stays.check"][1]["result"]["hotel_name"] = None   # nullable in stays_check_out
        with self.assertLogs("agapi.stay_door", "WARNING"):
            r = self.turn(SD.check_stay, CHECK)
        self.assertEqual((r["status"], r["say"]), ("refused", SD.W["unreachable"]))
        sent = self.fake.of("stays.check")[0]
        self.assertEqual(sent["body"], {"hotel_id": "h1234567", "check_in": "2037-11-08", "nights": 3, "adults": 2, "children": 0,
                                        "rooms": 1, "profile": "luxuryoffseason"})   # Q96 · the site's /h/<id> is stays.check's hotel_id

    def test_a_missing_detail_is_asked_never_defaulted(self):
        r = self.turn(SD.check_stay, {k: v for k, v in CHECK.items() if k != "children"})
        self.assertEqual((r["status"], r["missing"]), ("ask", "children"))
        self.assertEqual(self.fake.seen, [])

    def _with_facts(self):
        """stays.check's answer carries hotel_name and check_out since contract 1.145.0 (setUp's)."""

    def test_pick_opens_the_trip_by_the_door_form_then_holds_and_reads_back_in_section_4_5_words(self):
        self._with_facts()
        self.turn(SD.check_stay, CHECK)
        r = self.turn(SD.hold_stay, {"rate": 1})
        self.assertEqual(r["say"], "To confirm: Testhotel, “Suite Testmar” (as listed), breakfast, 3 nights from Sun 8 Nov 2037 to Wed 11 Nov 2037, "
                                   "2 adults. Total EUR 1,240.00, taxes included. Free cancellation until 1 Nov 2037. Reply YES to book it.")
        og = self.fake.of("trips.open_guest")[0]
        self.assertEqual(og["body"], {"door": {"person_ref": "usr_w5", "wa_id": WA["wa_id"]}, "item_ref": ITEM})   # Q79: AgAPI checks it
        self.assertEqual(og["headers"]["idempotency-key"], "opengst_" + ITEM)
        hold = self.fake.of("trip.hold")[0]
        self.assertEqual(hold["body"], {"end_user": "usr_w5", "items": [{"kind": "stay", "ref": ITEM, "nights": 3,
                                                                          "observation_id": RATES[0]["observation_id"]}]})
        self.assertNotIn("agapi-approval-id", hold["headers"])

    def test_a_non_refundable_read_back_says_so_always(self):
        self._with_facts()
        self.turn(SD.check_stay, CHECK)
        r = self.turn(SD.hold_stay, {"rate": 2})   # ordered: the non-refundable rate is second
        self.assertIn("This rate is non-refundable: once booked, you can't cancel it for a refund. Reply YES to book it.", r["say"])

    def test_no_refusal_by_name_is_left_for_the_offer_or_the_read_back(self):
        self.assertEqual(set(SD.NEEDS), {"cancel_proof", "cancel_refund"})   # P216: hotel_name, check_out, the number are AgAPI's now
        self.turn(SD.check_stay, CHECK)
        r = self.turn(SD.hold_stay, {"rate": 1})
        self.assertEqual(r["status"], "read_back")
        self.assertEqual(self.noted, [])

    def test_details_not_given_names_exactly_the_missing_fields(self):
        self._with_facts()
        self.fake.answers["trips.open_guest"] = no(409, "upstream_refused", "x", {"rule": "details_not_given", "missing": ["given_name", "phone"]})
        self.turn(SD.check_stay, CHECK)
        self.assertEqual(self.turn(SD.hold_stay, {"rate": 1})["say"], "Before I can book, I need your first name and phone number.")
        self.assertEqual(self.fake.of("trip.hold"), [])

    def test_only_on_whatsapp_where_the_number_proves_who(self):
        self._with_facts()
        self.turn(SD.check_stay, CHECK)
        r = self.turn(SD.hold_stay, {"rate": 1}, wa=False)
        self.assertEqual(r["say"], SD.W["unreachable"])
        self.assertEqual(self.fake.of("trips.open_guest") + self.fake.of("trip.hold"), [])

    def test_the_payment_link_after_a_later_yes_built_in_227(self):
        self._with_facts()
        self.fake.answers["trips.payment_page"] = ok({"hold_id": "hld_w5", "payment_url": "https://luxuryoffseason.vercel.app/pay/TOKEN",
                                                      "expires_at": "2037-01-01T01:00:00Z"})
        self.turn(SD.check_stay, CHECK)
        self.turn(SD.hold_stay, {"rate": 1})
        self.assertEqual(self.turn(SD.stay_pay_link, said="hmm, what's the total?")["status"], "ask")
        self.assertEqual(self.fake.of("trips.payment_page"), [])
        r = self.turn(SD.stay_pay_link, said="YES")
        self.assertEqual(r["say"], "Thank you. Pay here to book it: https://luxuryoffseason.vercel.app/pay/TOKEN. You'll see the same total "
                                   "on that page, and nothing is booked until you pay. This link is for you only.")
        sent = self.fake.of("trips.payment_page")[0]
        self.assertEqual(sent["body"], {"hold_id": "hld_w5"})
        self.assertNotIn("idempotency-key", sent["headers"])   # a read

    # ── keys made once ──────────────────────────────────────────────────────────────────────────────────────────────────────────
    def test_the_seat_still_reading_is_the_same_key_next_time_and_a_new_ask_is_a_new_key(self):
        first = self.fake.answers["stays.check"]
        self.fake.answers["stays.check"] = [no(409, "idempotency_in_flight", "in flight", {"retry_after_s": 20}), first, first]
        self.assertEqual(self.turn(SD.check_stay, CHECK)["status"], "checking")
        # P262 · the same ask while it is under way is NOT sent again from the turn: the step stands (Stand by); its watch sends the
        # SAME key (tests/test_p262_stay_steps proves the watch); a different ask is a new key
        self.assertEqual(self.turn(SD.check_stay, CHECK)["say"], SD.W["stand_by"])
        self.assertEqual(self.mem[(ACCOUNT, SD.KIND)][SD.WAIT]["key"], self.fake.of("stays.check")[0]["headers"]["idempotency-key"])
        self.turn(SD.check_stay, {**CHECK, "nights": 4})
        k = [s["headers"]["idempotency-key"] for s in self.fake.of("stays.check")]
        self.assertEqual(len(k), 2)
        self.assertNotEqual(k[0], k[1])
        self.assertTrue(all(re.fullmatch(r"[A-Za-z0-9_-]{16,128}", x) for x in k))

    def test_the_same_pick_again_is_the_same_hold_at_agapi(self):
        self._with_facts()
        self.turn(SD.check_stay, CHECK)
        self.turn(SD.hold_stay, {"rate": 1})
        self.turn(SD.hold_stay, {"rate": 1})
        self.assertEqual(len({s["headers"]["idempotency-key"] for s in self.fake.of("trip.hold")}), 1)

    # ── the outcome, and what waits on CR (P183) ────────────────────────────────────────────────────────────────────────────────
    def test_each_outcome_is_section_4_5_and_taaps_reference_never(self):
        W = SD.W
        for o, said in (({"kind": "AWAITING_PAYMENT"}, W["AWAITING_PAYMENT"]), ({"kind": "REQUESTED"}, W["REQUESTED"]),
                        ({"kind": "UNKNOWN"}, W["UNKNOWN"]), ({"kind": "FAILED", "why": "gone"}, W["gone"] + " " + SD.PENDING),
                        ({"kind": "REFUSED", "why": "refused"}, W["refused"] + " " + SD.PENDING),
                        ({"kind": "FAILED", "why": "payment_declined"}, W["payment_declined"]),
                        ({"kind": "FAILED", "why": "seat_unavailable"}, W["paid_not_booked"]), ({"kind": "FAILED"}, W["paid_not_booked"]),
                        ({"kind": "UNREACHABLE"}, W["paid_not_booked"]), ({"kind": "MYSTERY"}, W["unreachable"])):
            self.assertEqual(SD.outcome_say(o), said, o)
        self.assertIsNone(SD.outcome_say({"kind": "CONFIRMED", "reference": REF}))

    def test_confirmed_is_section_4_5_from_the_door_form_of_stays_manage_then_the_manage_url(self):
        self.turn(SD.check_stay, CHECK)
        self.turn(SD.hold_stay, {"rate": 1})
        self._paged()
        r = self.turn(SD.stay_status)
        self.assertEqual(r["say"], "You're booked at Testhotel, 3 nights from 8 Nov 2037. Your reservation number is 7K3Q-9TXM; we've "
                                   "emailed you a link to manage it. You can also open your booking here: " + MANAGE_URL +
                                   ". Please keep this link to yourself.")
        self.assertNotIn(REF, json.dumps(r))
        self.assertEqual(self.fake.of("acts.status")[0]["body"], {"intent_id": "int_w5"})
        self.assertEqual(self.fake.of("stays.manage")[0]["body"], {"door": {"person_ref": "usr_w5", "wa_id": WA["wa_id"]}, "item_ref": ITEM})
        self.assertNotIn("confirmed, and its details are in the email", pathlib.Path(SD.__file__).read_text())   # P200's interim: gone
        self.assertEqual(self.noted, [])

    def test_confirmed_without_a_manage_url_says_the_number_only(self):
        self.fake.answers["stays.manage"] = ok({k: v for k, v in MANAGED.items() if k != "manage_url"})
        self.turn(SD.check_stay, CHECK)
        self.turn(SD.hold_stay, {"rate": 1})
        self._paged()
        self.assertTrue(self.turn(SD.stay_status)["say"].endswith("we've emailed you a link to manage it."))

    def test_price_changed_is_followed_by_a_new_rates_offer_from_a_new_check(self):
        self._with_facts()
        self.turn(SD.check_stay, CHECK)
        self.turn(SD.hold_stay, {"rate": 1})
        self._paged()
        self.fake.answers["acts.status"] = ok({"acts": [{"outcome": {"kind": "FAILED", "why": "price_changed"}}]})
        r = self.turn(SD.stay_status)
        self.assertTrue(r["say"].startswith(SD.W["price_changed"] + " " + SD.PENDING + " Here's what Testhotel has for 3 nights"), r["say"])
        keys = [x["headers"]["idempotency-key"] for x in self.fake.of("stays.check")]
        self.assertEqual(len(set(keys)), 2)   # today's price is a new read

    def _paged(self):
        """P288 · the yes → its pay page (a hold is paid only there): from now on acts.status says how the stay stands."""
        self.fake.answers["trips.payment_page"] = ok({"hold_id": "hld_w5", "payment_url": "https://luxuryoffseason.vercel.app/pay/TOKEN",
                                                       "expires_at": "2037-01-01T01:00:00Z"})
        self.assertEqual(self.turn(SD.stay_pay_link, said="YES")["status"], "link")

    def _booked(self, **booking):
        self.fake.answers["stays.manage"] = ok({**MANAGED, **booking})
        self.turn(SD.check_stay, CHECK)
        self.turn(SD.hold_stay, {"rate": 1})
        return self.turn(SD.cancel_stay)

    def test_cancel_by_the_bookings_own_state_in_section_4_5_words(self):
        W = SD.W
        for booking, said in (({"cancellation": {"act_id": "act_c", "outcome": {"kind": "CONFIRMED"}},
                                "paid": {"amount_minor": 124000, "currency": "EUR", "state": "refunding"}},
                               "Cancelled. €1240.00 is on its way back to your card; banks take 5–7 working days."),
                              ({"cancellation": {"act_id": "act_c", "outcome": {"kind": "UNKNOWN"}}}, W["cancel_unknown"]),
                              ({"manageable": False, "can_cancel": False, "cancel_cost": None}, "This booking can no longer be changed."),
                              ({"cancel_cost": {**MANAGED["cancel_cost"], "kind": "non_refundable"}},
                               "This booking is non-refundable, so it can't be cancelled for a refund."),
                              ({"cancel_cost": {**MANAGED["cancel_cost"], "kind": "review"}},
                               "This booking can't be cancelled here. Contact us and quote your reservation number.")):
            self.mem.clear(); self.noted.clear(); self.fake.seen.clear()
            self.assertEqual(self._booked(**booking)["say"], said, booking)
            self.assertEqual(self.fake.of("trip.cancel"), [])

    def test_a_cancel_that_asks_reply_cancel_is_refused_by_name_and_nothing_is_cancelled(self):
        """free / penalty / not_stated end "Reply CANCEL": the yes needs the manage link's token (AP5) and free / penalty name a refund
        figure — neither is a field a door gets (CR). §4.5's interim row is said, never the Unreachable words (nothing was being booked)."""
        for kind, needs in (("free", ["cancel_proof", "cancel_refund"]), ("penalty", ["cancel_proof", "cancel_refund"]),
                            ("not_stated", ["cancel_proof"])):
            self.mem.clear(); self.noted.clear(); self.fake.seen.clear()
            r = self._booked(cancel_cost={**MANAGED["cancel_cost"], "kind": kind})
            self.assertEqual((r["status"], r["needs"], r["say"]), ("not_built", needs, SD.W["cancel_not_yet"]), kind)
            self.assertEqual(self.fake.of("trip.cancel"), [])
            self.assertTrue(self.noted)

    # ── K27 · the door holds no booking rule, price, term, deadline or Stripe key ──────────────────────────────────────────────
    def test_k27_nothing_of_the_engines_lives_in_the_door(self):
        import ast
        tree = ast.parse(pathlib.Path(SD.__file__).read_text())
        tree.body = [n for n in tree.body if not (isinstance(n, ast.Expr) and isinstance(getattr(n, "value", None), ast.Constant))]
        src = ast.unparse(tree)   # the code, without the docstring and comments that NAME what isn't here
        self.assertNotRegex(src.lower(), r"stripe|sk_(live|test)|pk_(live|test)")
        self.assertNotRegex(src, r"amount_minor\s*[-+*/]|[-+*/]\s*amount_minor|timedelta|date\.today|datetime\.now")
        self.assertNotRegex(src, r"['\"](?:€|\$|£)\s?\d")


if __name__ == "__main__":
    unittest.main()
