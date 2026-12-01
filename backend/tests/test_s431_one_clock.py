"""Sasha 431 · THE ONE CLOCK — the gate pins the day as the person and the model live it, so its recorded replies hold on every day.

Found (rows 2312, 2315): a reply that acts with a date ("Saturday" → 2026-12-05) was replayed only on its own day, so the first deploy of
every new day failed or went live. Now every read of the time is a call to sasha_clock, and its name says what it means: now()/today()
(the LIVED day — pinned by the gate) or real_now()/real_today() (the machine's time — caps, timestamps, TTLs, deletion windows).

    cd backend && python -m unittest tests.test_s431_one_clock -v
"""
from __future__ import annotations

import pathlib
import unittest
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import sasha_clock as C

ROOT = pathlib.Path(__file__).resolve().parents[1]
UTC = timezone.utc
MADRID = ZoneInfo("Europe/Madrid")


def at(*a):
    return datetime(*a, tzinfo=UTC)


class NoClockButTheOne(unittest.TestCase):
    def test_no_module_reads_the_clock_directly(self):
        from scripts import stage_b_clock_431 as SB
        left = [(rel, len(SB.reads(p.read_text()))) for rel, p in SB.files() if SB.reads(p.read_text())]
        self.assertEqual(left, [], "a direct datetime.now / utcnow / date.today — run scripts/stage_b_clock_431.py, then choose lived or real")

    def test_the_converter_finds_every_form(self):
        from scripts import stage_b_clock_431 as SB
        src = ("from datetime import datetime, date as _d\nimport datetime as dtm\n"
               "a = datetime.now(UTC)\nb = datetime.utcnow()\nc = _d.today()\nd = dtm.datetime.now()\ne = dtm.date.today()\n"
               "f = f\"{datetime.now(UTC):%H}\"\ng = __import__(\"datetime\").datetime.now()\n")
        self.assertEqual(len(SB.reads(src)), 7)
        out = SB.convert(src)
        self.assertEqual(SB.reads(out), [])
        self.assertIn("import sasha_clock as _CLOCK", out)
        self.assertNotIn("_CLOCK.now(", out)                                         # a converted read keeps the machine's time

    def test_backend_app_keeps_its_lived_reads_through_a_cto_drop(self):
        from scripts import stage_b_clock_431 as SB
        for rel, _old, new in SB.LIVED_IN_APP:
            self.assertIn(new, (ROOT / rel).read_text(), rel)


class TheClock(unittest.TestCase):
    def tearDown(self):
        C.release()

    def test_pinned_it_runs_on_from_the_pin_and_the_real_time_never_moves(self):
        C.pin(at(2026, 12, 1, 15, 40))
        self.assertEqual(C.today(UTC), date(2026, 12, 1))
        self.assertLess(abs((C.now(UTC) - at(2026, 12, 1, 15, 40)).total_seconds()), 5)
        self.assertGreater(C.real_now(UTC), at(2026, 12, 1, 15, 39))                   # never pinned
        self.assertIsNone(C.now().tzinfo)                                              # no tz: naive local, as datetime.now()
        C.release()
        self.assertLess(abs((C.now(UTC) - C.real_now(UTC)).total_seconds()), 1)

    def test_a_pin_is_an_instant_never_a_bare_day(self):
        with self.assertRaises(ValueError):
            C.pin(datetime(2026, 12, 1, 12, 0))


class TheLivedReadersFollowThePin(unittest.TestCase):
    """Each reader of the day as lived, with the clock pinned far from today: what she is told, which day a word names, the year a date
    falls in, the replay's own day. And the machine's day — the caps — does not move."""

    def tearDown(self):
        C.release()

    def test_what_she_is_told_and_the_tools_day(self):
        from app.agent import sasha as S
        with C.pinned(at(2027, 12, 30, 12, 0)):
            self.assertIn("Today is Thursday 30 December 2027.", S.system_prompt(C.now(UTC)))
        src = (ROOT / "app" / "agent" / "sasha.py").read_text()
        self.assertIn("system_prompt(_CLOCK.now(timezone.utc))", src)
        self.assertIn('f"Today is {_CLOCK.today().isoformat()}.', src)

    def test_the_replays_day_is_the_gates_and_the_caps_day_is_real(self):
        from booking_signer import model_gateway as MG
        with C.pinned(at(2026, 12, 1, 15, 40)):
            self.assertEqual(MG.recorded_on(), "2026-12-01")
            self.assertEqual(MG._today(), C.real_now(MADRID).date().isoformat())        # caps count the machine's day

    def test_a_dated_reply_recorded_on_the_gates_day_is_usable_on_any_later_real_day(self):
        from booking_signer import model_gateway as MG
        got = {"reply": {"content": [{"type": "tool_use", "name": "hold_venue", "input": {"day": "2026-12-05"}}]}, "day": "2026-12-01"}
        with C.pinned(at(2026, 12, 1, 15, 40)):
            self.assertTrue(MG.dated(got))
            self.assertIsNone(__import__("asyncio").run(MG._unusable(got)))
        with C.pinned(at(2027, 3, 9, 15, 40)):                                         # unpinned on another day: expired, as before
            self.assertIn("acts with a date", __import__("asyncio").run(MG._unusable(got)))


class DatedCases(unittest.TestCase):
    """Tyler's dated tests (row 2315): the real calendar's edges, each on a pinned clock, through the readers the turn uses."""

    def tearDown(self):
        C.release()

    def test_year_end_saturday_and_the_2nd_fall_in_the_new_year(self):
        from booking_signer import handoff as H, plan_store as PS
        from agapi import said as SD, venues as V
        with C.pinned(at(2027, 12, 30, 12, 0)):                                        # Thursday 30 Dec 2027
            self.assertEqual(H.plain_date("Saturday at 9pm"), "2028-01-01")
            self.assertEqual(SD.days_in("the 2nd", V._today("ES")), [date(2028, 1, 2)])
            self.assertEqual(PS.dates_of("from 5 January for 3 nights", 3, C.today(UTC))[0], date(2028, 1, 5))
        with C.pinned(at(2027, 12, 31, 12, 0)):
            self.assertEqual(SD.days_in("tomorrow", V._today("ES")), [date(2028, 1, 1)])

    def test_saturday_said_on_a_saturday_night_is_that_saturday(self):
        from booking_signer import handoff as H
        from agapi import said as SD, venues as V
        with C.pinned(at(2027, 11, 13, 22, 30)):                                       # Sat 23:30 in Madrid, 22:30 in Lisbon
            self.assertEqual(V._today("ES"), date(2027, 11, 13))
            self.assertEqual(SD.days_in("Saturday", V._today("ES")), [date(2027, 11, 13)])
            self.assertEqual(H.plain_date("Saturday"), "2027-11-13")

    def test_near_midnight_each_reader_has_its_own_zones_day(self):
        from booking_signer import handoff as H
        from agapi import said as SD, venues as V
        with C.pinned(at(2027, 3, 27, 23, 30)):                                        # Madrid Sun 00:30 · Lisbon/UTC Sat 23:30
            self.assertEqual(V._today("ES"), date(2027, 3, 28))
            self.assertEqual(H._today(None), date(2027, 3, 27))
            self.assertEqual(SD.days_in("tomorrow", V._today("ES")), [date(2027, 3, 29)])

    def test_dst_the_pinned_clock_keeps_the_zones_own_offset(self):
        with C.pinned(at(2027, 3, 28, 0, 30)):                                         # before Madrid's spring change (01:00 UTC)
            self.assertEqual(C.now(MADRID).utcoffset(), timedelta(hours=1))
        with C.pinned(at(2027, 3, 28, 1, 30)):                                         # after it
            self.assertEqual(C.now(MADRID).utcoffset(), timedelta(hours=2))
            self.assertEqual(C.today(MADRID), date(2027, 3, 28))
        with C.pinned(at(2027, 10, 31, 0, 30)):                                        # the autumn change: still the 31st, on summer time
            self.assertEqual((C.today(MADRID), C.now(MADRID).utcoffset()), (date(2027, 10, 31), timedelta(hours=2)))


class TheGate(unittest.TestCase):
    GATE = (ROOT / "scripts" / "gate.py").read_text()

    def test_the_verdict_runs_on_the_gates_day_and_the_proofs_on_the_real_one(self):
        from scripts import gate as G
        self.assertEqual(G.GATE_DAY, at(2026, 12, 1, 15, 40))
        g = self.GATE
        self.assertLess(g.index("_CLK.pin(GATE_DAY)"), g.index("a = await F.main()"))           # pinned before the first suite
        self.assertLess(g.index('print(f"\\nDEPLOY GATE:'), g.index("_CLK.release()"))           # released after the verdict …
        self.assertLess(g.index("_CLK.release()"), g.index("await voice_proof.run("))            # … before the sandbox booking
        self.assertLess(g.index("_CLK.release()"), g.index("await pay_proof.run()"))

    def test_the_sandbox_booking_runs_every_deploy_spaced_by_agapis_own_r10(self):
        g = self.GATE
        self.assertIn("_BR.MIN_MINUTES_BETWEEN_CALLS_SAME_VENUE", g)                          # AgAPI's rule, never a copy of 30
        self.assertNotRegex(g, r"\b30\s*\*\s*60\b|minutes=30")
        self.assertNotIn("if not bad and not live:", g)                                        # no longer only on a live day
        self.assertIn("await _MGl.mark_voice_proof(outcome)", g)


if __name__ == "__main__":
    unittest.main()
