"""T-1 · THE TRIP PLANNER'S DOOR (agapi/trip_planner.py; docs/TRIP-PLANNER-BUILD-PLAN.md, EU row 2365; contract 1.133.0, AgAPI PR #216).

Tyler's four prompts, "from Tokyo" (sent as said), an origin TAAP can't resolve, a named destination and "next week", each entered as the model calls plan_trip for them, through the REAL dispatcher
(agapi.v0.call), the REAL transport (agapi_route.post) and the REAL vendored builder (kanoe_contract.build_request). Only httpx is
stubbed: what reaches the wire is recorded, and AgAPI's answer is given in the contract's own shape. trips.best is published but not
built (T-2(b)–T-4): the builder refuses it today, so these tests mark it built — and one test proves that today nothing is sent.

What is proven: the wire carries ONLY the person's words (when / region / goal; origin only if given — never stars or cabin, never a
date Sasha worked out, never a code she converted); a missing origin, or one TAAP can't resolve, is asked ONCE through the one pending record; AgAPI's `resolved` is read back; itineraries are
said with their measured_at and AgAPI's own amounts (the total only AgAPI's); AgAPI's typed refusals are said as given. And the ratchet:
no region, destination or airport list in the planner.

NOT PROVEN HERE: AgAPI's resolution and plan (T-2(b)–T-4, CR) and the model choosing these arguments from the words (the live gate).

    cd backend && python -m unittest tests.test_t1_trip_planner -v
"""
from __future__ import annotations

import ast
import asyncio
import inspect
import json
import pathlib
import re
import unittest
from unittest import mock

import kanoe_contract as KC
from agapi import agapi_route as AR, trip_planner as TP, v0 as API, venue_submit as VS

run = asyncio.run
ACCT = "00000000-0000-4000-8000-000000000071"
EU = "usr_t1"

# ── AgAPI's answers, in the contract's own shape (trips_best_out) ─────────────────────────────────────────────────────────────────────
RESOLVED = {"origin": "Madrid", "region": "Asia", "candidates": 8, "check_in": "2026-12-13", "check_out": "2026-12-16", "nights": 3,
            "party": {"adults": 2}, "goal": "cheapest", "max_reads": 18}
HOTEL = {"state": "measured", "amount_minor": 184250, "currency": "EUR", "measured_at": "2026-12-02T10:14:00Z", "refundable": "yes",
         "observation_id": "rob_h1", "bookable": True, "hotel_id": "h1", "hotel_name": "Testhotel Phuket"}
FLIGHT = {"state": "measured", "amount_minor": 391780, "currency": "EUR", "measured_at": "2026-12-02T10:20:00Z", "refundable": "unknown",
          "observation_id": "rob_f1", "bookable": False, "cabin": "business", "origin_iata": "MAD", "dest_iata": "HKT",
          "depart_on": "2026-12-13", "return_on": "2026-12-16"}
READY = {"act_id": "act_t1", "status": "ready", "resolved": RESOLVED, "say": "Here is what I found.", "itineraries": [
    {"destination_key": "seed:phuket", "name": "Phuket", "hotel": HOTEL, "flight": FLIGHT,
     "total": {"amount_minor": 576030, "currency": "EUR", "label": "booked as two separate bookings"}},
    {"destination_key": "seed:bali", "name": "Bali", "hotel": {**HOTEL, "amount_minor": 151000, "hotel_name": "Testhotel Bali",
                                                               "refundable": "unknown", "observation_id": "rob_h2"},
     "flight": {"state": "could_not_check", "why": "the seat was busy"}, "total": None}]}
CHECKING = {"act_id": "act_t1", "status": "checking", "resolved": RESOLVED, "say": "I'm checking live now; back in about 10 minutes."}


def ok(result):
    return 200, {"ok": True, "result": result}


class _Net:
    sent: list = []
    answers: list = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, headers=None, content=None):
        _Net.sent.append({"url": url, "headers": dict(headers or {}), "body": json.loads(content)})
        status, env = _Net.answers.pop(0) if _Net.answers else ok(CHECKING)

        class R:
            status_code, headers = status, {}

            def json(self):
                return env
        return R()


class Base(unittest.TestCase):
    def setUp(self):
        from agapi import s2_memory as MEM
        self.rec = {}

        async def load(run_, account):
            return dict(self.rec.get(account) or {})

        async def save(run_, account, m):
            self.rec[account] = dict(m)

        async def end_user(account, *a, **k):
            return EU

        async def client_for(family, account=None, *a, **k):
            return "https://agapi.test", "agp_test_key"
        _Net.sent, _Net.answers = [], []
        self.told = []

        async def tell(account, text, **kw):
            self.told.append((account, text, kw))
            return {"to": "s2"}
        from booking_signer import channel as CH
        TP._WAITING.clear()
        self.addCleanup(TP._WAITING.clear)
        for q in (mock.patch.object(MEM, "_run", lambda: object()), mock.patch.object(MEM, "_db_load", load),
                  mock.patch.object(MEM, "_db_save", save), mock.patch.object(MEM, "_load", lambda a: load(None, a)),
                  mock.patch.object(VS, "end_user", end_user), mock.patch.object(AR, "client_for", client_for),
                  mock.patch("httpx.AsyncClient", _Net), mock.patch.object(CH, "tell", tell), mock.patch.object(TP, "start", lambda: None)):
            q.start()
            self.addCleanup(q.stop)
        self.MEM = MEM

    def turn(self, words, args, *answers):
        """One turn: the model calls plan_trip with `args` for `words`; the turn's own note writes what is pending (as every door does)."""
        _Net.answers = list(answers)
        ctx = API.Ctx(account=ACCT, mode="test", user_said=words, session="t1", surface="s2")
        res = run(API.call(ctx, "plan_trip", args))
        out = res.get("result") or {}
        run(self.MEM.note_pending(ACCT, ctx.calls, out.get("ask") or out.get("say") or ""))
        return out

    def wire(self):
        self.assertEqual(len(_Net.sent), 1, "one request reaches AgAPI")
        s = _Net.sent[0]
        self.assertTrue(s["url"].endswith("/v1/trips.best"))
        self.assertEqual(s["headers"]["AgAPI-Version"], KC.AGAPI_VERSION)
        self.assertTrue(s["headers"]["Idempotency-Key"].startswith("trips_"), "an act, with its own retry key")
        return s["body"]


class TylersFourPrompts(Base):
    """Each prompt as said (no origin in any of them): asked once, then their answer, then exactly their words on the wire."""

    def asks_origin_then_sends(self, words, args):
        first = self.turn(words, args)
        self.assertEqual(first["status"], "ask")
        self.assertEqual(first["ask"], TP.ASK["origin"])
        self.assertEqual(_Net.sent, [], "nothing is sent without an origin — never guessed")
        self.assertEqual(self.rec[ACCT]["pending"]["for"], "plan_trip:origin", "the one pending record holds THIS question")
        return self.turn("Madrid", {**args, "origin": "Madrid"}, ok(CHECKING))

    def test_cheapest_five_star_vacation_in_asia_in_december(self):
        out = self.asks_origin_then_sends("cheapest five-star vacation in Asia in December",
                                          {"region": "Asia", "when": "December", "goal": "cheapest"})
        self.assertEqual(self.wire(), {"end_user": EU, "origin": "Madrid", "region": "Asia", "when": "December", "goal": "cheapest"})
        self.assertEqual(out["status"], "checking")
        self.assertIn("From Madrid, in Asia (8 places to check): Sun 13 Dec to Wed 16 Dec, 3 nights, 2 adults, the cheapest.", out["say"])
        self.assertIn("back in about 10 minutes", out["say"], "AgAPI's own words after the read-back")

    def test_best_hotel_and_flight_anywhere_right_now(self):
        self.asks_origin_then_sends("best hotel + flight combination anywhere right now",
                                    {"region": "anywhere", "when": "right now", "goal": "best_value"})
        self.assertEqual(self.wire(), {"end_user": EU, "origin": "Madrid", "region": "anywhere", "when": "right now", "goal": "best_value"})

    def test_biggest_discount_anywhere_asks_when_once_too(self):
        words, args = "biggest hotel and/or flight discount anywhere", {"region": "anywhere", "goal": "biggest_discount"}
        self.assertEqual(self.turn(words, args)["ask"], TP.ASK["origin"])
        second = self.turn("Madrid", {**args, "origin": "Madrid"})   # no month said: AgAPI needs `when` — asked once, never assumed
        self.assertEqual((second["status"], second["ask"]), ("ask", TP.ASK["when"]))
        self.assertEqual(_Net.sent, [])
        self.turn("now", {**args, "origin": "Madrid", "when": "now"}, ok(CHECKING))
        self.assertEqual(self.wire(), {"end_user": EU, "origin": "Madrid", "region": "anywhere", "when": "now", "goal": "biggest_discount"})

    def test_cheapest_vacation_in_south_america_now_is_agapis_not_measured(self):
        refusal = (404, {"ok": False, "error": {"code": "not_found", "message": "We don't measure South America yet — name a place there and I'll check it live.",
                                                "details": {"rule": "region_not_measured", "path": "/region", "region": "South America",
                                                            "measured_regions": ["Asia", "Europe"]}}})
        self.assertEqual(self.turn("cheapest vacation in South America now",
                                   {"region": "South America", "when": "now", "goal": "cheapest"})["status"], "ask")
        out = self.turn("Madrid", {"region": "South America", "when": "now", "goal": "cheapest", "origin": "Madrid"}, refusal)
        self.assertEqual(self.wire()["region"], "South America", "the region is their words; AgAPI decides it")
        self.assertEqual((out["status"], out["rule"], out["say"]), ("refused", "region_not_measured", "We don't measure South America yet — name a place there and I'll check it live."))
        self.assertEqual(out["measured_regions"], ["Asia", "Europe"], "the regions AgAPI measures — from AgAPI, never Sasha's list")


class AskedOnce(Base):
    def test_a_missing_origin_is_asked_once_never_twice_never_guessed(self):
        args = {"region": "Asia", "when": "December", "goal": "cheapest"}
        self.assertEqual(self.turn("cheapest five-star vacation in Asia in December", args)["status"], "ask")
        again = self.turn("just find something", args)
        self.assertEqual(again["status"], "not_planned")
        self.assertNotIn("?", again["say"], "no second question")
        self.assertEqual(_Net.sent, [])

    def test_a_later_turn_that_asked_something_else_asks_again(self):
        args = {"region": "Asia", "when": "December", "goal": "cheapest"}
        self.turn("cheapest in Asia in December", args)
        run(self.MEM.note_pending(ACCT, [], "Anything else?"))   # her next question replaced it: a NEW request may be asked once
        self.assertEqual(self.turn("cheapest in Asia in December", args)["status"], "ask")


class FromTokyo(Base):
    def test_from_tokyo_goes_as_said_with_no_allowlist(self):
        out = self.turn("cheapest five-star vacation in Asia in December, from Tokyo",
                        {"origin": "Tokyo", "region": "Asia", "when": "December", "goal": "cheapest"},
                        ok({**CHECKING, "resolved": {**RESOLVED, "origin": "Tokyo"}}))
        self.assertEqual(self.wire()["origin"], "Tokyo", "their words, never converted to a code — TAAP decides at read time")
        self.assertEqual(out["status"], "checking")
        self.assertIn("From Tokyo, in Asia", out["say"])


class NotFound(Base):
    """AgAPI's RESULT refused: TAAP didn't resolve their words → asked again for that one thing, once; refused again → said, no guess."""

    def refused(self, rule, said):
        return ok({"act_id": "act_t1", "status": "refused", "resolved": RESOLVED, "say": "TAAP didn't find it.",
                   "refusal": {"rule": rule, "said": said}})

    def test_an_origin_taap_cannot_resolve_is_asked_again_once(self):
        args = {"origin": "Mdrid Barajs", "region": "Asia", "when": "December", "goal": "cheapest"}
        first = self.turn("cheapest in Asia in December from Mdrid Barajs", args, self.refused("origin_not_found", "Mdrid Barajs"))
        self.assertEqual((first["status"], first["rule"]), ("ask", "origin_not_found"))
        self.assertEqual(first["ask"], "I couldn't find “Mdrid Barajs” as a place to fly from. Which city or airport do you mean?")
        self.assertEqual(self.rec[ACCT]["pending"]["for"], "plan_trip:origin_not_found", "the one pending record holds THIS question")
        again = self.turn("Mdrid", {**args, "origin": "Mdrid"}, self.refused("origin_not_found", "Mdrid"))
        self.assertEqual(again["status"], "not_planned")
        self.assertNotIn("?", again["say"], "asked again once — never a third time, never a guess")
        self.assertEqual([x["body"]["origin"] for x in _Net.sent], ["Mdrid Barajs", "Mdrid"])

    def test_a_destination_taap_cannot_resolve_is_asked_again_once(self):
        out = self.turn("cheapest trip to Atlantis from Madrid now", {"origin": "Madrid", "destination": "Atlantis", "when": "now",
                                                                       "goal": "cheapest"}, self.refused("destination_not_found", "Atlantis"))
        self.assertEqual(out["ask"], "I couldn't find “Atlantis” as a place to go. Which place do you mean?")


class NamedPlace(Base):
    def test_a_named_destination_is_sent_as_said_and_never_with_a_region(self):
        resolved = {**RESOLVED, "destination": "Bali", "candidates": 1}
        resolved.pop("region")
        out = self.turn("cheapest trip to Bali from Madrid in December",
                        {"origin": "Madrid", "destination": "Bali", "region": "Asia", "when": "December", "goal": "cheapest"},
                        ok({**CHECKING, "resolved": resolved}))
        body = self.wire()
        self.assertEqual(body["destination"], "Bali")
        self.assertNotIn("region", body, "destination OR region, never both")
        self.assertIn("From Madrid, to Bali: Sun 13 Dec to Wed 16 Dec", out["say"])


class NextWeek(Base):
    def test_next_week_goes_as_their_words_and_agapis_sunday_is_read_back(self):
        resolved = {**RESOLVED, "origin": "Madrid", "region": "anywhere", "candidates": 6, "check_in": "2026-12-13", "check_out": "2026-12-16"}
        out = self.turn("cheapest trip from Madrid next week", {"origin": "Madrid", "when": "next week", "goal": "cheapest"},
                        ok({**CHECKING, "resolved": resolved}))
        body = self.wire()
        self.assertEqual(body["when"], "next week", "never a date Sasha worked out (Q113 is AgAPI's)")
        self.assertNotIn("check_in", body)
        self.assertIn("From Madrid, anywhere (6 places to check): Sun 13 Dec to Wed 16 Dec", out["say"])


class TheWireIsTheirWords(Base):
    def test_stars_and_cabin_are_never_sent_and_the_fields_are_the_contracts(self):
        self.turn("cheapest five-star business-class trip from Madrid in December",
                  {"origin": "MAD", "when": "December", "goal": "cheapest"}, ok(CHECKING))
        self.assertTrue(set(self.wire()) <= set(KC.TripsBestIn.__annotations__))
        schema = API.BY_NAME["plan_trip"]["input_schema"]["properties"]
        self.assertEqual(set(schema), set(KC.TripsBestIn.__annotations__) - {"end_user"}, "the tool's fields are trips.best's")
        self.assertEqual(schema["goal"]["enum"], ["cheapest", "biggest_discount", "best_value"])
        for k in ("stars", "cabin", "check_in", "nights", "party"):
            self.assertNotIn(k, schema)

    def test_the_same_request_again_is_the_same_act(self):
        args = {"origin": "MAD", "when": "December", "goal": "cheapest"}
        self.turn("x", args, ok(CHECKING))
        self.turn("x", args, ok(CHECKING))
        self.assertEqual(_Net.sent[0]["headers"]["Idempotency-Key"], _Net.sent[1]["headers"]["Idempotency-Key"])


class Itineraries(Base):
    def test_each_price_is_agapis_own_with_its_measured_at_and_the_total_only_agapis(self):
        out = self.turn("cheapest five-star vacation in Asia in December from Madrid",
                        {"origin": "MAD", "region": "Asia", "when": "December", "goal": "cheapest"}, ok(READY))
        one, two = out["itineraries"]
        self.assertEqual(one, "1. Phuket — Hotel: Testhotel Phuket, €1842.50 for the stay (free cancellation), measured Wed 2 Dec; "
                              "Flight: MAD–HKT business, €3917.80 for the party, measured Wed 2 Dec — shown, not bookable yet. "
                              "Together €5760.30, booked as two separate bookings.")
        self.assertEqual(two, "2. Bali — Hotel: Testhotel Bali, €1510.00 for the stay (cancellation terms not read), measured Wed 2 Dec; "
                              "Flight: couldn't be checked (the seat was busy).")
        self.assertNotIn("Together", two, "no total unless AgAPI gives one — never a sum made here")
        given = {a / 100 for a in (184250, 391780, 576030, 151000)}
        said = {float(m) for m in re.findall(r"€(\d+(?:\.\d+)?)", out["say"])}
        self.assertEqual(said, given, "every price said is one of AgAPI's amounts, and each of them is said")

    def test_fewer_than_three_is_fewer_never_padded(self):
        out = self.turn("x", {"origin": "MAD", "when": "December", "goal": "cheapest"}, ok({**READY, "itineraries": READY["itineraries"][:1]}))
        self.assertEqual(len(out["itineraries"]), 1)


UNKNOWN_OP = (404, {"ok": False, "error": {"code": "unknown_operation", "message": "trips.best isn't served here", "retryable": False}})


class TripsBestIsBuilt(Base):
    """CR #221 (1.137.0): trips.best and trips.answer are built — the contract no longer refuses them before the wire. A service still
    on an older release answers unknown_operation itself: said as not built, the request noted, nothing guessed."""

    def test_both_ops_are_built_in_the_contract(self):
        self.assertIsNone(KC.RULES["trips.best"]["built_in"])
        self.assertIsNone(KC.RULES["trips.answer"]["built_in"])

    def test_a_service_without_it_is_said_as_not_built(self):
        ctx = API.Ctx(account=ACCT, mode="test", user_said="x", session="t1", surface="s2")
        _Net.answers = [UNKNOWN_OP]
        out = run(API.call(ctx, "plan_trip", {"origin": "MAD", "when": "December", "goal": "cheapest"}))["result"]
        self.assertEqual((out["status"], out["say"]), ("not_built", TP.NOT_BUILT))
        self.assertEqual(len(_Net.sent), 1)
        self.assertNotIn(ACCT, TP._WAITING)


class Ratchet(unittest.TestCase):
    """K27 · NO REGION, DESTINATION OR AIRPORT LIST IN SASHA'S PLANNER: AgAPI resolves every one (seed_airports, the seed's region column).
    The planner defines no collection holding an IATA code or a region name, and never reaches Sasha's own place lists."""

    SRC = pathlib.Path(TP.__file__).read_text()
    REGIONS = re.compile(r"^(anywhere|asia|europe|africa|oceania|south america|north america|middle east|caribbean|gulf)$", re.I)

    def test_no_collection_of_places(self):
        bad = []
        for node in ast.walk(ast.parse(self.SRC)):
            if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
                items = node.elts
            elif isinstance(node, ast.Dict):
                items = [k for k in node.keys if k is not None] + list(node.values)
            else:
                continue
            for e in items:
                if isinstance(e, ast.Constant) and isinstance(e.value, str) and (re.fullmatch(r"[A-Z]{3}", e.value) or self.REGIONS.match(e.value)):
                    bad.append(e.value)
        self.assertEqual(bad, [], "a place list in the planner — AgAPI resolves origins and regions")

    def test_never_reaches_sashas_own_place_lists(self):
        code = re.sub(r'""".*?"""', "", self.SRC, flags=re.S)
        for name in ("AIRPORT", "airport_of", "hotels_db", "VIETNAM_HOTELS", "world_itinerary", "offseason_job", "seed_airports"):
            self.assertIsNone(re.search(rf"\b{name}\b", code), f"the planner reaches {name}")


if __name__ == "__main__":
    unittest.main()


class NothingAfterTheRefusal(unittest.TestCase):
    """P121 · found live (P119, a scratch guest on S2 and WhatsApp): after plan_trip's not_built she offered places nobody measured
    ("Bangkok, Tokyo or Bali … popular in March") and called get_total / get_trip. Root: plan_trip's answer is said BY CODE
    (voice.SAID_AS_GIVEN) and the turn ends on it, and the refusal carries its own next step (noted for the team) — so the model has
    no step left to fill. Here the scripted model WOULD name places and call get_total / get_trip if it were given another step."""

    GUARD_READS = ("get_status", "get_total", "get_trip")
    PLACES = re.compile(r"\b(Bangkok|Tokyo|Bali|Phuket|Hanoi|Seoul|Singapore|Kyoto|Maldives)\b", re.I)

    def turn(self, surface):
        from app.agent import sasha as AG
        from tests.test_agapi_guards import _Block, _Stream
        import app.services.llm as LLM
        import types
        steps = [types.SimpleNamespace(content=[_Block(type="tool_use", id="t1", name="plan_trip",
                                                       input={"origin": "Madrid", "region": "Asia", "when": "March", "goal": "cheapest"})]),
                 types.SimpleNamespace(content=[_Block(type="text", text="Bangkok, Tokyo or Bali are popular in March. "),
                                                _Block(type="tool_use", id="t2", name="get_total", input={})]),
                 types.SimpleNamespace(content=[_Block(type="tool_use", id="t3", name="get_trip", input={})]),
                 types.SimpleNamespace(content=[_Block(type="text", text="Shall I look at Bangkok?")])]
        model_steps, tools = [], []

        class Msgs:
            def stream(self, **kw):
                model_steps.append(1)
                return _Stream(steps.pop(0))

            async def create(self, **kw):
                return types.SimpleNamespace(content=[_Block(type="text", text="ok")])
        real_call = API.call

        async def call(ctx, name, args):
            tools.append(name)
            if name == "plan_trip":
                return await real_call(ctx, name, args)
            return {"ok": True, "result": {}}

        async def end_user(account, *a, **k):
            return EU

        async def client_for(family, account=None, *a, **k):
            return "https://agapi.test", "agp_test_key"
        _Net.sent, _Net.answers = [], [UNKNOWN_OP]
        with mock.patch.object(LLM, "client", types.SimpleNamespace(messages=Msgs())), mock.patch.object(API, "call", call), \
                mock.patch.object(VS, "end_user", end_user), mock.patch.object(AR, "client_for", client_for), \
                mock.patch("httpx.AsyncClient", _Net):
            async def go():
                return [ev async for ev in AG.turn(ACCT, "Plan me the cheapest trip to Asia in March, flying from Madrid.", [], "t",
                                                   surface=surface)]
            evs = run(go())
        said = " ".join(e.get("text", "") for e in evs if e.get("type") == "say")
        done = next(e for e in evs if e.get("type") == "done")
        return said, done, tools, model_steps

    def check(self, surface):
        said, done, tools, model_steps = self.turn(surface)
        self.assertEqual(len(model_steps), 1, f"{surface}: the turn ends on plan_trip's line — the model gets no second step")
        # get_status / get_total / get_trip after it are the reply GUARD's own reads at the end of every turn (sasha._anything_booked,
        # _basket_amounts), by code — not the model's (P119's "she called get_total / get_trip" was these). The model called nothing more:
        self.assertEqual([t for t in tools if t not in self.GUARD_READS], ["plan_trip"], surface)
        self.assertIn(TP.NOT_BUILT, said)
        self.assertIn("noted", TP.NOT_BUILT)                               # the refusal's stated next step
        self.assertIsNone(self.PLACES.search(said), f"{surface}: a place named after not_built: {said!r}")
        self.assertIsNone(self.PLACES.search(str(done.get("text") or "")), surface)
        self.assertEqual([x["url"].rsplit("/", 1)[-1] for x in _Net.sent], ["trips.best"], "one request; nothing after it")

    def test_s2(self):
        self.check("s2")

    def test_whatsapp(self):
        self.check("wa")

    def test_the_reads_after_it_are_the_guards_own(self):
        from app.agent import sasha as AG
        self.assertIn('API.call(ctx, "get_status", {})', inspect.getsource(AG._anything_booked))
        self.assertIn('("get_total", "get_trip")', inspect.getsource(AG._basket_amounts))

    def test_every_plan_trip_answer_is_said_as_given(self):
        from app.agent import voice as V
        self.assertIn("plan_trip", V.SAID_AS_GIVEN)
        for out in ({"status": "not_built", "say": TP.NOT_BUILT}, {"status": "ask", "ask": TP.ASK["origin"], "say": TP.ASK["origin"]}):
            self.assertEqual(V.fine_print_line("plan_trip", {"ok": True, "result": out}), out["say"])


class TheAnswerComesLater(Base):
    """T-5 (CR #221, 1.137.0): AgAPI still reading (checking / nothing_read_yet) → the act WRITTEN DOWN first ({act_id, end_user} in the
    account's memory — a watcher held only in memory dies with a deploy, Sasha 183), then trips.answer read on an interval until ready
    or refused, and the answer said on the person's door through the ONE outcome send (channel.tell). trips.best is never called again
    for the result (the same key only replays it), and no time is promised by Sasha."""

    def plan(self, *answers):
        _Net.answers = list(answers)
        ctx = API.Ctx(account=ACCT, mode="test", user_said="x", session="t1", surface="s2")
        return run(API.call(ctx, "plan_trip", {"origin": "Madrid", "region": "Asia", "when": "December", "goal": "cheapest"}))["result"]

    def ops(self):
        return [x["url"].rsplit("/", 1)[-1] for x in _Net.sent]

    def test_checking_is_written_down_before_it_is_said(self):
        out = self.plan(ok(CHECKING))
        self.assertEqual(out["status"], "checking")
        self.assertEqual(TP._WAITING[ACCT]["act_t1"]["end_user"], EU)
        self.assertEqual(self.rec[ACCT]["kinds"][TP.WAITING]["act_t1"]["end_user"], EU)   # kept, so a deploy can't lose it
        self.assertNotRegex(out["say"].replace(CHECKING["say"], ""), r"\b\d+\s*(minutes?|hours?|min)\b")   # no time of Sasha's own

    def test_nothing_read_yet_waits_too(self):
        self.plan(ok({**CHECKING, "status": "nothing_read_yet", "say": "Nothing is read yet."}))
        self.assertIn("act_t1", TP._WAITING[ACCT])

    def test_ready_in_the_turn_waits_for_nothing(self):
        out = self.plan(ok(READY))
        self.assertNotIn(ACCT, TP._WAITING)
        self.assertEqual(out["say"], TP.answer_words(READY))

    def test_the_answer_is_read_with_trips_answer_and_said_on_their_door(self):
        self.plan(ok(CHECKING))
        _Net.sent, _Net.answers = [], [ok({**CHECKING}), ok(READY)]
        self.assertEqual(run(TP.check_once(ACCT, "act_t1")), "waiting")        # still checking: nothing said
        self.assertEqual(self.told, [])
        self.assertEqual(run(TP.check_once(ACCT, "act_t1")), "told")
        self.assertEqual(self.ops(), ["trips.answer", "trips.answer"])          # never trips.best again for the result
        self.assertEqual(_Net.sent[0]["body"], {"act_id": "act_t1", "end_user": EU})
        self.assertNotIn("idempotency-key", {k.lower() for k in _Net.sent[0]["headers"]})   # a read: no key
        account, text, kw = self.told[0]
        self.assertEqual((account, text), (ACCT, TP.answer_words(READY)))
        for line in TP.itinerary_lines(READY["itineraries"]):
            self.assertIn(line, text)
        self.assertEqual(kw.get("news_key"), "trip_answer:act_t1")              # kept for their return when nobody is on S2
        self.assertNotIn(ACCT, TP._WAITING)
        self.assertNotIn(TP.WAITING, self.rec[ACCT].get("kinds") or {})          # the wait is over, durably

    def test_a_refusal_later_asks_again_once_through_the_one_pending_record(self):
        self.plan(ok(CHECKING))
        refused = {**CHECKING, "status": "refused", "say": "", "refusal": {"rule": "origin_not_found", "said": "Gotham"}}
        _Net.answers = [ok(refused)]
        run(TP.check_once(ACCT, "act_t1"))
        self.assertEqual(self.told[0][1], TP.AGAIN["origin"].format(said="Gotham"))
        self.assertEqual(self.rec[ACCT]["pending"]["for"], "plan_trip:origin_not_found")
        self.assertNotIn(ACCT, TP._WAITING)

    def test_a_retryable_failure_waits_and_any_other_is_said(self):
        self.plan(ok(CHECKING))
        busy = (503, {"ok": False, "error": {"code": "upstream_unreachable", "message": "x", "retryable": True}})
        _Net.answers = [busy]
        self.assertEqual(run(TP.check_once(ACCT, "act_t1")), "waiting")
        self.assertEqual(self.told, [])
        gone = (404, {"ok": False, "error": {"code": "not_found", "message": "x", "retryable": False, "details": {"rule": "unknown_act"}}})
        _Net.answers = [gone]
        self.assertEqual(run(TP.check_once(ACCT, "act_t1")), "told")
        self.assertEqual(self.told[0][1], TP.LOST)

    def test_a_deploy_does_not_lose_it(self):
        self.plan(ok(CHECKING))
        kept = self.rec[ACCT]["kinds"][TP.WAITING]
        TP._WAITING.clear()

        async def accounts_with(name):
            return [(ACCT, kept)] if name == TP.WAITING else []
        with mock.patch.object(self.MEM, "accounts_with", accounts_with):
            self.assertEqual(run(TP.restore()), 1)
        self.assertEqual(TP._WAITING[ACCT]["act_t1"]["end_user"], EU)

    def test_the_same_request_again_is_one_wait(self):
        self.plan(ok(CHECKING))
        self.plan(ok(CHECKING))
        self.assertEqual(list(TP._WAITING[ACCT]), ["act_t1"])


class ReadBackPlaces(unittest.TestCase):
    def test_places_to_check_only_when_there_are_some(self):
        self.assertIn("(8 places to check)", TP.read_back(RESOLVED))
        self.assertIn("(1 place to check)", TP.read_back({**RESOLVED, "candidates": 1}))
        self.assertNotIn("to check", TP.read_back({**RESOLVED, "candidates": 0}))
