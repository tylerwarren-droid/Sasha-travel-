"""Sasha 436 · THE BOOKING REQUEST HAS ONE OWNER — built once; a retry resends the same request (the same bytes, the same Idempotency-Key)
and never derives party / day / time again (agapi/booking_request.py).

Replays the sandbox booking of 1 Dec 19:16 (Sasha 434's trace): the instructed venue.submit_booking went unsent (approval_required,
AgAPI acted on nothing), and her retry sent approvals.mandate with scope.booking {} and asked "for how many, which day, and what time?".
Below the builder: the submit goes through the REAL transport (agapi_route.post) and the REAL vendored builder
(kanoe_contract.build_request, 1.131.0 since Sasha 437 — it accepts the mandate as the input's mandate_id) — no fake above it. What is
handed to the builder, and what reaches the wire, is recorded. Since 1.129.0 the builder no longer refuses it, so the first attempt's
"acted on nothing" is AgAPI's own approval_required answer (_Net.answers); the retry must put the same bytes and the same
Idempotency-Key on the wire, with no second prepare and no second mandate.

NOT PROVEN HERE (until the sandbox booking runs on agapi-sandbox serving 1.131.0): that AgAPI accepts the mandate, acts once for the
key, and the person hearing "Booking now".

    cd backend && python -m unittest tests.test_s436_booking_request_one_owner -v
"""
from __future__ import annotations

import asyncio
import inspect
import json
import time
import unittest
from unittest import mock

import kanoe_contract as KC
from agapi import agapi_route as AR, booking_request as BRQ, v0 as API, venue_submit as VS, venues as VN
from tests.test_s254_handle_it_live import use_fake_agapi
from tests.test_s254_one_decider import ACCT, ALL4, Base, local, reader, engine_from

run = asyncio.run
REAL_BUILD = KC.build_request


class _Net:
    """httpx, stubbed: nothing may leave the machine in a unit test. A request that reaches it is recorded and answered as AgAPI would."""
    sent: list = []
    answers: list = []   # AgAPI's answers, in order; empty → the act is done


    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, headers=None, content=None):
        _Net.sent.append({"url": url, "headers": dict(headers or {}), "body": content})
        status, env = _Net.answers.pop(0) if _Net.answers else (200, {"ok": True, "result": {"status": "sent", "act_id": "act_436"}})

        class R:
            status_code, headers = status, {}

            def json(self):
                return env
        return R()


REFUSED = (403, {"ok": False, "error": {"code": "approval_required", "message": "no approval on this act; nothing done"}})


def wire(sent):
    """What one attempt put on the wire that must be identical on a resend: the URL, the body bytes, the key and the Approval."""
    h = sent["headers"]
    return (sent["url"], sent["body"], h.get("Idempotency-Key"), h.get(KC.APPROVAL_HEADER))


class Below(Base):
    """The submit goes below the fake: VS.CALL is the fake for every read and the mandate, and the REAL transport for the submit."""

    def setUp(self):
        super().setUp()
        self.agapi = use_fake_agapi(self)
        self.built: list = []   # (op, body bytes, idempotency_key) — exactly what each attempt handed the builder
        _Net.sent, _Net.answers = [], []
        fake = VS.CALL

        async def call(op, body, approval=None, account=None):
            if op == "venue.submit_booking":
                self.agapi.calls.append((op, body, approval))
                return await VS._agapi(op, body, approval=approval, account=account)   # → agapi_route.post → the vendored builder
            return await fake(op, body, approval, account)

        def spy(name, input, **kw):
            if name == "venue.submit_booking":
                self.built.append((name, json.dumps(input, sort_keys=True, ensure_ascii=False), kw.get("idempotency_key")))
            return REAL_BUILD(name, input, **kw)
        for p in (mock.patch.object(VS, "CALL", call), mock.patch.object(KC, "build_request", spy),
                  mock.patch.object(AR, "client_for", mock.AsyncMock(return_value=("https://agapi.test", "k_test_436"))),
                  mock.patch("httpx.AsyncClient", _Net)):
            p.start()
            self.addCleanup(p.stop)
        API._IDEM.clear()
        self.addCleanup(API._IDEM.clear)
        VN._HELD.pop(ACCT, None)
        VN.request_closed(ACCT)
        self.day, self.hhmm = local(72.0)

    def turn(self, words, tool="hold_venue", n=1, **over):
        args = {"name": "Casa Gate", "city": "Madrid", "country": "ES", "what": "dinner", "party": 2, "day": self.day, "time": self.hhmm,
                "place_id": "ChIJcasagate254", "idempotency_key": f"s436-{tool}-{n}", **over}
        if tool == "book_venue":
            args = {"approval": {"said": words}, "idempotency_key": f"s436-book-{n}"}
        VN.request_heard(ACCT, words)   # the door: every turn's words join the person's open request (Sasha 392)
        rungs = {"email": ALL4["email"]}
        with mock.patch.object(VN, "_read", reader(rungs, "Casa Gate")), mock.patch.object(VN, "engine_channel", engine_from(rungs, None)):
            return run(API.call(API.Ctx(account=ACCT, mode="test", user_said=words, session="s436", surface="s2", via="wa"), tool, args))

    def first(self, *answers):
        _Net.answers = [REFUSED, *answers]
        out = self.turn(f"Book a table for 2 at Casa Gate on {self.day} at {self.hhmm}, please.")
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"]["code"], "not_sent")   # the 19:16 failure: AgAPI acted on nothing
        self.assertEqual(len(self.built), 1)
        self.assertEqual(len(_Net.sent), 1)                  # 1.131.0's builder built it; AgAPI refused it before any act
        return out


class TheRetryResendsTheSameRequest(Below):
    def test_a_request_that_fails_once_is_retried_byte_identical(self):
        self.first()
        held = VN._HELD.get(ACCT)
        self.assertIsNotNone(held, "the unsent request was dropped — the retry would rebuild it")
        self.assertEqual(held["request"]["unsent"], "approval_required")
        self.assertEqual(held["request"]["terms"], {"party": 2, "date": self.day, "time": self.hhmm})
        _Net.answers = [REFUSED]
        again = self.turn("yes, try again", n=2)
        self.assertEqual(again["error"]["code"], "not_sent")   # refused again: still the same request, still open
        self.assertEqual(len(self.built), 2)
        self.assertEqual(self.built[0], self.built[1])          # the same op, the same body bytes, the same Idempotency-Key
        self.assertEqual(wire(_Net.sent[0]), wire(_Net.sent[1]))   # and the same bytes, key and Approval on the wire
        self.assertTrue(self.built[0][2].startswith("vsubmit_"))
        body = json.loads(self.built[1][1])
        self.assertEqual(set(body), {"end_user", "prepared_id", "mandate_id"})   # party / day / time are AgAPI's, on these two ids
        ops = self.agapi.ops()
        self.assertEqual((ops.count("venue.prepare_booking"), ops.count("approvals.mandate")), (1, 1))   # never prepared or mandated again
        (m,) = [b for o, b, _a in self.agapi.calls if o == "approvals.mandate"]
        self.assertEqual(m["scope"]["booking"], {"prepared_id": body["prepared_id"], "party": 2, "date": self.day, "time": self.hhmm})

    def test_the_yes_door_resends_it_too(self):
        self.first()
        again = self.turn("yes", tool="book_venue", n=2)
        self.assertTrue(again["ok"], again)
        self.assertEqual(self.built[0], self.built[1])
        self.assertEqual(wire(_Net.sent[0]), wire(_Net.sent[1]))
        self.assertEqual(self.agapi.ops().count("approvals.mandate"), 1)

    def test_never_asked_its_terms_again(self):
        self.first()
        again = self.turn("go on then", n=2, party=None, day=None, time=None)   # the model passes no terms at all: none are needed
        self.assertNotEqual((again.get("result") or {}).get("status"), "need_term")
        self.assertFalse(any(o == "approvals.mandate" and b["scope"]["booking"] == {} for o, b, _a in self.agapi.calls))

    def test_when_it_goes_through_it_settles_once(self):
        self.first()
        done = self.turn("yes, try again", n=2)
        self.assertTrue(done["ok"], done)
        refused, sent = _Net.sent
        self.assertEqual(sent["headers"]["Idempotency-Key"], self.built[0][2])   # the request's own key, at AgAPI
        self.assertEqual(json.loads(sent["body"]), json.loads(self.built[0][1]))
        self.assertEqual(wire(refused), wire(sent))
        self.assertNotIn(ACCT, VN._HELD)                                          # settled: nothing left to resend
        self.assertNotIn(ACCT, VN._REQ)                                           # THIS request's words closed (Sasha 392)


class TheBareYesResendsIt(Below):
    """Sasha 437 · found by the sandbox voice proof (2 Dec 13:25, replay store): after the unsent send, her "Want me to try again?" and
    the guest's bare "yes" — the model got it as an open question, called NO tool, and said nothing was waiting. The bare yes is read
    by code from the ONE pending record (agapi/pending), at the door every surface uses (sasha.turn); the turn that went unsent writes
    it (s2_memory.step_pending). Entered here exactly as the proof enters: the real send, the turn's own note, then sasha.turn."""

    ASK = "Nothing reached Casa Gate, so the table for two isn't booked. Want me to try again?"

    def setUp(self):
        super().setUp()
        from agapi import s2_memory as MEM
        self.rec = {}

        async def load(run_, account):
            return dict(self.rec.get(account) or {})

        async def save(run_, account, m):
            self.rec[account] = dict(m)
        for q in (mock.patch.object(MEM, "_run", lambda: object()), mock.patch.object(MEM, "_db_load", load),
                  mock.patch.object(MEM, "_db_save", save), mock.patch.object(MEM, "_load", lambda a: load(None, a))):
            q.start()
            self.addCleanup(q.stop)
        self.MEM = MEM

    def unsent_turn(self):
        self.first()
        run(self.MEM.note_pending(ACCT, [{"tool": "hold_venue", "ok": False, "code": "not_sent"}], self.ASK))

    def yes(self, words="yes"):
        import types
        from agapi import pending as PEND
        from app.agent import sasha as AG
        from tests.test_agapi_guards import _Block, _Stream
        import app.services.llm as LLM
        models = []

        class Msgs:
            def stream(self, **kw):
                models.append(1)
                return _Stream(types.SimpleNamespace(content=[_Block(type="text", text="Trying again now.")]))

            async def create(self, **kw):
                return types.SimpleNamespace(content=[_Block(type="text", text="ok")])
        real = API.call
        calls = []

        async def door(ctx, name, args):   # the tool the turn calls by code, run through the REAL dispatcher as the proof's guest
            calls.append(name)
            return await real(API.Ctx(account=ACCT, mode="test", user_said=words, session="s436", surface="s2", via="wa"), name, args)
        with mock.patch.object(LLM, "client", types.SimpleNamespace(messages=Msgs())), mock.patch.object(API, "call", door):
            evs = run(self._go(AG, words))
        return evs, models, calls, PEND

    @staticmethod
    async def _go(AG, words):
        return [ev async for ev in AG.turn(ACCT, words, [], "t437")]

    def test_the_bare_yes_after_try_again_resends_the_same_request(self):
        self.unsent_turn()
        self.assertEqual(self.rec[ACCT]["pending"]["kind"], "retry")
        evs, models, calls, PEND = self.yes()
        self.assertEqual([c for c in calls if c not in ("get_total", "get_trip", "get_status")], ["book_venue"])   # by code; reads only besides
        self.assertEqual(len(_Net.sent), 2)
        self.assertEqual(wire(_Net.sent[0]), wire(_Net.sent[1]))      # the same URL, bytes, Idempotency-Key and Approval on the wire
        self.assertEqual(self.built[0], self.built[1])
        self.assertEqual(self.agapi.ops().count("approvals.mandate"), 1)
        self.assertNotIn(PEND.NOTHING, [e.get("text") for e in evs if e["type"] == "done"])

    def test_a_later_question_is_what_the_yes_answers(self):
        self.unsent_turn()
        run(self.MEM.note_pending(ACCT, [], "Of course. Do you need flights too?"))   # her next reply: the retry offer is no longer open
        st = run(__import__("agapi.pending", fromlist=["now"]).now(ACCT))
        self.assertEqual(st["now"]["kind"], "question")

    def test_once_it_can_no_longer_go_the_yes_is_her_question(self):
        from agapi import pending as PEND
        self.unsent_turn()
        VN._HELD[ACCT]["request"]["built_at"] = time.time() - BRQ.MANDATE_S - 1   # the instruction's 30 minutes are over
        st = run(PEND.now(ACCT))
        self.assertEqual(PEND.resolve_yes(st), {"do": "model"})                    # never resent: her question, as ever


class TheHeldBookingIsAPlaceNotAName(Below):
    """Sasha 437 · "the same booking" is decided by ONE identity — the place id the held booking was prepared for — never by comparing
    names (venues._is_held). The real mismatch: AgAPI names the held venue "Taverna Correo · Demo"; the model's retry names it as the card
    did, "Taverna Correo", with no place id. On Kanoe's own test card the test-venue mapping (test_venues.vet) rewrites the call first, so
    this runs on a venue it doesn't rewrite — every real venue whose AgAPI name differs from its card's."""

    PID = "ChIJtavernacorreo437"

    def tc(self, words, n, **over):
        from agapi import test_venues as TV
        args = {"name": "Taverna Correo", "city": "Madrid", "country": "ES", "what": "dinner", "party": 2, "day": self.day,
                "time": self.hhmm, "place_id": self.PID, "idempotency_key": f"s437-{n}", **over}
        VN.request_heard(ACCT, words)
        rungs = {"email": ALL4["email"]}

        async def as_given(ctx, a):
            return a
        with mock.patch.object(VN, "_read", reader(rungs, "Taverna Correo · Demo")), mock.patch.object(VN, "engine_channel", engine_from(rungs, None)), \
                mock.patch.object(TV, "vet", as_given):
            return run(API.call(API.Ctx(account=ACCT, mode="test", user_said=words, session="s436", surface="s2", via="wa"), "hold_venue",
                                {k: v for k, v in args.items() if v is not None}))

    def setUp(self):
        super().setUp()
        VN.remember_cards(ACCT, [{"place_id": self.PID, "name": "Taverna Correo", "city": "Madrid", "country": "ES"}])   # the card they saw
        _Net.answers = [REFUSED]
        out = self.tc(f"Book a table for 2 at Taverna Correo on {self.day} at {self.hhmm}, please.", 1)
        self.assertEqual(out["error"]["code"], "not_sent")
        self.assertEqual((VN._HELD[ACCT]["venue"], VN._HELD[ACCT]["place_id"]), ("Taverna Correo · Demo", self.PID))

    def test_the_cards_name_without_a_place_id_is_the_held_booking(self):
        again = self.tc("yes, try again", 2, place_id=None)          # "Taverna Correo" — the name on the card, not AgAPI's
        self.assertTrue(again["ok"], again)
        self.assertEqual(wire(_Net.sent[0]), wire(_Net.sent[1]))      # resent: the same URL, bytes, Idempotency-Key and Approval
        self.assertEqual(self.agapi.ops().count("approvals.mandate"), 1)

    def test_a_name_on_no_card_is_never_resent_as_the_held_booking(self):
        self.tc("book Bar Otro instead", 2, name="Bar Otro", place_id=None)
        self.assertFalse(len(_Net.sent) == 2 and wire(_Net.sent[0]) == wire(_Net.sent[1]))   # never Taverna Correo's request again

    def test_a_place_id_is_decided_by_the_id_alone(self):
        import inspect
        for fn in (VN._same_booking, VN.hold_venue):
            self.assertNotIn("_base(", inspect.getsource(fn))   # every caller asks _is_held: the one identity
        held = {"place_id": self.PID, "venue": "Taverna Correo · Demo"}
        ctx = API.Ctx(account=ACCT, mode="test", user_said="", session="s436", surface="s2", via="wa")
        self.assertFalse(VN._is_held(ctx, {"name": "Taverna Correo · Demo", "place_id": "ChIJother"}, held))   # the same NAME, another place
        self.assertTrue(VN._is_held(ctx, {"name": "Taverna Correo"}, held))                                  # the card's name → its id


class TheProofForcesOneFirstFailure(unittest.TestCase):
    """Sasha 437 · the sandbox proof (scripts/voice_proof) holds back the guest's FIRST submit at the transport (approval_required — AgAPI
    acted on nothing), so the retry runs for real; it passes only when the retry sent the SAME Idempotency-Key and AgAPI made ONE act."""

    def go(self, keys_sent):
        from scripts import voice_proof as VP
        from booking_signer import guest_accounts as GA, ops
        import scripts.core_suites as CS
        wire_seen = []

        async def real_post(url, key, op, body, timeout, **kw):
            wire_seen.append(AR._ACT_KEY.get())
            return {"ok": True, "result": {"status": "sent", "act_id": "act_437"}}

        async def guest(a, turns, VT, BR, contact=""):   # the conversation, reduced to its two sends (each under ITS request's key)
            outs = []
            for k in keys_sent:
                with AR.act_key(k):
                    outs.append(await AR.post("https://sandbox.test", "k", "venue.submit_booking", {}, 5))
            acts = [o["result"]["act_id"] for o in outs if o.get("ok")]
            return [{"act_id": x} for x in acts], ["Booking now: Taverna Correo · Demo, 2 people."]
        with mock.patch.object(AR, "post", real_post), \
                mock.patch.object(GA, "create_guest", mock.AsyncMock(return_value=({"account_id": "acct-437"}, None))), \
                mock.patch.object(VS, "target", mock.AsyncMock(return_value="sandbox")), \
                mock.patch.object(CS, "_book_by_voice", guest), mock.patch.object(ops, "ADMIN", mock.AsyncMock(return_value=(200, {}))):
            out = run(VP.run(mock.AsyncMock()))
            self.assertIs(AR.post, real_post)            # put back
        return out, wire_seen

    def test_the_retry_with_the_same_key_passes(self):
        out, wire_seen = self.go(["vsubmit_a", "vsubmit_a"])
        self.assertEqual(wire_seen, ["vsubmit_a"])        # the first was held back before the transport; the retry reached it
        self.assertEqual((out["booked"], out["act_id"], out["retry"]), (True, "act_437", {"submits": 2, "same_key": True}))

    def test_a_retry_under_a_new_key_fails_the_proof(self):
        out, _ = self.go(["vsubmit_a", "vsubmit_b"])
        self.assertFalse(out["booked"])
        self.assertIn("same key False", out["why"])


class NotARetry(Below):
    def test_another_party_in_their_words_is_a_new_request(self):
        self.first()
        self.turn("actually make it 4 of us", n=2, party=4)
        mandates = [b["scope"]["booking"] for o, b, _a in self.agapi.calls if o == "approvals.mandate"]
        self.assertEqual(len(mandates), 2)                       # a new instruction, with the term THEY changed
        self.assertEqual({k: mandates[1][k] for k in ("party", "date", "time")}, {"party": 4, "date": self.day, "time": self.hhmm})
        self.assertEqual(len(self.built), 2)
        self.assertNotEqual(self.built[0][2], self.built[1][2])  # a new request, its own key

    def test_another_venue_is_a_new_request(self):
        self.first()
        self.turn("book Bar Otro instead", n=2, name="Bar Otro", place_id="ChIJbarotro")
        self.assertEqual(self.agapi.ops().count("approvals.mandate"), 2)   # prepared and instructed again — never Casa Gate's request resent
        self.assertNotEqual(self.built[0][2], self.built[-1][2])

    def test_an_expired_instruction_is_not_resent(self):
        self.first()
        VN._HELD[ACCT]["request"]["built_at"] = time.time() - BRQ.MANDATE_S - 1
        self.turn("yes, try again", n=2)
        self.assertEqual(self.agapi.ops().count("approvals.mandate"), 2)   # a new instruction, never the expired one resent


class NeverABookingTwice(Below):
    def test_an_answer_that_may_have_acted_is_never_resent(self):
        async def timeout(*a, **k):
            return {"ok": False, "error": {"code": "timeout", "message": "ReadTimeout"}}
        with mock.patch.object(AR, "post", timeout):
            self.turn(f"Book a table for 2 at Casa Gate on {self.day} at {self.hhmm}, please.")
        self.assertNotIn(ACCT, VN._HELD)   # settled as before: said, never resent on a guess that it didn't go

    def test_only_codes_where_agapi_acted_on_nothing_are_resent(self):
        for c in ("timeout", "unreachable", "outcome_unknown", "upstream_timeout", "upstream_unreachable", "internal"):
            self.assertFalse(BRQ.unsent({"code": c}), c)
        self.assertTrue(BRQ.unsent({"code": "approval_required"}))


class OneOwner(unittest.TestCase):
    def test_the_submit_sends_only_the_built_request(self):
        src = inspect.getsource(VS.submit_instructed)
        self.assertIn("BRQ.request(held, uid)", src)
        self.assertIn("AR.act_key(req[\"idempotency_key\"])", src)
        self.assertNotIn('held["mandate_id"]', src)   # the body has ONE builder: booking_request.body_of

    def test_nothing_closes_the_request_before_its_send(self):
        for fn in (VN._act, VN._send_instructed):
            self.assertNotIn("request_closed(", inspect.getsource(fn))
        self.assertIn("request_closed(account)", inspect.getsource(VN._settle))
        self.assertIn("_settle(ctx.account, held)", inspect.getsource(VN._finish))

    def test_the_retry_is_checked_before_any_term_is_read(self):
        src = inspect.getsource(VN.hold_venue)
        self.assertLess(src.index("_retry(ctx, a, held)"), src.index("_terms_asked(ctx, a)"))
        self.assertIn("_retry(ctx, {}, q)", inspect.getsource(VN.book_venue))

    def test_the_transport_carries_the_requests_key(self):
        with AR.act_key("vsubmit_x"):
            self.assertEqual(AR._ACT_KEY.get(), "vsubmit_x")
        self.assertIsNone(AR._ACT_KEY.get())
        self.assertIn("idempotency_key or _ACT_KEY.get()", inspect.getsource(AR.post))


if __name__ == "__main__":
    unittest.main()
