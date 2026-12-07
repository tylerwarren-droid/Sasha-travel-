"""P124 (CR's finding on agapi #222: venue.submit_booking / change_booking / cancel_booking dedupe by their Idempotency-Key) ·
A CHANGE AND A CANCEL EACH CARRY THEIR OWN KEY. Before: Sasha sent venue.change_booking and venue.cancel_booking with no act key,
so the contract's builder made a fresh random key per call — a retry was a new key, never deduped. Now the key is made ONCE with the
read-back (booking_request.manage_key), kept on what's held (s2_manage's hold, venues' _CANCEL = the read-back's own dict), and the
read-back, the approved send and every retry carry it — as venue.submit_booking does (booking_request.request). A new read-back is a
new request, with a new key.

    cd backend && python -m unittest tests.test_p124_manage_keys -v
"""
from __future__ import annotations

import asyncio
import inspect
import unittest
from unittest import mock

from kanoe_contract import ERR, OP
from agapi import agapi_route as AR, booking_request as BRQ, venue_submit as VS

ACCT = "00000000-0000-4000-8000-000000000124"


class _Wire:
    def __init__(self):
        self.sent = []

    async def call(self, op, body, approval=None, account=None):
        self.sent.append((op, AR._ACT_KEY.get(), approval))
        if approval is None:   # the read-back (AgAPI asks for the yes; never stored for replay, agapi #222)
            return {"ok": False, "error": {"code": ERR.APPROVAL_REQUIRED, "message": "yes first",
                                           "details": {"read_back_id": "rbk_1", "lines": ["Change: 22:00"], "read_back_sha256": "a" * 64}}}
        res = {OP.VENUE_CHANGE_BOOKING: {"change_act_id": "act_chg"}, OP.VENUE_CANCEL_BOOKING: {"cancel_act_id": "act_cnl"}}.get(op, {"act_id": "act_new"})
        return {"ok": True, "result": {"status": "sent", **res}}


class TheirOwnKey(unittest.TestCase):
    def setUp(self):
        self.w = _Wire()

        async def end_user(account, *a, **k):
            return "usr_p124"

        async def approval(account, rid, said):
            return "apv_1"

        async def remember(account, act):
            return None

        async def acts_of(account):
            return []
        for q in (mock.patch.object(VS, "CALL", self.w.call), mock.patch.object(VS, "end_user", end_user),
                  mock.patch.object(VS, "_approval", approval), mock.patch.object(VS, "_remember", remember),
                  mock.patch.object(VS, "acts_of", acts_of), mock.patch.object(VS, "door", lambda: None)):
            q.start()
            self.addCleanup(q.stop)

    def keys(self, op):
        return [k for o, k, _ in self.w.sent if o == op]

    def go(self, read_back, submit, op, what):
        rb = asyncio.run(read_back())
        self.assertTrue(rb["ok"], rb)
        self.assertTrue(rb["idempotency_key"].startswith(f"v{what}_"))
        held = {**rb, "kind": "change", "ask": {"at": "22:00"}}
        asyncio.run(submit(held))
        asyncio.run(submit(held))   # a retry of the same yes
        ks = self.keys(op)
        self.assertEqual(len(ks), 3)
        self.assertEqual(len(set(ks)), 1, "the read-back, the approved send and its retry carry ONE key")
        self.assertEqual(ks[0], rb["idempotency_key"])
        asyncio.run(read_back())   # asked again: a new request
        self.assertNotEqual(self.keys(op)[-1], ks[0], "a new read-back is a new key")

    def test_a_change_carries_its_own_key(self):
        self.go(lambda: VS.change_read_back(ACCT, "act_1", "change", at="22:00"),
                lambda held: VS.change_submit(ACCT, held, "yes"), OP.VENUE_CHANGE_BOOKING, "change")

    def test_a_cancel_carries_its_own_key(self):
        self.go(lambda: VS.cancel_read_back(ACCT, "act_1"), lambda held: VS.cancel_submit(ACCT, held, "yes"),
                OP.VENUE_CANCEL_BOOKING, "cancel")

    def test_a_cards_yes_is_one_request_and_its_retry_the_same_key(self):
        """The card path (VS.submit): the read-back it answers may have come under the instruction's body, so the approved send is its
        OWN request — its key made once and kept on what's held; a retry of the same yes carries it again."""
        async def target(account):
            return "sandbox"

        async def simulate(op, body, approval=None, account=None):
            if op == OP.SANDBOX_SIMULATE_APPROVAL:
                return {"ok": True, "result": {"approval_id": "apv_1"}}
            return await self.w.call(op, body, approval=approval, account=account)
        held = {"read_back_id": "rbk_1", "prepared_id": "prp_1", "end_user": "usr_p124", "venue": "Taverna"}
        with mock.patch.object(VS, "target", target), mock.patch.object(VS, "CALL", simulate):
            asyncio.run(VS.submit(ACCT, held, "yes"))
            asyncio.run(VS.submit(ACCT, held, "yes"))
        ks = self.keys(OP.VENUE_SUBMIT_BOOKING)
        self.assertEqual(len(ks), 2)
        self.assertEqual(len(set(ks)), 1)
        self.assertTrue(ks[0].startswith("vsubmit_"))

    def test_a_submit_read_back_has_its_own_key(self):
        rb = asyncio.run(VS.read_back(ACCT, "prp_1"))
        self.assertEqual(self.keys(OP.VENUE_SUBMIT_BOOKING), [rb["idempotency_key"]])

    def test_the_holds_keep_it(self):
        from agapi import s2_manage as SM, venues as VN
        self.assertIn('idempotency_key=rb.get("idempotency_key")', inspect.getsource(SM))   # the change's hold
        self.assertIn("_CANCEL[ctx.account] = {**rb,", inspect.getsource(VN))               # the cancel's hold IS the read-back

    def test_every_venue_act_is_sent_inside_its_key(self):
        src = inspect.getsource(VS)
        for op in ("OP.VENUE_SUBMIT_BOOKING", "OP.VENUE_CHANGE_BOOKING", "OP.VENUE_CANCEL_BOOKING"):
            for i in [i for i in range(len(src)) if src.startswith(f"_call(account, {op}", i)]:
                self.assertIn("AR.act_key(", src[max(0, i - 400):i], f"{op} at {i}: sent outside its own key")
