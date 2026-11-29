"""Sasha 426 · EVERY AgAPI REQUEST CARRIES WHAT THE PUBLISHED CONTRACT SAYS IT NEEDS — read from the contract, never written by a caller.

THE ONE TRUTH: AgAPI's spec, vendored byte-identical at Sasha's pinned release (kanoe_contract/spec — every file the package's own
AGAPI_MANIFEST.json sources_sha256 lists, checked by those sums in tests/test_s426_contract_requests.py). An operation's entry says
whether it is idempotent; spec/v1 says the contract version; request.schema.json says the request is agapi · operation · request_id ·
idempotency_key · input, carried over HTTP as AgAPI-Version · AgAPI-Request-Id · Idempotency-Key (spec/v1 01-core §1.1).

Before 426 each caller wrote its own headers. Julia's reader (products/luxury/reader.py) wrote none, so every offseason.deltas read
got 400 idempotency_key_required on live (29 Nov) — the op is idempotent in the spec. agapi_route.post — the ONE transport every
AgAPI request goes through — now sends `headers(op, given)`: what the caller gave, plus whatever the operation's entry requires and
the caller left out. A caller's own Idempotency-Key is kept (group.book's is its retry key); an operation the vendored contract does
not hold is refused before anything is sent (`entry` → None)."""
from __future__ import annotations

import json
import pathlib
import secrets
from typing import Dict, Mapping, Optional

SPEC = pathlib.Path(__file__).resolve().parents[1] / "kanoe_contract" / "spec"
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"   # the alphabet of the contract's request_id (common.schema.json $defs.request_id)


def _load():
    v1 = json.loads((SPEC / "v1" / "operations.json").read_text(encoding="utf-8"))
    ext = json.loads((SPEC / "ext" / "operations.ext.json").read_text(encoding="utf-8"))
    return {o["operation"]: o for o in list(v1["operations"]) + list(ext["add"])}, str(v1["version"])


ENTRIES, VERSION = _load()


def entry(op: str) -> Optional[dict]:
    """The operation's published entry, or None when the vendored contract doesn't hold it."""
    return ENTRIES.get(op)


def _token(n: int) -> str:
    return "".join(_CROCKFORD[b & 31] for b in secrets.token_bytes(n))


def headers(op: str, given: Mapping[str, str]) -> Dict[str, str]:
    """The caller's headers plus what the contract requires and the caller left out (never replacing one the caller set)."""
    e = entry(op)
    if e is None:
        raise KeyError(op)
    out = dict(given)
    have = {k.lower() for k in out}
    if "agapi-version" not in have:
        out["AgAPI-Version"] = VERSION
    if "agapi-request-id" not in have:
        out["AgAPI-Request-Id"] = "req_" + _token(26)
    if e.get("idempotent") and "idempotency-key" not in have:
        out["Idempotency-Key"] = "s2_" + _token(26)   # a new key per action (common.schema.json $defs.idempotency_key)
    return out


def transport(op: str, body: Mapping, sent: Mapping[str, str]) -> dict:
    """The request as sent, in the contract's transport-neutral form (request.schema.json) — what the contract test validates."""
    h = {k.lower(): v for k, v in sent.items()}
    out = {"agapi": h.get("agapi-version"), "operation": op, "input": dict(body)}
    for field, name in (("request_id", "agapi-request-id"), ("idempotency_key", "idempotency-key"), ("approval_id", "agapi-approval-id")):
        if name in h:
            out[field] = h[name]
    return out
