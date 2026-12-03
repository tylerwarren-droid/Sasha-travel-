"""Sasha 427 · EVERY AgAPI REQUEST SASHA SENDS IS BUILT BY THE CONTRACT PACKAGE (CR 238) — never by Sasha.

29 Nov: Julia's reader got 400 from agapi-live on every offseason.deltas read: each caller wrote its own headers and none read the spec.
Sasha 426 moved that into agapi/contract_request.py — a second copy of the request path. CR 238 put the ONE builder in kanoe_contract
(build_request, from each operation's own rules); agapi_route.post — the ONE transport — now sends exactly what it builds, and a caller
gives only the facts it holds (approval, an act's own retry key, the guest's token). This test:
  · Julia's real path (reader.deltas → agapi_route.post → the HTTP request, captured at the client) sends, for every level she can ask,
    the request build_request makes — its path, its headers, no Idempotency-Key on a read;
  · an act gets its key, a caller's own key and Approval travel as the package builds them, Sasha's own headers ride beside them;
  · what the package can't build (not in the contract, an act without its Approval) is never sent;
  · no file outside kanoe_contract writes a contract header, and no code but agapi_route.post posts to AgAPI.

    cd backend && python -m unittest tests.test_s427_one_request_builder -v
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import re
import unittest
from unittest import mock

import kanoe_contract as KC
from agapi import agapi_route as AR
from products.luxury import reader as RD

run = asyncio.run
BACKEND = pathlib.Path(__file__).resolve().parents[1]
CONTRACT_HEADERS = ("AgAPI-Version", "AgAPI-Request-Id", "Idempotency-Key", "AgAPI-Approval-Id")


class Capture:
    """httpx.AsyncClient as AgAPI's door sees it: every request, as sent."""

    def __init__(self, test, answer=None):
        self.test, self.answer = test, answer or {"ok": True, "result": {"level": "destination", "as_of": "2037-01-01T00:00:00Z", "items": []}}

    def __call__(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, headers=None, content=None):
        self.test.sent.append((url, dict(headers or {}), content))
        answer = self.answer

        class Resp:
            status_code, headers = 200, {}

            def json(self):
                return answer
        return Resp()


class Base(unittest.TestCase):
    def setUp(self):
        self.sent = []
        p = mock.patch("httpx.AsyncClient", Capture(self))
        p.start()
        self.addCleanup(p.stop)

    def headers_as_built(self, h):
        return {k: v for k, v in h.items() if k in CONTRACT_HEADERS or k == "Content-Type"}


class JuliasCall(Base):
    def setUp(self):
        super().setUp()

        async def client_for(family, *a, **k):
            return "https://agapi.test", "agp_test_x"
        p = mock.patch.object(AR, "client_for", client_for)
        p.start()
        self.addCleanup(p.stop)

    def test_every_level_she_can_ask_goes_out_as_the_package_builds_it(self):
        asks = [{"level": "destination"}, {"level": "destination", "destination_key": "seed:scottsdale"},
                {"level": "hotel", "destination_key": "seed:scottsdale"}, {"level": "hotel", "destination_key": "seed:luxor", "hotel_id": "h1"}]
        for a in asks:
            self.assertTrue(run(RD.deltas(a))["ok"])
        self.assertEqual(len(self.sent), len(asks))
        for url, h, content in self.sent:
            body = json.loads(content)
            built = KC.build_request(KC.OP.OFFSEASON_DELTAS, body, request_id=h["AgAPI-Request-Id"])
            self.assertEqual(url, "https://agapi.test" + built["path"])
            self.assertEqual(self.headers_as_built(h), built["headers"], "exactly the package's headers")
            self.assertNotIn("Idempotency-Key", h, "a read carries no key (CR 238)")
            self.assertEqual(h["Authorization"], "Bearer agp_test_x")
            self.assertEqual(content.decode(), built["body"])


class TheTransport(Base):
    def test_an_act_gets_its_key_and_a_callers_own_key_and_approval_travel_as_built(self):
        run(AR.post("https://agapi.test", "k", KC.OP.GROUP_BOOK, {"x": 1}, 1.0, approval="apr_1", idempotency_key="s334_mine_0000000000"))
        run(AR.post("https://agapi.test", "k", KC.OP.OUTCOMES_RECORD, {"x": 1}, 1.0))
        (_, mine, _), (_, auto, _) = self.sent
        self.assertEqual((mine["Idempotency-Key"], mine["AgAPI-Approval-Id"]), ("s334_mine_0000000000", "apr_1"))
        self.assertEqual(KC.RULES[KC.OP.OUTCOMES_RECORD]["cls"], "act")
        self.assertTrue(auto["Idempotency-Key"], "an act is given its key by the package")

    def test_sashas_own_headers_ride_beside_the_contracts(self):
        with AR.lane("gate-1"):
            run(AR.post("https://agapi.test", "k", KC.OP.OFFSEASON_DELTAS, {"level": "destination"}, 1.0, guest_token="gt_1"))
        h = self.sent[0][1]
        self.assertEqual((h["AgAPI-Lane"], h["X-Sasha-Guest-Token"]), ("gate-1", "gt_1"))

    def test_what_the_package_cannot_build_is_never_sent(self):
        self.assertEqual(run(AR.post("https://agapi.test", "k", "nothing.here", {}, 1.0))["error"]["code"], "unknown_operation")
        self.assertEqual(self.sent, [])
        # P183 (contract 1.145.0) · an act with no Approval is not the package's to refuse: it is BUILT, without the Approval header, and
        # AgAPI's one gate answers approval_required with the read-back (a door's cancel quote) — the second copy of that rule is gone
        needs = next(op for op, r in KC.RULES.items() if r["requires_approval"] and not r["built_in"])
        req = KC.build_request(needs, {})
        self.assertNotIn(KC.APPROVAL_HEADER, req["headers"])


class OneBuilder(unittest.TestCase):
    def _sasha_files(self):
        from tests import vendored as VENDORED
        skip = VENDORED.files()
        for f in sorted(BACKEND.rglob("*.py")):
            rel = f.relative_to(BACKEND).parts
            if rel[0] in ("tests", "kanoe_contract", "venv", ".venv") or f.resolve() in skip:
                continue
            yield f

    def test_no_file_outside_the_package_writes_a_contract_header(self):
        pat = re.compile(r"""["'](%s)["']""" % "|".join(map(re.escape, CONTRACT_HEADERS)))   # as sent (a response's lower-case read is not a write)
        hits = [f"{f.relative_to(BACKEND)}:{i}" for f in self._sasha_files()
                for i, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1) if pat.search(line)]
        self.assertEqual(hits, [], "a request part written outside kanoe_contract.build_request")

    def test_no_code_but_the_transport_posts_to_agapi(self):
        hits = [f"{f.relative_to(BACKEND)}:{i}" for f in self._sasha_files()
                for i, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
                if re.search(r"""(/v1/\{|\[["']path["']\])""", line) and "googleapis" not in line]
        self.assertEqual(hits, [l for l in hits if l.startswith("agapi/agapi_route.py:")], "an AgAPI request outside agapi_route.post")
        self.assertEqual(len(hits), 1, hits)


if __name__ == "__main__":
    unittest.main()
