"""P201 · W-6 step 10 · the off-season flight answer on WhatsApp, against a FAKE AgAPI (an in-process httpx transport answering as agapi
1.142.0's offseason.deltas does). DESIGN §4.2's words (the site's said.json, vendored), a percentage and dates, never a fare."""
from __future__ import annotations

import asyncio
import json
import re
import unittest
from datetime import datetime, timezone
from unittest import mock

import httpx

import kanoe_contract as KC
from agapi import agapi_route as AR
from agapi.v0 import Ctx
from products.luxury import flights as FL, said as SAY

WIN = {"high": {"label": "February and March", "from": "2037-02-01", "to": "2037-03-31",
                "parts": [{"label": "February and March", "from": "2037-02-01", "to": "2037-03-31"}]},
       "low": {"label": "June and July", "from": "2037-06-01", "to": "2037-07-31",
               "parts": [{"label": "June", "from": "2037-06-01", "to": "2037-06-30"}, {"label": "July", "from": "2037-07-01", "to": "2037-07-31"}]}}
ROUTE = {"origin": {"iata": "MAD", "label": "Madrid"}, "destination": {"seed_id": "s_dxb", "label": "Dubai"},
         "airport": {"iata": "DXB", "label": "Dubai"}, "gateway": False}
FARE = {"cabin": "business", "stops_class": "non_stop", "price_basis": "per_person", "depart_weekday": "Sunday", "weekdays": None,
        "trip_days": 3, "adults": 2}


def item(**kw):
    base = {"kind": "gap", "destination_key": "dubai", "destination_name": "Dubai", "hotel_id": None, "hotel_name": None, "windows": WIN,
            "gap_percent": 38, "gap_basis": "lowest_fare", "hotels_counted": None, "hotels_closed": None, "stay": None, "route": ROUTE,
            "fare": FARE, "closure": None, "observation_ids": {"high": ["obs_h"], "low": ["obs_l"]},
            "measured_at": {"high": "2036-11-03T09:00:00Z", "low": "2036-11-04T09:00:00Z"},
            "freshness": {"state": "fresh", "age_days": 1, "shown_until": "2036-11-10"}, "last_measured_at": None}
    return {**base, **kw}


NOT_MEASURED = item(kind="not_measured", windows=None, gap_percent=None, gap_basis=None, observation_ids=None, measured_at=None,
                    freshness=None, fare={k: None for k in FARE})
LIST = {"level": "destination", "as_of": "2036-11-05T00:00:00Z", "items": [{**item(kind="gap"), "route": None, "fare": None,
                                                                            "gap_basis": "median_of_hotels"}]}


def ok(result):
    return 200, {"ok": True, "result": result, "request_id": "req_x"}


class FlightAnswer(unittest.TestCase):
    def setUp(self):
        self.seen, self.levels = [], {}
        real = httpx.AsyncClient

        def handler(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content or b"{}")
            self.seen.append({"path": req.url.path, "body": body})
            a = LIST["items"] if body["level"] == "destination" else self.levels[body["level"]]
            status, env = a if isinstance(a, tuple) else ok({"level": body["level"], "as_of": "2036-11-05T00:00:00Z", "items": a})
            return httpx.Response(status, json=env)
        for p in (mock.patch.object(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)),
                  mock.patch.object(AR, "client_for", mock.AsyncMock(return_value=("https://agapi.invalid", "agp_test_p201")))):
            p.start()
            self.addCleanup(p.stop)

    def ask(self, **a):
        ctx = Ctx(account="00000000-0000-4000-8000-000000000201", surface="wa", user_said="", started=datetime(2037, 1, 1, tzinfo=timezone.utc))
        return asyncio.run(FL.flight_offseason(ctx, a))

    def test_section_4_2_words_a_percentage_and_dates_never_a_fare(self):
        mid = item(gap_percent=12, fare={**FARE, "depart_weekday": None, "weekdays": {"weekend": "Sunday", "midweek": "Tuesday"}},
                   windows={"high": WIN["low"], "low": WIN["low"]})
        self.levels = {"route": [item()], "route_midweek": [mid]}
        r = self.ask(destination="Dubai", cabin="business")
        self.assertEqual(r["say"],
            "Business-class round-trip fares from Madrid (MAD) to Dubai (DXB) started 38% lower in June and July than in February and March, "
            "flying non-stop, for 2 adults leaving on a Sunday and returning 3 days later. Measured on 3 Nov 2036 and 4 Nov 2036. "
            "These are starting fares; your own dates may differ. "
            "Leaving on a Tuesday instead of the Sunday of the same week, business-class round-trip fares from Madrid (MAD) to Dubai (DXB) "
            "started 12% lower in June and July, flying non-stop, for 2 adults returning 3 days later. Measured on 3 Nov 2036 and 4 Nov 2036. "
            "These are starting fares; your own dates may differ.")
        self.assertNotRegex(r["say"], r"[€$£]\s?\d|\d\s?(EUR|USD|GBP)\b")
        sent = [s["body"] for s in self.seen]
        self.assertEqual(sent, [{"level": "destination"}, {"level": "route", "destination_key": "dubai"},
                                {"level": "destination"}, {"level": "route_midweek", "destination_key": "dubai"}])
        for b in sent:
            KC.build_request(KC.OP.OFFSEASON_DELTAS, b)   # every body is one the contract builds

    def test_no_reviewed_rows_yet_is_section_3_1_c_no_data_words(self):
        self.levels = {"route": [NOT_MEASURED], "route_midweek": []}
        r = self.ask(destination="Dubai")
        self.assertEqual((r["status"], r["say"]), ("none", SAY.empty("en")))
        self.assertEqual(r["say"], "Nothing measured here yet.")

    def test_a_failed_read_is_unread_never_nothing_measured(self):
        self.levels = {"route": (503, {"ok": False, "error": {"code": "upstream_unreachable", "message": "x", "details": {}}}),
                       "route_midweek": []}
        self.assertEqual(self.ask(destination="Dubai")["say"], SAY.unread("en"))

    def test_a_side_without_observation_or_a_missing_field_says_nothing(self):
        self.levels = {"route": [item(observation_ids={"high": [], "low": ["obs_l"]}), item(fare={**FARE, "adults": None})], "route_midweek": []}
        self.assertEqual(self.ask(destination="Dubai")["say"], SAY.empty("en"))

    def test_phrases_by_one_field_each(self):
        con = FL.sentence("route", item(fare={**FARE, "stops_class": "connecting"}))
        self.assertIn("flying with a connection,", con)
        first = FL.sentence("route", item(fare={**FARE, "cabin": "first"}))
        self.assertTrue(first.startswith("First-class round-trip"))
        self.assertIn("First-class fares here are those found in a business-class search.", first)
        gw = FL.sentence("route", item(route={**ROUTE, "gateway": True, "destination": {"seed_id": "s", "label": "Courchevel 1850"},
                                              "airport": {"iata": "GVA", "label": "Geneva"}}))
        self.assertIn("to Courchevel 1850, flying into Geneva (GVA) started", gw)
        near = FL.sentence("route", item(freshness={"state": "near_decay", "age_days": 5, "shown_until": "x"}))
        self.assertTrue(near.endswith("Measured 5 days ago. Fares move quickly; yours may differ."))
        self.assertEqual(FL.says("route", [item(kind="not_recent")]), ["Not measured recently."])

    def test_each_cabin_its_own_line_and_the_asked_one_only(self):
        self.levels = {"route": [item(), item(fare={**FARE, "cabin": "first"}, gap_percent=20)], "route_midweek": []}
        self.assertEqual(len(re.findall(r"These are starting fares", self.ask(destination="Dubai")["say"])), 2)
        self.assertNotIn("First-class", self.ask(destination="Dubai", cabin="business")["say"])

    def test_the_words_are_the_sites_file_never_typed_here(self):
        import inspect
        src = inspect.getsource(FL)
        for w in ("round-trip fares", "These are starting fares", "Fares move quickly", "Not measured recently", "non-stop"):
            self.assertNotIn(w, src.split('"""', 2)[2], w)


if __name__ == "__main__":
    unittest.main()
