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
