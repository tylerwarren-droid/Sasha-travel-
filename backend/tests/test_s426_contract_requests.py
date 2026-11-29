"""Sasha 426 · EVERY AgAPI REQUEST SASHA SENDS IS ONE THE PUBLISHED CONTRACT ACCEPTS — Julia's offseason.deltas read first.

29 Nov: Julia's reader (products/luxury/reader.py) and the LuxuryOffseason site both got 400 idempotency_key_required from agapi-live on
every offseason.deltas read — the op is idempotent in AgAPI's spec, and no caller read the spec. The fix is in the ONE transport
(agapi_route.post → agapi/contract_request.headers, from the vendored spec entry). This test, the same checks as the site's
tests/contract.test.mjs:
  · the vendored spec is byte-for-byte the set AGAPI_MANIFEST.json lists (the writer's own sums; nothing missing, nothing extra);
  · Julia's real call path (reader.deltas → agapi_route.post) sends, for every level she can ask, a request whose input validates
    against the operation's input schema and whose whole request validates against request.schema.json — AgAPI's own schemas;
  · every operation in the contract gets an Idempotency-Key exactly when its entry is idempotent, and a caller's own key is kept;
  · the shape that broke live (no key, no version, no request id) is refused by the same check;
  · there is ONE way out to AgAPI: no other code posts to an AgAPI /v1/ path.

    cd backend && python -m unittest tests.test_s426_contract_requests -v
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import pathlib
import re
import unittest
from unittest import mock

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from agapi import agapi_route as AR, contract_request as CRQ
from products.luxury import reader as RD

run = asyncio.run
BACKEND = pathlib.Path(__file__).resolve().parents[1]
K = BACKEND / "kanoe_contract"
REQUEST = "https://agapi.kanoe.dev/v1/schemas/request.schema.json"


def _registry() -> Registry:
    """AgAPI's own schemas, each under its own $id: the contract's refs resolve to the vendored bytes, never the network."""
    reg = Registry()
    for p in sorted((K / "spec").rglob("*.json")):
        s = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(s, dict) and s.get("$schema") and s.get("$id"):
            reg = reg.with_resource(s["$id"], Resource.from_contents(s))
    return reg


REG = _registry()


def errors(schema, value):
    return [e.message for e in Draft202012Validator(schema, registry=REG, format_checker=FormatChecker()).iter_errors(value)]


def schema_of(x):
    """An entry's input/output: an inline schema, or a $ref to one of AgAPI's own (the ext operations carry a ref)."""
    return {"$ref": x} if isinstance(x, str) else x


def problems(op, body, sent):
    e = CRQ.entry(op)
    out = [f"input: {m}" for m in errors(schema_of(e["input"]), body)]
    out += [f"request: {m}" for m in errors({"$ref": REQUEST}, CRQ.transport(op, body, sent))]
    has_key = any(k.lower() == "idempotency-key" for k in sent)
    if bool(e["idempotent"]) != has_key:
        out.append(f"Idempotency-Key {'missing' if e['idempotent'] else 'sent'} (idempotent: {e['idempotent']})")
    return out


class TheVendoredSpec(unittest.TestCase):
    def test_byte_identical_with_the_manifest_nothing_extra(self):
        listed = json.loads((K / "AGAPI_MANIFEST.json").read_text())["sources_sha256"]
        have = {str(p.relative_to(K)): hashlib.sha256(p.read_bytes()).hexdigest() for p in (K / "spec").rglob("*") if p.is_file()}
        self.assertEqual(have, listed, "kanoe_contract/spec must be exactly the files AGAPI_MANIFEST.json lists, at their sums")

    def test_the_spec_is_the_release_the_package_is(self):
        v = json.loads((K / "VENDORED.json").read_text())
        self.assertEqual(json.loads((K / "AGAPI_MANIFEST.json").read_text())["version"], v["version"])
        self.assertIn(v["agapi_commit"], v["spec"]["source"])


class JuliasCall(unittest.TestCase):
    """Through the REAL path: reader.deltas → agapi_route.post → the HTTP request, captured at the client."""

    def setUp(self):
        self.sent = []
        test = self

        class Resp:
            status_code = 200
            headers = {"agapi-version": "1.2"}

            def json(self):
                return {"ok": True, "result": {"level": "destination", "as_of": "2037-01-01T00:00:00Z", "items": []}}

        class Client:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, headers=None, content=None):
                test.sent.append((url, dict(headers or {}), json.loads(content)))
                return Resp()

        async def client_for(family, *a, **k):
            return "https://agapi.test", "agp_test_x"
        for p in (mock.patch("httpx.AsyncClient", Client), mock.patch.object(AR, "client_for", client_for)):
            p.start()
            self.addCleanup(p.stop)

    def test_every_level_she_can_ask_is_a_request_the_contract_accepts(self):
        asks = [{"level": "destination"}, {"level": "destination", "destination_key": "seed:scottsdale"},
                {"level": "hotel", "destination_key": "seed:scottsdale"}, {"level": "hotel", "destination_key": "seed:luxor", "hotel_id": "h1"}]
        for a in asks:
            self.assertTrue(run(RD.deltas(a))["ok"])
        self.assertEqual(len(self.sent), len(asks))
        for url, h, body in self.sent:
            self.assertTrue(url.endswith("/v1/offseason.deltas"), url)
            self.assertEqual(problems("offseason.deltas", body, h), [], (body, sorted(h)))

    def test_the_shape_that_broke_live_is_refused_by_the_same_check(self):
        was = {"Authorization": "Bearer x", "content-type": "application/json"}   # reader.py's headers before 426
        bad = problems("offseason.deltas", {"level": "destination"}, was)
        self.assertTrue(any("Idempotency-Key missing" in b for b in bad), bad)
        self.assertTrue(any(b.startswith("request:") for b in bad), bad)                  # no agapi version: request.schema requires it
        self.assertTrue(errors(schema_of(CRQ.entry("offseason.deltas")["input"]), {"level": "nowhere"}))


class EveryOperation(unittest.TestCase):
    def test_the_key_follows_the_entry_and_a_callers_key_is_kept(self):
        for op, e in CRQ.ENTRIES.items():
            h = CRQ.headers(op, {"Authorization": "Bearer x"})
            self.assertEqual("Idempotency-Key" in h, bool(e["idempotent"]), op)
            self.assertEqual(errors({"$ref": REQUEST}, CRQ.transport(op, {}, h)), [], op)
        kept = CRQ.headers("group.book", {"Idempotency-Key": "s334_mine_0000000000"})
        self.assertEqual(kept["Idempotency-Key"], "s334_mine_0000000000")

    def test_an_operation_the_contract_does_not_hold_is_never_sent(self):
        with mock.patch("httpx.AsyncClient", side_effect=AssertionError("sent")):
            env = run(AR.post("https://agapi.test", "k", "nothing.here", {}, {}, 1.0))
        self.assertEqual(env["error"]["code"], "unknown_operation")


class OneWayOut(unittest.TestCase):
    def test_no_other_code_posts_to_an_agapi_v1_path(self):
        from tests import vendored as VENDORED
        skip = VENDORED.files()
        hits = []
        for f in sorted(BACKEND.rglob("*.py")):
            if "tests" in f.relative_to(BACKEND).parts or f.resolve() in skip or "venv" in f.parts:
                continue
            for i, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if re.search(r"""f["'][^"']*\{[^}]*\}/v1/\{""", line) and "googleapis" not in line:
                    hits.append(f"{f.relative_to(BACKEND)}:{i}")
        self.assertEqual(hits, ["agapi/agapi_route.py:" + str(_post_line())], "an AgAPI request outside agapi_route.post")


def _post_line() -> int:
    src = (BACKEND / "agapi" / "agapi_route.py").read_text().splitlines()
    return next(i for i, l in enumerate(src, 1) if 'c.post(f"{url}/v1/{op}"' in l)


if __name__ == "__main__":
    unittest.main()
