"""S-81 · payments: tier 0 and the mock card's removal (§7 tests 1, 2, 3, 6, 7). Offline.

    cd backend && python -m unittest tests.test_payments_s81 -v
"""
from __future__ import annotations

import asyncio
import pathlib
import unittest
from unittest import mock

from booking_signer import calls as C, reservation as RS

ROOT = pathlib.Path(__file__).resolve().parents[1]
ACCOUNT = "88888888-8888-4888-8888-888888888888"


def run(c):
    return asyncio.get_event_loop().run_until_complete(c)


class TheMockCardIsGone(unittest.TestCase):
    def test_7_no_saved_card_anywhere_it_could_render(self):
        """'I've completed the payment with your card ending in 1003' was said with no payment: a fake success."""
        src = (ROOT / "app" / "services" / "conductor.py").read_text(encoding="utf-8")
        for gone in ("SAVED_CARD_LAST4", "saved_card_payload", "CARD_QUESTION_MARKER", "pay_saved_card", "completed the payment"):
            self.assertNotIn(gone, src, gone)
        self.assertIn('"saved_card": None', src)

    def test_the_book_it_turn_opens_the_real_payment(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        from app.services import conductor
        r = run(conductor.run_book_trip_intent("book the whole trip", []))
        self.assertEqual(r["data"]["action"], "await_payment")
        self.assertIn("nothing is charged or booked", r["response"])

    def test_reserve_refuses_a_saved_card(self):
        asyncio.set_event_loop(asyncio.new_event_loop())
        from fastapi.testclient import TestClient
        from app.main import app
        r = TestClient(app).post("/api/payments/reserve", json={"offer_id": "x", "payment_method": "saved_card", "card_last4": "1003"})
        self.assertIn(r.status_code, (401, 404, 422))
        if r.status_code == 422:
            self.assertIn("no card is on file", r.text)


class Reading:
    def __init__(self, words, raised=()):
        self.state, self.outcome, self.venue_words, self.raised = "answered", "unclear", words, list(raised)


class Tier0(unittest.TestCase):
    def test_no_deposit_request_is_built_from_the_venues_words(self):
        """Sasha 424 · Q1 (KANOE 27 Nov 19:02): a deposit is a booking term, and a term is AgAPI's fact. S-81's request built from
        the venue's words (its store, its read-back, its approve route, its WhatsApp question) is deleted at source; the call still
        STOPS on their deposit words (call_routes.deposit_asked) and Sasha agrees to nothing."""
        import importlib.util
        from booking_signer import call_routes as CR, guest_whatsapp as GW, routes as RT
        self.assertIsNone(importlib.util.find_spec("booking_signer.payments_t0"))
        self.assertFalse(hasattr(GW, "push_payment_question"))
        self.assertNotIn("payment", GW.SASHAS_OWN)
        self.assertFalse([r for r in RT.router.routes if "/payments/" in getattr(r, "path", "")])
        self.assertEqual(CR.deposit_asked(Reading("Sí. / Pero necesitamos una señal de 20 euros por tarjeta.")), "Pero necesitamos una señal de 20 euros por tarjeta.")
        self.assertIsNone(CR.deposit_asked(Reading("Sí, perfecto, os esperamos.")))

    def test_2_the_call_agrees_to_no_money_and_a_money_yes_stays_unclear(self):
        self.assertTrue(RS.CONSTRAINTS["no_card"])                              # Sasha never gives a card
        # Sasha 254 · R8 (Tyler: deposits are REFUSED, never asked about): the rules' own call rule — no amount, no payment link
        from agapi.booking_rules import booking_rules as BR
        self.assertEqual(C.DEPOSIT_RULE, BR.CALL_RULES[1] + " ")
        for must in ("Agree to no deposit", "give no card", "end the call", "never ask the amount"):
            self.assertIn(must, C.DEPOSIT_RULE)
        for never in ("payment link", "get the amount", "ask how they take it"):
            self.assertNotIn(never, C.DEPOSIT_RULE)
        for never in ("card number", "cvv", "expiry"):
            self.assertNotIn(never, C.DEPOSIT_RULE.lower())
        self.assertIsNotNone(C._MONEY.search("Sí, pero hay que dejar 20 euros de señal"))

    def test_6_no_column_holds_a_card_number(self):
        import re
        for p in (ROOT / "booking_signer" / "sql").glob("*.sql"):
            self.assertIsNone(re.search(r"\b(pan|card_number|cvc|cvv)\b\s+(text|varchar|bigint)", p.read_text(encoding="utf-8").lower()), p.name)


if __name__ == "__main__":
    unittest.main()
