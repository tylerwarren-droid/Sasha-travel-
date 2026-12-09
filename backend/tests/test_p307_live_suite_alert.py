"""P307 · THE SCHEDULED FLIGHT SUITE IS NO LONGER SILENT, AND ITS FAILING CASES ARE FIXED AT THEIR CAUSE.

  1. A failed run tells the founder: ONE email, to the address in HIS RECORD (model_health._founder_address, as every health alert),
     with the summary and the failing lines. SASHA_FOUNDER_EMAIL (retired 13 Oct, Sasha 254) is read nowhere; the address is never logged.
  2. "flights to Hanoi on 14 November", said on 9 December: the day is read by the ONE date reader (agapi.said.days_in) — 14 November
     NEXT year — never the model's past (or missing) year, which Duffel refused (422) and which sent the guest to the legacy list.

    cd backend && python -m unittest tests.test_p307_live_suite_alert -v
"""
from __future__ import annotations

import asyncio
import os
import pathlib
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

import sasha_clock as CLOCK
from app.services import duffel as D
from scripts import live_suite as LS

BACKEND = pathlib.Path(__file__).resolve().parents[1]
FOUNDER = "founder@example.test"
FAILED = {"ok": False, "summary": "flight suite: 15/18 passed in 26s — FAILED: ['W1 web: flights to Hanoi listed from Madrid']",
          "fails": ["FAIL · W1 web: flights to Hanoi listed from Madrid — I can check flight options — just tell me your departure date."]}


def run(c):
    return asyncio.run(c)


class TheAlertFires(unittest.TestCase):
    def setUp(self):
        self.sent = []

        async def send(msg):
            self.sent.append(msg)
            return {"sent": True, "why": None}
        for p in (mock.patch.object(LS, "SEND", send), mock.patch.dict(os.environ, {"SASHA_EMAIL_FROM": "sasha@example.test"})):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("SASHA_FOUNDER_EMAIL", None)

    def test_a_failed_run_emails_the_founder_at_his_record_s_address_once(self):
        with mock.patch.object(LS, "run_once", mock.AsyncMock(return_value=dict(FAILED))), \
             mock.patch("app.services.model_health._founder_address", mock.AsyncMock(return_value=FOUNDER)), \
             self.assertLogs(LS.log, level="ERROR") as logs:
            r = run(LS.check())
        self.assertFalse(r["ok"])
        self.assertEqual(len(self.sent), 1)
        m = self.sent[0]
        self.assertEqual(m["to"], FOUNDER)
        self.assertIn("FAILED", m["subject"])
        self.assertIn(FAILED["summary"], m["text"])
        self.assertIn(FAILED["fails"][0], m["text"])
        self.assertNotIn(FOUNDER, "\n".join(logs.output), "the address is never logged")
        self.assertIn("founder told", "\n".join(logs.output))

    def test_a_passing_run_sends_nothing(self):
        with mock.patch.object(LS, "run_once", mock.AsyncMock(return_value={"ok": True, "summary": "flight suite: 18/18", "fails": []})), \
             mock.patch("app.services.model_health._founder_address", mock.AsyncMock(return_value=FOUNDER)):
            run(LS.check())
        self.assertEqual(self.sent, [])

    def test_no_founder_address_is_said_in_the_log_and_nothing_is_sent(self):
        with mock.patch.object(LS, "run_once", mock.AsyncMock(return_value=dict(FAILED))), \
             mock.patch("app.services.model_health._founder_address", mock.AsyncMock(return_value=None)), \
             self.assertLogs(LS.log, level="ERROR") as logs:
            run(LS.check())
        self.assertEqual(self.sent, [])
        self.assertIn("no founder address", "\n".join(logs.output))

    def test_the_retired_name_is_read_nowhere(self):
        for p in BACKEND.rglob("*.py"):
            rel = p.relative_to(BACKEND).as_posix()
            if rel.startswith(("tests/", "venv/", ".venv/")):
                continue
            src = p.read_text(encoding="utf-8", errors="ignore")
            self.assertNotRegex(src, r"getenv\(\s*[\"']SASHA_FOUNDER_EMAIL|environ\S*\[\s*[\"']SASHA_FOUNDER_EMAIL", rel)


def model_said(date_):
    """The fast model's extraction, as it answered on 9 Dec: Hanoi, 2 adults, and the date it chose."""
    raw = '{"origin_query": null, "destination_query": "Hanoi", "departure_date": %s, "return_date": null, "cabin_class": null, "adults": 2}' % (
        "null" if date_ is None else f'"{date_}"')
    return mock.AsyncMock(return_value=SimpleNamespace(content=[SimpleNamespace(text=raw)]))


class TheDayIsTheOneReaders(unittest.TestCase):
    """Through the extractor the flight search uses (_extract_search), with the model's three observed answers."""
    def setUp(self):
        CLOCK.pin(datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc))
        self.addCleanup(CLOCK.release)

    def extract(self, words, model_date, context=""):
        from app.services import llm
        with mock.patch.object(llm.client.messages, "create", model_said(model_date)):
            return run(D._extract_search(words, context=context))

    def test_a_day_and_month_already_past_this_year_is_next_year_s(self):
        for model_date in ("2026-11-14", None, "2025-11-14"):   # the model's past day, its null, its last year
            self.assertEqual(self.extract("find me flights to Hanoi on 14 November for 2", model_date)["departure_date"], "2027-11-14",
                             model_date)

    def test_a_day_still_to_come_this_month_is_this_year_s(self):
        self.assertEqual(self.extract("find me flights to Hanoi on 18 December for 2", "2026-12-18")["departure_date"], "2026-12-18")
        self.assertEqual(self.extract("find me flights to Hanoi on 5 December for 2", "2025-12-05")["departure_date"], "2027-12-05")

    def test_the_day_named_in_an_earlier_turn_is_read_the_same_way(self):
        q = self.extract("from Madrid please", None, context="user: flights to Hanoi on 14 November for 2\nassistant: From where?")
        self.assertEqual(q["departure_date"], "2027-11-14")

    def test_a_model_date_the_words_never_gave_is_kept_only_if_it_has_not_passed(self):
        self.assertIsNone(self.extract("flights to Hanoi next Friday", "2026-11-13")["departure_date"])     # past: asked, never sent
        self.assertEqual(self.extract("flights to Hanoi next Friday", "2026-12-18")["departure_date"], "2026-12-18")

    def test_a_past_date_never_reaches_duffel(self):
        sent = []

        async def request(method, path, params=None, body=None):
            sent.append(body)
            return {"offers": []}
        with mock.patch.object(D, "duffel_enabled", return_value=True), mock.patch.object(D, "_request", request), \
             mock.patch.object(D, "_resolve_place", mock.AsyncMock(side_effect=lambda q: {"Hanoi": "HAN"}.get(q, "MAD"))):
            from app.services import llm
            with mock.patch.object(llm.client.messages, "create", model_said("2026-11-14")):
                run(D.search_flights_from_text("find me flights to Hanoi on 14 November for 2"))
        self.assertEqual([b["data"]["slices"][0]["departure_date"] for b in sent], ["2027-11-14"])


if __name__ == "__main__":
    unittest.main()
