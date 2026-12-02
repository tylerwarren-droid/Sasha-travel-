"""Sasha 433 · Julia and the deploy gate on AgAPI 1.125.0 (Phase 1, deliverable 2; Tyler 1 Dec).

  · what a level reads is AgAPI's published table (RULES["offseason.deltas"].level_reads) — a field the level does not read is never sent;
  · a key or hotel AgAPI does not hold (unknown_key / not_in_destination) is a fact Julia says — never "unread", never "not measured";
  · a window is its PARTS (Q88a): the post-check reads the parts, never the deprecated label/from/to, and a month between parts is unsaid;
  · the gate proves every AgAPI host Sasha routes to serves the version the package sends, and refuses otherwise;
  · the gate's sandbox booking records what happened: a proof that booked nothing is a failure, and only a booking counts toward R10.

    cd backend && python -m unittest tests.test_s433_agapi_1125 -v
"""
from __future__ import annotations

import asyncio
import pathlib
import unittest
from unittest import mock

import kanoe_contract as KC
from agapi import agapi_route as AR
from booking_signer import model_gateway as MG
from products.luxury import postcheck as PC, reader as R

ROOT = pathlib.Path(__file__).resolve().parents[1]


def run(c):
    return asyncio.run(c)


class WhatALevelReads(unittest.TestCase):
    def test_the_table_is_the_packages(self):
        table = KC.RULES[KC.OP.OFFSEASON_DELTAS]["level_reads"]
        for lv in R.PHASE1_LEVELS:
            self.assertEqual(R.level_reads(lv), table[lv])
        src = (ROOT / "products" / "luxury" / "reader.py").read_text()
        self.assertNotIn('"hotel_id"', src)                                  # no field name typed in the reader
        self.assertNotIn("_STAY_ONLY", src)

    def test_a_field_its_level_does_not_read_is_never_sent(self):
        b = R.request_body({"level": "destination", "destination_key": "seed:3", "hotel_id": "h9", "check_in": "2027-01-01"})
        self.assertEqual(b, {"level": "destination", "destination_key": "seed:3"})
        b = R.request_body({"level": "hotel", "destination_key": "seed:3", "hotel_id": "h9", "nights": "3"})
        self.assertEqual(b, {"level": "hotel", "destination_key": "seed:3", "hotel_id": "h9"})

    def test_the_tool_offers_exactly_phase_ones_fields(self):
        props = set(R.tool_input_schema()["properties"])
        want = {"level", R.NAMED} | {f for lv in R.PHASE1_LEVELS for f in (*R.level_reads(lv)["required"], *R.level_reads(lv)["optional"])}
        self.assertEqual(props, want)


class ARefusedKeyIsAFact(unittest.TestCase):
    def _deltas(self, env):
        async def post(url, key, op, body, timeout, **kw):
            return env
        async def client_for(family, *a, **k):
            return ("https://agapi.test", "k")
        with mock.patch.object(AR, "post", post), mock.patch.object(AR, "client_for", client_for):
            return run(R.deltas({"level": "hotel", "destination_key": "seed:3", "hotel_id": "h404"}))

    def test_not_in_destination_is_said_never_unread(self):
        got = self._deltas({"ok": False, "error": {"code": "invalid_input", "details": {"path": "/hotel_id", "rule": "not_in_destination"}}})
        self.assertEqual(got, {"ok": True, "result": {"not_held": {"field": "hotel_id", "value": "h404", "rule": "not_in_destination"}}})

    def test_unknown_key_likewise(self):
        got = self._deltas({"ok": False, "error": {"code": "invalid_input", "details": {"path": "/destination_key", "rule": "unknown_key"}}})
        self.assertEqual(got["result"]["not_held"]["rule"], "unknown_key")

    def test_any_other_refusal_stays_unread(self):
        got = self._deltas({"ok": False, "error": {"code": "invalid_input", "details": {"path": "/level", "rule": "not_at_level"}}})
        self.assertEqual(got, {"ok": False, "why": "invalid_input"})
        self.assertEqual(self._deltas({"ok": False, "error": {"code": "timeout"}}), {"ok": False, "why": "timeout"})

    def test_julia_is_told_what_not_held_means(self):
        from products.luxury import julia as J
        self.assertIn("not_held", J.prompt("en"))
        self.assertIn("never that it is not measured", J.prompt("en"))


def _item(parts_high, parts_low, deprecated):
    return {"kind": "gap", "gap_basis": "median_of_hotels", "gap_percent": 30, "hotels_counted": 8, "destination_name": "Cortina",
            "destination_key": "seed:9", "hotel_id": None, "hotel_name": None, "stay": None, "closure": None, "freshness": None,
            "observation_ids": {"high": ["o1"], "low": ["o2"]}, "measured_at": {"high": "2037-03-03T10:00:00Z", "low": "2037-03-03T10:00:00Z"},
            "windows": {"high": {**deprecated["high"], "parts": parts_high}, "low": {**deprecated["low"], "parts": parts_low}}}


class AWindowIsItsParts(unittest.TestCase):
    """EU 316 live: Cortina's high window was February and December, said as one span "February–December"."""
    CORTINA = _item(
        [{"label": "February", "from": "2037-02-08", "to": "2037-02-11"}, {"label": "December", "from": "2037-12-13", "to": "2037-12-16"}],
        [{"label": "June–August", "from": "2037-06-07", "to": "2037-08-12"}],
        {"high": {"label": "February–December", "from": "2037-02-01", "to": "2037-12-16"},      # the deprecated span, never read
         "low": {"label": "June–August", "from": "2037-06-07", "to": "2037-08-12"}})

    def check(self, text):
        return PC.check(text, [{"items": [self.CORTINA]}])

    def test_the_parts_are_said(self):
        self.assertEqual(self.check("Five-star rooms in Cortina started a median 30% lower in June–August than in February and "
                                    "December, measured in March."), (True, "ok"))

    def test_a_month_inside_a_part_is_measured(self):
        self.assertEqual(self.check("Cortina was 30% lower in July than in February, measured in March."), (True, "ok"))

    def test_a_month_between_two_parts_is_never_said(self):
        self.assertEqual(self.check("Cortina was 30% lower in July than in October, measured in March."), (False, "date"))

    def test_the_deprecated_from_is_never_read(self):
        self.assertEqual(self.check("Cortina was 30% lower from 1 June than in February, measured in March."), (False, "number"))

    def test_a_part_across_the_new_year(self):
        i = _item([{"label": "December–January", "from": "2037-12-13", "to": "2038-01-14"}],
                  [{"label": "May", "from": "2037-05-10", "to": "2037-05-13"}],
                  {"high": {"label": "x", "from": "2037-12-13", "to": "2038-01-14"}, "low": {"label": "May", "from": "2037-05-10", "to": "2037-05-13"}})
        self.assertEqual(PC.support([{"items": [i]}])["months"] >= {12, 1, 5}, True)
        self.assertNotIn(6, PC.support([{"items": [i]}])["months"])

    def test_the_postcheck_never_reads_the_deprecated_window_fields(self):
        src = (ROOT / "products" / "luxury" / "postcheck.py").read_text()
        self.assertNotIn('.get("from"), (w.get(side)', src)
        self.assertNotIn('.get(side) or {}).get("label")', src)


class EveryHostServesTheVersion(unittest.TestCase):
    def _served(self, answers):
        async def post(url, key, op, body, timeout, **kw):
            self.assertEqual(op, KC.OP.USAGE_GET)                             # one read, built by the package like every call
            return answers[url]
        urls = {t: AR.endpoint(t)[0] for t in AR.ENDPOINTS}
        with mock.patch.object(AR, "post", post):
            return run(AR.serves_contract()), urls

    def test_a_refusing_host_is_named_with_what_it_serves(self):
        urls = {t: AR.endpoint(t)[0] for t in AR.ENDPOINTS}
        answers = {urls["live"]: {"ok": True, "result": {}},
                   urls["sandbox"]: {"ok": False, "error": {"code": "version_unsupported", "details": {"supported": ["1.2", "1.1"]}}}}
        got, _ = self._served(answers)
        self.assertEqual(got["live"]["serves"], True)
        self.assertEqual((got["sandbox"]["serves"], got["sandbox"]["supported"], got["sandbox"]["sent"]), (False, ["1.2", "1.1"], KC.AGAPI_VERSION))

    def test_any_other_envelope_proves_the_version_and_no_envelope_proves_nothing(self):
        urls = {t: AR.endpoint(t)[0] for t in AR.ENDPOINTS}
        answers = {urls["live"]: {"ok": False, "error": {"code": "unauthenticated"}}, urls["sandbox"]: {"ok": False, "error": {"code": "timeout"}}}
        got, _ = self._served(answers)
        self.assertEqual((got["live"]["serves"], got["sandbox"]["serves"]), (True, None))

    def test_a_proxys_json_or_a_request_never_sent_proves_nothing(self):
        urls = {t: AR.endpoint(t)[0] for t in AR.ENDPOINTS}
        answers = {urls["live"]: {"status": "error", "message": "Application failed to respond"},          # an edge's JSON: no AgAPI code
                   urls["sandbox"]: {"ok": False, "error": {"code": "rate_limited", "details": {"retry_after_s": 9, "held": True}}}}   # post's own hold
        got, _ = self._served(answers)
        self.assertEqual((got["live"]["serves"], got["sandbox"]["serves"]), (None, None))
        answers[urls["sandbox"]] = {"ok": False, "error": {"code": "rate_limited", "details": {"retry_after_s": 9}}}       # AgAPI's own 429
        self.assertEqual(self._served(answers)[0]["sandbox"]["serves"], True)

    def test_every_host_is_the_one_tables(self):
        urls = {t: AR.endpoint(t)[0] for t in AR.ENDPOINTS}
        got, _ = self._served({u: {"ok": True, "result": {}} for u in urls.values()})
        self.assertEqual(set(got), set(AR.ENDPOINTS))

    def test_the_gate_refuses_unless_every_host_proved_it_before_any_suite(self):
        g = (ROOT / "scripts" / "gate.py").read_text()
        self.assertIn('if not all(r["serves"] is True for r in served.values()):', g)
        self.assertLess(g.index("await _ARv.serves_contract()"), g.index("a = await F.main()"))
        self.assertLess(g.index("await _ARv.serves_contract()"), g.index("places_fake.install()"))   # before any stand-in


class TheSandboxBookingRecordsWhatHappened(unittest.TestCase):
    def test_the_outcome_is_recorded_whole_and_a_failure_is_a_failure(self):
        seen = []

        class Store:
            async def mark_voice_proof(self, build, outcome):
                seen.append((build, outcome))

        with mock.patch.object(MG, "_replays", lambda: Store()), mock.patch.object(MG, "build", lambda: "b1"):
            run(MG.mark_voice_proof({"booked": False, "why": "no AgAPI act: nothing was sent"}))
            run(MG.mark_voice_proof({"booked": True, "act_id": "act_1"}))
        self.assertEqual(seen, [("b1", {"booked": False, "why": "no AgAPI act: nothing was sent"}), ("b1", {"booked": True, "act_id": "act_1"})])

    def test_the_proof_has_its_own_record_never_the_pass_record(self):
        src = (ROOT / "booking_signer" / "model_gateway.py").read_text()
        self.assertIn('f"gate_voice_proof:{build}"', src)
        self.assertNotIn("voice_proof_at", src)                               # 1 Dec's mark of a proof that booked nothing is never read

    def test_a_record_that_fails_never_fails_a_passed_deploy(self):
        g = (ROOT / "scripts" / "gate.py").read_text()
        for call in ("last = await _MGl.last_voice_proof()", "await _MGl.mark_voice_proof(outcome)"):
            before = g[:g.index(call)].rstrip().splitlines()[-1]
            self.assertTrue(before.strip().startswith("try:"), call)

    def test_the_gate_records_the_proofs_own_outcome(self):
        g = (ROOT / "scripts" / "gate.py").read_text()
        self.assertIn("outcome = await voice_proof.run(real_call, real_engine)", g)
        self.assertIn("await _MGl.mark_voice_proof(outcome)", g)
        vp = (ROOT / "scripts" / "voice_proof.py").read_text()
        self.assertIn('outcome = {"booked": True, "act_id": acts[0]', vp)      # booked only with an AgAPI act (Sasha 437: and its retry's one key)


import os
import tempfile
import uuid

PG = os.getenv("BOOKING_TEST_DATABASE_URL", "")
if not PG:
    try:
        import pgserver
        PG = pgserver.get_server(tempfile.mkdtemp(prefix="s433pg"), cleanup_mode="stop").get_uri()
    except Exception:
        PG = ""


@unittest.skipUnless(PG, "no real Postgres (BOOKING_TEST_DATABASE_URL / pgserver) — the Postgres proof did NOT run")
class TheProofsRecordOnPostgres(unittest.TestCase):
    """The two statements on a real Postgres, with production's sasha_measures (columns and CHECK read from it, 1 Dec)."""

    def test_recorded_read_back_and_only_a_booking_counts(self):
        import asyncpg

        async def go():
            db = "s433_" + uuid.uuid4().hex[:8]
            admin = await asyncpg.connect(PG)
            await admin.execute(f"create database {db}")
            await admin.close()
            url = PG.rsplit("/", 1)[0] + "/" + db if "?" not in PG else PG
            c = await asyncpg.connect(url)
            await c.execute("create table sasha_measures (id text primary key, kind text not null check (kind = any (array['turn','client',"
                            "'booking','daily','avatar','model_day','model_replay'])), at timestamptz not null default now(), day date not null, "
                            "data jsonb not null, mv integer not null, sasha text not null, agapi text, expires_at timestamptz not null)")
            await c.close()
            store = MG._PgReplays()
            with mock.patch.dict(os.environ, {"DATABASE_URL": url}):
                self.assertIsNone(await store.last_voice_proof())
                await store.mark_voice_proof("b1", {"booked": False, "why": "no AgAPI act"})       # no gate_pass row needed
                self.assertIsNone(await store.last_voice_proof())                                   # a failure is never a booking
                self.assertFalse(await store.passed("b1"))                                          # and never marks the build passed
                await store.mark_voice_proof("b2", {"booked": True, "act_id": "act_1"})
                first = await store.last_voice_proof()
                self.assertIsNotNone(first)
                await store.mark_voice_proof("b2", {"booked": True, "act_id": "act_2"})             # the same build again: replaced
                c = await asyncpg.connect(url)
                rows = await c.fetch("select id, data from sasha_measures order by id")
                await c.close()
            data = {r["id"]: json.loads(r["data"]) for r in rows}
            self.assertEqual(set(data), {"gate_voice_proof:b1", "gate_voice_proof:b2"})
            self.assertEqual((data["gate_voice_proof:b1"]["booked"], data["gate_voice_proof:b2"]["act_id"]), (False, "act_2"))
            self.assertIn("at", data["gate_voice_proof:b1"])

        import json
        run(go())


if __name__ == "__main__":
    unittest.main()
