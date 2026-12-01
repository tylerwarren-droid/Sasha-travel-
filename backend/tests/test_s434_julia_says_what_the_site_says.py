"""Sasha 434 · JULIA SAYS WHAT THE SITE SAYS — one source for the count line and the "not measured yet" wording (Tyler 1 Dec, row 2338's
J-a and J-b).

Found aloud on 1 Dec (row 2338): asked about Ras Al Khaimah and Mauritius, she said "isn't measured by LuxuryOffseason" (it reads as "not one
of our places"); asked which destinations were measured, the true count had no source in her post-check, so the reply was replaced. The
site said "100 more destinations aren't measured yet." from the same reader answer.

Now the sentences are the site's file (luxuryoffseason lib/said.json), vendored byte for byte (scripts/vendor_luxury_said.py); the site's
words.ts reads it, and Julia is given — and her post-check accepts — exactly the site's sentences for the same answer.

    cd backend && python -m unittest tests.test_s434_julia_says_what_the_site_says -v
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import unittest

from products.luxury import julia as J, postcheck as PC, reader as R, said as SAY
from tests.test_s419_julia import B, MEDIAN, TheTurn

HERE = pathlib.Path(__file__).resolve().parents[1] / "products" / "luxury"
NOT = {**{k: None for k in MEDIAN}, "kind": "not_measured", "destination_key": "seed:t3", "destination_name": "Farisle"}


def listed(n_unmeasured, n_measured=1, level="destination"):
    items = [MEDIAN] * n_measured + [{**NOT, "destination_key": f"seed:n{k}"} for k in range(n_unmeasured)]
    return {"level": level, "as_of": "2037-06-05T00:00:00Z", "items": items}


class TheOneCopy(unittest.TestCase):
    def test_the_sentences_are_the_sites_bytes(self):
        v = json.loads((HERE / "site_said" / "VENDORED.json").read_text())
        self.assertEqual(hashlib.sha256((HERE / "site_said" / "said.json").read_bytes()).hexdigest(), v["sha256"])
        self.assertEqual(v["source"], "luxuryoffseason lib/said.json")
        self.assertRegex(v["site_commit"], r"^[0-9a-f]{40}$")

    def test_no_python_file_writes_them_again(self):
        words = [SAY.SAID["unread"][l] for l in J.LANGS] + [SAY.SAID["empty"][l] for l in J.LANGS] + \
            [SAY.SAID["count_line"][of][k][l].replace("{n} ", "") for of in ("destinations", "hotels") for k in ("one", "other") for l in J.LANGS]
        root = pathlib.Path(__file__).resolve().parents[1]
        hits = [f"{p.relative_to(root)}: {w}" for p in [*(root / "products").rglob("*.py"), *(root / "app").rglob("*.py")]
                for w in words if w in p.read_text(encoding="utf-8")]
        self.assertEqual(hits, [], "a site sentence written outside the vendored said.json")
        self.assertEqual(J.UNREAD, {"en": SAY.SAID["unread"]["en"], "es": SAY.SAID["unread"]["es"]})


class TheSitesRule(unittest.TestCase):
    """app/page.tsx and app/d/[key]/page.tsx, read from the same reader answer."""
    def test_a_list_counts_its_unmeasured_never_lists_them(self):
        self.assertEqual(SAY.site_says({"level": "destination"}, listed(100, 0), "en"), ["100 more destinations aren't measured yet."])
        self.assertEqual(SAY.site_says({"level": "destination"}, listed(1, 3), "en"), ["1 more destination isn't measured yet."])
        self.assertEqual(SAY.site_says({"level": "destination"}, listed(0, 3), "en"), [])
        self.assertEqual(SAY.site_says({"level": "hotel", R.NAMED: "Testisle"}, listed(21, 2, "hotel"), "en"),
                         ["21 more hotels here aren't measured yet."])
        self.assertEqual(SAY.site_says({"level": "destination"}, listed(5, 0), "es"), ["5 destinos más aún no están medidos."])

    def test_one_place_unmeasured_is_empty(self):
        one = {"level": "destination", "as_of": "x", "items": [NOT]}
        self.assertEqual(SAY.site_says({"level": "destination", R.NAMED: "Farisle"}, one, "en"), ["Nothing measured here yet."])
        self.assertEqual(SAY.site_says({"level": "destination", R.NAMED: "Testisle"}, listed(0, 1), "en"), [])

    def test_empty_lists_and_refusals(self):
        self.assertEqual(SAY.site_says({"level": "destination"}, listed(0, 0), "en"), ["Nothing measured here yet."])
        self.assertEqual(SAY.site_says({"level": "hotel", R.NAMED: "Farisle"}, listed(0, 0, "hotel"), "en"), [])   # no hotels section
        self.assertEqual(SAY.site_says({"level": "destination", R.NAMED: "Atlantis"}, {"not_a_destination": "Atlantis", "destinations": []}, "en"), [])
        self.assertEqual(SAY.site_says({"level": "hotel"}, {"not_held": {"field": "hotel_id", "value": "h0", "rule": "not_in_destination"}}, "en"), [])


class HerCheckerReadsTheSameAnswer(unittest.TestCase):
    def test_the_sites_sentence_is_spoken_paraphrase_is_not(self):
        out = [listed(100, 0)]
        says = SAY.site_says({"level": "destination"}, out[0], "en")
        for t in ("100 more destinations aren't measured yet.", "None measured so far: 100 more destinations aren’t measured yet."):
            self.assertEqual(PC.check(t, out, says), (True, "ok"), t)
        self.assertEqual(PC.check("None of the 100 destinations are measured yet.", out, says), (False, "number"))   # her own words: checked
        self.assertEqual(PC.check("100 more destinations aren't measured yet.", out), (False, "number"))           # not the site's for this read

    def test_found_on_1_dec_one_unmeasured_place(self):
        one = {"level": "destination", "as_of": "x", "items": [NOT]}
        says = SAY.site_says({"level": "destination", R.NAMED: "Farisle"}, one, "en")
        self.assertEqual(PC.check("Farisle: Nothing measured here yet.", [one], says), (True, "ok"))


class TheTurnAloud(unittest.TestCase):
    go, ASK = TheTurn.go, TheTurn.ASK   # Sasha 419's turn harness (the model scripted, the reader faked at agapi_route.post)

    def test_which_destinations_are_measured_the_count_line_reaches_her_voice(self):
        line = "100 more destinations aren't measured yet."
        out, _, seen = self.go(self.ASK + [[B(type="text", text=line)]], lambda b: {"ok": True, "result": listed(100, 0)},
                               history=[{"role": "assistant", "content": J.HELLO["en"]}])
        self.assertEqual((out["say"], out["rule"]), (line, "ok"))
        given = json.loads(seen[-1][-1]["content"][0]["content"])
        self.assertEqual(given["site_says"], [line])                              # the site's sentence, given with the answer
        self.assertEqual(given["items"], listed(100, 0)["items"])                 # the answer itself, whole

    def test_a_list_with_nothing_unmeasured_gets_no_site_sentence(self):
        _, _, seen = self.go(self.ASK + [[B(type="text", text="Hi.")]], lambda b: {"ok": True, "result": listed(0, 2)},
                             history=[{"role": "assistant", "content": J.HELLO["en"]}])
        self.assertNotIn("site_says", json.loads(seen[-1][-1]["content"][0]["content"]))

    def test_her_prompt_says_unmeasured_only_in_the_sites_words(self):
        for lang in J.LANGS:
            self.assertIn("site_says", J.prompt(lang))
            self.assertNotIn("measured by LuxuryOffseason", J.prompt(lang))


if __name__ == "__main__":
    unittest.main()
