"""P284 · A SEAT JOB'S ANSWER IS PUSHED, AND "STAND BY" ALWAYS ENDS — AgAPI 1.147.0's job lifecycle (one job per seat-backed request:
queued → running → done | refused | expired, with a deadline; a repeat answers 409 idempotency_in_flight with details.job) and spec 1.4's
signed job.finished webhook (EU P283, W7). Replayed through the REAL WhatsApp turn and the REAL webhook receiver (booking_signer.
agapi_webhook.receive, its AgAPI-Signature check), on test_p262's harness against the fake AgAPI on the contract's transport.

  push arrives   → the SAME act, SAME key, at once → the rates said unprompted, once
  push lost      → the wait's own re-send after Retry-After delivers
  seat_signed_out→ the wait goes on (never ended before the deadline)
  expired        → AgAPI's named refusal → §4.5's Unreachable words, and the next ask is a NEW key
  push twice     → one message
  past deadline  → asked once more, then §4.5's Unreachable words — never "Stand by" without an ending

    cd backend && python -m unittest tests.test_p284_job_finished -v
"""
from __future__ import annotations

import asyncio
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from agapi import pending as PEND, stay_door as SD
from booking_signer import agapi_webhook as AW
from tests import test_p239_tool_surfaces as P239
from tests import test_p262_stay_steps as P262
from tests.test_p269_booked_told import SECRET, signed
from tests.test_w5_stay_door import ACCOUNT


def _at(minutes: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def in_flight(reason=None, deadline_min=30.0, retry=60):
    job = {"state": "queued" if reason else "running", "reason": reason, "deadline": _at(deadline_min), "retry_after_s": retry}
    return (409, {"ok": False, "error": {"code": "idempotency_in_flight", "message": "That request is on the seat; ask again with the same key.",
                                         "details": {"job": job}}}, {"Retry-After": str(retry)})


def ended(state="expired", reason="deadline"):   # AgAPI 1.147.0: a job that ended without a read → 503 seat_unavailable, details.job
    return (503, {"ok": False, "error": {"code": "seat_unavailable", "message": "We couldn't check that right now.",
                                         "details": {"job": {"state": state, "reason": reason, "deadline": _at(-1), "retry_after_s": 0}}}}, {})


TIMEOUT = "timeout"


def timed_out():
    return TIMEOUT   # no answer in the transport's time (httpx's ReadTimeout): agapi_route says "timeout" — no word on the job


class _Harness(unittest.TestCase):   # test_p262's harness, borrowed — subclassing Steps would run its tests twice
    setUp, say, landed, run_, link = (P262.Steps.setUp, P262.Steps.say, P262.Steps.landed, P262.Steps.run_, P262.Steps.link)


class JobFinished(_Harness):
    def setUp(self):
        super().setUp()
        import httpx
        handler = self.fake.handler

        def or_timeout(request):
            a = self.fake.answers.get(request.url.path.rsplit("/", 1)[-1])
            if isinstance(a, list) and a and a[0] == TIMEOUT:
                a.pop(0)
                self.fake.seen.append({"op": request.url.path.rsplit("/", 1)[-1], "headers": dict(request.headers), "body": {}})
                raise httpx.ReadTimeout("no answer in time")
            return handler(request)
        self.fake.handler = or_timeout
        from agapi import s2_memory as M

        async def accounts_with(name):   # s2_memory's own listing, over the harness's in-process rows
            return [(acc, v) for (acc, n), v in self.mem.items() if n == name and v]
        p = mock.patch.object(M, "accounts_with", accounts_with)
        p.start()
        self.addCleanup(p.stop)

    def ops(self, op):
        return [s for s in self.fake.seen if s["op"] == op]

    def checks(self, *answers):
        self.fake.answers["stays.check"] = list(answers)

    async def push(self, state="done", reason=None, key=None, wid="whd_1", op="stays.check"):
        """AgAPI's job.finished, signed as AgAPI signs it, through the real receiver."""
        key = key or self.ops("stays.check")[0]["headers"]["idempotency-key"]
        job = {"operation": op, "idempotency_key": key, "state": state, "ended_at": _at(0), **({"reason": reason} if reason else {})}
        raw = json.dumps({"webhook_id": wid, "event": "job.finished", "created_at": _at(0), "account": "acc_x", "mode": "live",
                          "data": {"job": job}})
        with mock.patch.dict(os.environ, {AW.SECRET["live"]: SECRET, AW.SECRET["sandbox"]: ""}):
            return await AW.receive(raw.encode(), signed(SECRET, raw))

    async def asked(self):
        """The link, while the seat is still reading: Stand by, and the wait's loop HELD (the push comes first)."""
        said, _ = await self.say(P239.SAID, self.link())
        self.assertEqual(said, P262.STAND_BY)
        self.assertEqual(SD._kept.__name__, "_kept")
        w = (await SD._kept(ACCOUNT))[SD.WAIT]
        self.assertTrue(w["deadline"])
        return w

    def hold_the_loop(self):
        self.gate = asyncio.Event()

        async def sleep(s):
            self.waits.append(s)
            await self.gate.wait()
        p = mock.patch.object(SD, "SLEEP", sleep)
        p.start()
        self.addCleanup(p.stop)

    # ── push arrives → answer delivered, once; the loop then finds nothing to say ─────────────────────────────────────────────────
    def test_push_arrives_the_rates_are_delivered_unprompted_once(self):
        self.checks(in_flight(), self.fake.answers["stays.check"])
        self.hold_the_loop()

        async def go():
            await self.asked()
            status, body = await self.push("done")
            self.assertEqual((status, body), (200, {"ok": True}))
            self.assertEqual(self.sent, [P262.RATES_SAID])
            keys = {s["headers"]["idempotency-key"] for s in self.ops("stays.check")}
            self.assertEqual(len(keys), 1)                                    # the SAME act, the SAME key
            self.assertEqual((await PEND.now(ACCOUNT))["now"]["kind"], "stay_pick")
            self.gate.set()
            await self.landed()                                              # the held loop wakes: its answer is not said twice
            self.assertEqual(self.sent, [P262.RATES_SAID])
        self.run_(go())

    # ── push lost → the wait's own re-send delivers ──────────────────────────────────────────────────────────────────────────────
    def test_push_lost_the_wait_delivers(self):
        self.checks(in_flight(), in_flight(), self.fake.answers["stays.check"])

        async def go():
            await self.asked()
            await self.landed()
            self.assertEqual(self.sent, [P262.RATES_SAID])
            self.assertEqual(self.waits, [60.0, 60.0])                       # AgAPI's own Retry-After, each time
        self.run_(go())

    # ── seat_signed_out → the wait goes on until it resumes ──────────────────────────────────────────────────────────────────────
    def test_seat_signed_out_keeps_waiting_then_delivers(self):
        self.checks(in_flight("seat_signed_out"), *[in_flight("seat_signed_out") for _ in range(5)], timed_out(),
                    self.fake.answers["stays.check"])

        async def go():
            await self.asked()
            await self.landed()
            self.assertEqual(self.sent, [P262.RATES_SAID])                   # no Unreachable words while the seat waited for sign-in
            self.assertEqual(len(self.ops("stays.check")), 8)
        self.run_(go())

    # ── expired → the named refusal → §4.5's Unreachable words; the next ask is a NEW key ────────────────────────────────────────
    def test_expired_push_says_the_refusal_line_and_a_new_ask_is_a_new_key(self):
        answer = self.fake.answers["stays.check"]
        self.checks(in_flight(), ended("expired", "seat_signed_out"), answer)
        self.hold_the_loop()

        async def go():
            await self.asked()
            first = self.ops("stays.check")[0]["headers"]["idempotency-key"]
            await self.push("expired", "seat_signed_out")
            self.assertEqual(self.sent, [SD.W["unreachable"]])
            self.assertIsNone((await SD._kept(ACCOUNT)).get(SD.WAIT))
            said, _ = await self.say(P239.SAID, self.link())                  # they ask again: a fresh check, under a NEW key
            self.assertEqual(said, P262.RATES_SAID)
            self.assertNotEqual(self.ops("stays.check")[-1]["headers"]["idempotency-key"], first)
            self.gate.set()
        self.run_(go())

    def test_an_unknown_reason_is_tolerated(self):
        self.checks(in_flight(), ended("refused", "a_reason_not_known_yet"))
        self.hold_the_loop()

        async def go():
            await self.asked()
            self.assertEqual(await self.push("refused", "a_reason_not_known_yet"), (200, {"ok": True}))
            self.assertEqual(self.sent, [SD.W["unreachable"]])
            self.gate.set()
        self.run_(go())

    # ── duplicate push → one message ─────────────────────────────────────────────────────────────────────────────────────────────
    def test_the_same_push_twice_is_one_message(self):
        self.checks(in_flight(), self.fake.answers["stays.check"])
        self.hold_the_loop()

        async def go():
            await self.asked()
            await asyncio.gather(self.push("done"), self.push("done"))      # W4: at least once — even at the same moment
            await self.push("done")                                         # and again, later
            await self.push("done", wid="whd_2")                            # a second delivery under another id
            self.assertEqual(self.sent, [P262.RATES_SAID])
            self.gate.set()
        self.run_(go())

    def test_a_hold_s_push_delivers_the_read_back(self):   # trip.hold for a stay is a seat job too
        hold = self.fake.answers["trip.hold"]
        self.fake.answers["trip.hold"] = [in_flight(), hold]
        self.hold_the_loop()

        async def go():
            said, _ = await self.say(P239.SAID, self.link())
            self.assertEqual(said, P262.RATES_SAID)
            said, _ = await self.say("1")
            self.assertEqual(said, P262.STAND_BY)
            key = self.ops("trip.hold")[0]["headers"]["idempotency-key"]
            await self.push("done", key=key, op="trip.hold")
            self.assertEqual(self.sent, [P262.READ_BACK])
            self.assertEqual({s["headers"]["idempotency-key"] for s in self.ops("trip.hold")}, {key})
            self.assertEqual((await PEND.now(ACCOUNT))["now"]["kind"], "yes")
            self.gate.set()
        self.run_(go())

    def test_a_push_for_no_wait_of_ours_does_nothing(self):
        async def go():
            self.assertEqual(await self.push("done", key="stays_" + "z" * 32), (200, {"ok": True}))
            self.assertEqual(self.sent, [])
            self.assertEqual(self.ops("stays.check"), [])
        self.run_(go())

    def test_an_unsigned_push_is_refused(self):
        async def go():
            raw = json.dumps({"webhook_id": "whd_x", "event": "job.finished", "mode": "live", "data": {"job": {}}})
            with mock.patch.dict(os.environ, {AW.SECRET["live"]: SECRET}):
                self.assertEqual((await AW.receive(raw.encode(), None))[0], 401)
        self.run_(go())

    # ── the deadline passes with no answer → asked once more, then an ending ──────────────────────────────────────────────────────
    def test_past_the_deadline_with_no_answer_ends_in_the_unreachable_words(self):
        self.checks(in_flight(deadline_min=-0.01), timed_out(), timed_out(), timed_out())

        async def go():
            await self.asked()
            await self.landed()
            self.assertEqual(self.sent, [SD.W["unreachable"]])
            self.assertEqual(len(self.ops("stays.check")), 3)                # the first ask, once more at the deadline, then ended
            self.assertIsNone((await SD._kept(ACCOUNT)).get(SD.WAIT))
            self.assertIsNone((await SD._kept(ACCOUNT)).get("check"))        # its key is spent: a new try is a new key
        self.run_(go())

    def test_no_word_before_the_deadline_never_ends_the_wait(self):
        self.checks(in_flight(), timed_out(), timed_out(), self.fake.answers["stays.check"])

        async def go():
            await self.asked()
            await self.landed()
            self.assertEqual(self.sent, [P262.RATES_SAID])
        self.run_(go())


class Registration(unittest.TestCase):
    def test_the_endpoint_names_job_finished_beside_the_two_endings(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "scripts", "agapi_webhook_register.py")).read()
        self.assertIn("list(SD.EVENTS) + [SD.JOB_EVENT]", src)
        self.assertEqual(SD.JOB_EVENT, "job.finished")
        self.assertIn("OP.WEBHOOKS_REVOKE", src)                              # no update op at AgAPI: replace = register, then revoke
        self.assertIn("{','.join(events)}", src)                              # the key names the events: a re-run is the same act


if __name__ == "__main__":
    unittest.main()
