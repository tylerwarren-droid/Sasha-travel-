"""Sasha 432 · JULIA READS THE PLACE SHE IS ASKED ABOUT, FROM AGAPI — absence is never inferred from a partial list (EU 316, US row 2314 J3).

Found: AgAPI's destination list is 88 items (109,308 characters on 1 Dec); her tool passed it into the turn cut at 60,000 — the first 30 —
so she denied #40 Ras Al Khaimah and #44 Mauritius, both measured. Now a named place is found by THIS code in AgAPI's complete list and read
from AgAPI by its key; what the turn gets is AgAPI's answer for that place, whole; "not measured" comes only from an item that says so.

The fixture is AgAPI's own answer (agapi-live 1.123.0, offseason.deltas level=destination, 1 Dec 2026). This test asks for EVERY one of its
destinations, by name, and proves each answer is the reader's.

    cd backend && python -m unittest tests.test_s432_julia_reads_the_named_place -v
"""
from __future__ import annotations

import json
import pathlib
import unittest
from unittest import mock

from products.luxury import julia as J, postcheck as PC, reader as R
from tests.test_s419_julia import B, run, scripted

LIST = json.loads((pathlib.Path(__file__).parent / "fixtures" / "s432_offseason_deltas_destinations.json").read_text())
ITEMS = LIST["items"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def agapi(body):
    """AgAPI's offseason.deltas, as the fixture recorded it: no key → the whole ranked list; a destination_key → that destination."""
    key = body.get("destination_key")
    items = [i for i in ITEMS if i["destination_key"] == key] if key else ITEMS
    return {"ok": True, "result": {"level": body["level"], "as_of": LIST["as_of"], "items": items}}


class EveryDestinationByName(unittest.TestCase):
    def read(self, args):
        calls = []

        async def deltas(a, levels=R.PHASE1_LEVELS):   # P201: the reader takes the levels its caller may read
            calls.append(R.request_body(a))
            return agapi(R.request_body(a))
        with mock.patch.object(R, "deltas", deltas):
            return run(R.read(args)), calls

    def test_the_fixture_is_agapis_whole_list(self):
        self.assertEqual(len(ITEMS), 88)
        self.assertGreater(len(J.tool_content(LIST)), 60_000)          # the old cut would have dropped most of it
        names = [i["destination_name"] for i in ITEMS]
        self.assertEqual((names.index("Ras Al Khaimah") + 1, names.index("Mauritius") + 1), (40, 44))

    def test_every_one_of_the_88_read_by_name_is_the_readers_answer_for_it(self):
        for n, item in enumerate(ITEMS, 1):
            for said in (item["destination_name"], item["destination_name"].upper(), f" {item['destination_name'].lower()} "):
                with self.subTest(rank=n, said=said):
                    got, calls = self.read({"level": "destination", R.NAMED: said})
                    self.assertTrue(got["ok"])
                    self.assertEqual(got["result"]["items"], [item])                      # exactly AgAPI's item for that place
                    self.assertEqual(calls[-1], {"level": "destination", "destination_key": item["destination_key"]})
                    self.assertEqual(json.loads(J.tool_content(got["result"])), got["result"])   # given whole
                    self.assertEqual(got["result"]["items"][0]["kind"], item["kind"])         # not_measured only when AgAPI says

    def test_a_name_agapi_does_not_list_is_not_a_destination_never_not_measured(self):
        got, _ = self.read({"level": "destination", R.NAMED: "Atlantis"})
        self.assertEqual(got["result"]["not_a_destination"], "Atlantis")
        self.assertEqual(got["result"]["destinations"], [i["destination_name"] for i in ITEMS])   # every one, ranked — never cut
        self.assertNotIn("items", got["result"])

    def test_the_ranked_list_reaches_the_turn_whole(self):
        got, _ = self.read({"level": "destination"})
        self.assertEqual(json.loads(J.tool_content(got["result"])), agapi({"level": "destination"})["result"])

    def test_a_failed_read_is_unread_never_absence(self):
        async def down(a, levels=R.PHASE1_LEVELS):
            return {"ok": False, "why": "timeout"}
        with mock.patch.object(R, "deltas", down):
            self.assertEqual(run(R.read({"level": "destination", R.NAMED: "Mauritius"})), {"ok": False, "why": "timeout"})


class HerTurnOnEveryMeasuredPlace(unittest.TestCase):
    """The whole turn (model scripted, AgAPI as recorded): asked about each measured destination by name, she reads it and her figure
    passes the post-check — #40 and #44 included."""

    def turn(self, item):
        import app.services.llm as LLM
        m = MONTHS[int(item["measured_at"]["low"][5:7]) - 1]
        say = f"{item['destination_name']}'s median starting price is {item['gap_percent']}% lower in the low window, measured in {m}."
        steps = [[B(type="tool_use", id="t1", name="offseason_deltas", input={"level": "destination", R.NAMED: item["destination_name"]})],
                 [B(type="text", text=say)]]
        seen = []

        async def post(url, key, op, body, timeout, **kw):
            return agapi(body)
        with mock.patch.object(LLM, "client", scripted(steps, seen)), mock.patch("agapi.agapi_route.post", post), \
                mock.patch.dict("os.environ", {"SASHA_AGAPI_URL": "https://agapi.example", "SASHA_AGAPI_KEY": "agp_live_" + "x" * 32,
                                               "SASHA_AGAPI_ROUTE": ""}):
            return run(J.answer(f"How about {item['destination_name']}?", "en", [])), say, seen

    def test_every_measured_destination_is_answered_with_its_own_figure(self):
        gaps = [i for i in ITEMS if i["kind"] == "gap" and i.get("measured_at")]
        self.assertGreater(len(gaps), 40)
        for item in gaps:
            with self.subTest(place=item["destination_name"]):
                out, say, seen = self.turn(item)
                self.assertEqual(out, {"say": say, "rule": "ok"})
                given = json.loads(seen[-1][-1]["content"][0]["content"])
                self.assertEqual(given["items"], [item])                                  # the turn saw that place, whole


if __name__ == "__main__":
    unittest.main()
