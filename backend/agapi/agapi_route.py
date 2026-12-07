"""Sasha 244 · WHICH AgAPI, PER OPERATION FAMILY — live (agapi-live) or the sandbox (agapi-sandbox, test mode: Example Air, captured
messages, the fake inbox). One place decides; the fine-print and subscription modules ask it for every call.

    SASHA_AGAPI_ROUTE = "activities=live,entry=live,cards=live,subscriptions=live,money=live"   (production, Tyler's go, 11 Oct)

  · a family not named there keeps its old switch (SASHA_FINE_PRINT_VIA / SASHA_SUBSCRIPTIONS_VIA), whose default is the sandbox —
    so with nothing set, nothing changes. "all=sandbox" sends everything back to the sandbox in one line.
  · money.* is decided PER FLIGHT, not per family: a claim about TEST INVENTORY always goes to the sandbox, whatever the table says.
    Sasha's flights are Duffel TEST inventory by design (travel.token() refuses a live token) and they carry REAL airline codes
    ("UX 1153 · Air Europa"), so a flight in the person's own Sasha basket is test inventory — filing it on live would email a real
    airline about a flight that was never flown. Example Air (EX) and Duffel Airways (ZZ) are test carriers everywhere.
  · the end user, approvals and the sandbox's simulated yes all follow the target of the call they belong to (each AgAPI has its own
    end users and read-backs).

Sasha 249 · ONE ROUTE (EU 245 step 8): client_for(family, account, flight) → (url, key) is the ONLY place an AgAPI URL and key are
chosen. Fine print, subscriptions, the outcomes ledger, /s2's reads (via_agapi) and the venue engine (venue_truth) all ask it; the
five copied URL/key blocks are gone. Two families joined the table:
  · outcomes   the booking outcomes ledger. Its old switch SASHA_OUTCOMES_VIA is its legacy switch here (production: live), so
               nothing changes until the table names it.
  · s2_reads   /s2's AgAPI reads (SASHA_S2_VIA_AGAPI still says WHETHER /s2 asks AgAPI; this says WHICH one). Live by default, as
               via_agapi._url() always was; "all=…" never moves it (a sandbox's flights must never reach a real /s2 search) — only
               "s2_reads=sandbox" by name does."""
from __future__ import annotations

import contextvars
import logging
import os
import re
import uuid
from typing import Any, Dict, Optional, Tuple

log = logging.getLogger("agapi.route")

FAMILIES = ("activities", "entry", "cards", "subscriptions", "money", "venues")   # Sasha 248 · venues: the venue engine (dive.onboard → venue.profile)
FAMILIES = FAMILIES + ("outcomes",)             # Sasha 249 · the outcomes ledger joins the one table
PINNED = ("s2_reads", "group", "offseason")      # Sasha 419 · offseason: Julia reads LuxuryOffseason's measurements on agapi-live with Sasha's own key (DESIGN §3.1 b)
#                                                  Sasha 249 · /s2's AgAPI reads: live by default, moved only by its own name, never by "all"
#                                                  Sasha 334 · group: CR 163's group bookings are TEST only — the sandbox, by name only
ROUTED = FAMILIES + PINNED                       # every family the table can name
#: Sasha 249 · each family's old switch (its default is the sandbox), read only when the table doesn't name the family
_LEGACY = {"subscriptions": "SASHA_SUBSCRIPTIONS_VIA", "outcomes": "SASHA_OUTCOMES_VIA"}
_LEGACY_FIXED = {"s2_reads": "live", "group": "sandbox", "offseason": "live"}   # via_agapi had no switch: its _url() was always live · 334: group TEST
#: Sasha 249 · target → (URL variable, its default, key variable). The one copy of what was copied five times.
ENDPOINTS = {"live": ("SASHA_AGAPI_URL", "https://agapi-live-production.up.railway.app", "SASHA_AGAPI_KEY"),
             "sandbox": ("SASHA_AGAPI_TEST_URL", "https://agapi-sandbox-production.up.railway.app", "SASHA_AGAPI_TEST_KEY")}
TEST_AIRLINES = {"EX", "ZZ"}   # Example Air (AgAPI's test fixture) · Duffel Airways (Duffel's test carrier)
_TARGET: contextvars.ContextVar = contextvars.ContextVar("agapi_target", default=None)


def table() -> Dict[str, str]:
    out: Dict[str, str] = {}
    for part in os.getenv("SASHA_AGAPI_ROUTE", "").split(","):
        k, _, v = part.partition("=")
        k, v = k.strip().lower(), v.strip().lower()
        if v not in ("live", "sandbox"):
            continue
        if k == "all":
            out.update({f: v for f in FAMILIES})
        elif k in ROUTED:   # Sasha 249 · a pinned family by its own name
            out[k] = v
    return out


def _legacy(family: str) -> str:
    if family in _LEGACY_FIXED:   # Sasha 249
        return _LEGACY_FIXED[family]
    var = _LEGACY.get(family, "SASHA_FINE_PRINT_VIA")
    return "live" if os.getenv(var, "sandbox").strip().lower() == "live" else "sandbox"


def route(family: str) -> str:
    """live | sandbox for a family, from the table, else its old switch."""
    return table().get(family) or _legacy(family)


def current(family: str) -> str:
    """The target of the call in progress (set by `using`), else the family's route."""
    return _TARGET.get() or route(family)


class using:
    """with using("live"): … — every AgAPI call inside goes there."""

    def __init__(self, target: str):
        self.target, self.tok = target, None

    def __enter__(self):
        self.tok = _TARGET.set(self.target)
        return self.target

    def __exit__(self, *exc):
        _TARGET.reset(self.tok)
        return False


def _norm_number(airline: str, number: str) -> str:
    n = re.sub(r"\s+", "", str(number or "")).upper()
    return n[len(airline):] if airline and n.startswith(airline) else n


async def _in_their_basket(account: str, airline: str, number: str, date: str, booking_reference: str) -> bool:
    """The flight is one of THIS person's Sasha flights (Duffel test inventory): its booking reference, or its carrier + number (and day)."""
    try:
        from booking_signer import basket as BK
    except Exception:
        return False

    async def fn(conn):
        return await conn.fetch("select snapshot, booking_reference from trip_basket_items where account_id = $1 and kind = 'flight'",
                                uuid.UUID(account))
    try:
        rows = await BK._go(fn)
    except Exception as e:
        log.warning("[route] basket not read (treated as test inventory): %s", type(e).__name__)
        return True   # when in doubt, never file on live
    import json
    for r in rows or []:
        if booking_reference and (r["booking_reference"] or "").upper() == booking_reference.upper():
            return True
        s = r["snapshot"]
        try:
            while isinstance(s, str):
                s = json.loads(s)
        except Exception:
            continue
        flights = re.sub(r"\s+", "", str((s or {}).get("flights") or "")).upper()
        if airline and number and f"{airline}{number}" in flights.split(","):
            if not date or str((s or {}).get("departs") or "")[:10] == date[:10]:
                return True
    return False


async def money_target(account: str, flight: Optional[dict], booking_reference: Optional[str] = None) -> str:
    """A money-back claim's AgAPI: the sandbox for test inventory (Example Air / Duffel Airways, or a flight in their own Sasha
    basket), the money family's route for a real airline."""
    f = flight or {}
    airline = str(f.get("airline") or "").strip().upper()
    if airline in TEST_AIRLINES:
        return "sandbox"
    if route("money") == "sandbox":
        return "sandbox"
    number = _norm_number(airline, f.get("number") or "")
    if await _in_their_basket(account, airline, number, str(f.get("date") or ""), str(booking_reference or "")):
        return "sandbox"
    return "live"


def endpoint(target: str) -> Tuple[str, str]:
    """Sasha 249 · a target ("live" | "sandbox") → (its URL, its key). Never logged, never printed."""
    url_var, url_default, key_var = ENDPOINTS["live" if target == "live" else "sandbox"]
    return os.getenv(url_var, url_default).rstrip("/"), os.getenv(key_var, "").strip()


async def serves_contract(timeout: float = 10.0) -> Dict[str, Dict[str, Any]]:
    """Sasha 433 · DOES EVERY AgAPI HOST SASHA ROUTES TO SERVE THE VERSION THE PACKAGE SENDS? One read per host in ENDPOINTS (the one
    table of hosts), built and sent exactly as every call is (post → kanoe_contract.build_request). AgAPI judges AgAPI-Version FIRST,
    before the key and the operation (app.py, CR 238), so AgAPI's own answer proves it either way: `version_unsupported` (with the
    host's details.supported) is "no"; ok, or one of AgAPI's own error codes (KC.ERROR_CODES), is "yes". Anything else proves nothing:
    "unknown" (a timeout, unreachable, a proxy's JSON with no AgAPI code, post's own held "wait" that was never sent).
    Found 1 Dec: the sandbox ran 1.99.0 (≤1.2) while Sasha sent 1.3 — every test booking failed and the gate passed.
    → {target: {"serves": True|False|None, "sent": version, "why": code, "supported": [...]}}"""
    import kanoe_contract as KC
    out: Dict[str, Dict[str, Any]] = {}
    for target in ENDPOINTS:
        url, key = endpoint(target)
        env = await post(url, key, KC.OP.USAGE_GET, {}, timeout)
        ok = isinstance(env, dict) and env.get("ok") is True
        err = (env.get("error") or {}) if isinstance(env, dict) and not ok and isinstance(env.get("error"), dict) else {}
        code = err.get("code")
        held = isinstance(err.get("details"), dict) and err["details"].get("held") is True   # post's own "wait", never sent
        if code == KC.ERR.VERSION_UNSUPPORTED:
            serves = False
        elif ok or (code in KC.ERROR_CODES and not held):   # AgAPI's own answer, with one of AgAPI's own codes: it read the version
            serves = True
        else:   # a timeout, unreachable, a proxy's JSON, a request never sent: nothing is proved
            serves = None
        out[target] = {"serves": serves, "sent": KC.AGAPI_VERSION, "why": code or "ok",
                       "supported": list(((err.get("details") or {}) if isinstance(err.get("details"), dict) else {}).get("supported") or [])}
    return out


# Sasha 253 · THE PERSON'S MODE (test → the sandbox, every family): who a call is FOR, set once around it (`acting`) — the outcomes
# ledger sets it on every write, so a booking finished later by the server (a payment watcher, a webhook) is routed by the same rule
_ACCOUNT: contextvars.ContextVar = contextvars.ContextVar("agapi_account", default=None)


class acting:
    """with acting(account): … — every AgAPI call inside is for this person (their mode decides live or the sandbox)."""

    def __init__(self, account: Optional[str]):
        self.account, self.tok = account, None

    def __enter__(self):
        self.tok = _ACCOUNT.set(self.account)
        return self.account

    def __exit__(self, *exc):
        _ACCOUNT.reset(self.tok)
        return False


# Sasha 436 · AN ACT'S OWN RETRY KEY: the booking request's Idempotency-Key (agapi.booking_request), given by its ONE owner around its
# send — so a resend of the same request is the same key at AgAPI. Unset: the contract package gives the act a fresh key, as before.
_ACT_KEY: contextvars.ContextVar = contextvars.ContextVar("agapi_act_key", default=None)


class act_key:
    """with act_key(key): … — the act sent inside carries THIS Idempotency-Key (its request's, built once)."""

    def __init__(self, key: Optional[str]):
        self.key, self.tok = key, None

    def __enter__(self):
        self.tok = _ACT_KEY.set(self.key)
        return self.key

    def __exit__(self, *exc):
        _ACT_KEY.reset(self.tok)
        return False


# Sasha 287 · a run that is a TEST (a harness, a live proof) says so on every AgAPI call: `AgAPI-Lane: background` (CR 116 / CR 118c —
# AgAPI charges it to the background lane, never the people's). Unset: no header (a person's own call: their key's lane).
_LANE: contextvars.ContextVar = contextvars.ContextVar("agapi_lane", default=None)


class lane:
    """with lane("background"): … — every AgAPI call inside carries AgAPI-Lane: background."""

    def __init__(self, name: str):
        self.name, self.tok = name, None

    def __enter__(self):
        self.tok = _LANE.set(self.name)
        return self.name

    def __exit__(self, *exc):
        _LANE.reset(self.tok)
        return False


async def person_mode(account: Optional[str]) -> str:
    """Sasha 253 · "test" | "live" for a person — from THE ONE RECORD, AgAPI's person_access (agapi.person_access, read once a session).
    Sasha 338 (Tyler, 4 Nov: "every new person starts as NOT live until Tyler marks them live on /admin/access"): live ONLY when their
    row says live. No row (every new person, every guest, every suite guest) or an unreadable record → "test": the sandbox, payments TEST.
    No person at all → "live" (the family's route decides). The old second list — the guest's app_metadata.kanoe_test marker — is no longer
    read for this (a PATCH it was: two places deciding test vs live)."""
    if not account:
        return "live"
    from agapi import person_access as PA
    rec = await PA.get(account)
    return "live" if rec.get("source") in ("person_access", "installed") and rec.get("mode") == "live" else "test"


async def target_for(family: str, account: Optional[str] = None, flight: Optional[dict] = None,
                     booking_reference: Optional[str] = None) -> str:
    """Sasha 249 · live | sandbox for ONE call: the call in progress (`using`), else a TEST person → the sandbox (Sasha 253), else a
    money claim by its flight (money_target), else the family's route."""
    if _TARGET.get():
        return _TARGET.get()
    if await person_mode(account or _ACCOUNT.get()) == "test":   # Sasha 253 · the gate and every scratch guest never touch live
        return "sandbox"
    if family == "money" and flight is not None and account:
        return await money_target(account, flight, booking_reference)
    return route(family)


async def client_for(family: str, account: Optional[str] = None, flight: Optional[dict] = None,
                     booking_reference: Optional[str] = None) -> Tuple[str, str]:
    """Sasha 249 · ONE ROUTE: the (url, key) an AgAPI call of this family uses — the only place either is chosen (T12)."""
    return endpoint(await target_for(family, account, flight, booking_reference))


def failed_why(env: dict) -> str:
    """Sasha 261 (row 901) · what an AgAPI failure may say in a log: the exception CLASS AgAPI names in parentheses ("…couldn't be read
    (RuntimeError); nothing was kept") and its details' service / stop — never the message's other words (they can carry a merchant
    or a venue's text)."""
    e = (env or {}).get("error") or {}
    m = re.search(r"\(([A-Za-z_][A-Za-z0-9_.]{0,60})\)", str(e.get("message") or ""))
    d = e.get("details") if isinstance(e.get("details"), dict) else {}
    parts = ([f"cause {m.group(1)}"] if m else []) + [f"{k} {d[k]}" for k in ("service", "stop_reason") if isinstance(d.get(k), str)]
    return (" · " + ", ".join(parts)) if parts else ""


_WAIT: Dict[str, float] = {}   # Sasha 325 · AgAPI url|key fingerprint → until when AgAPI asked it to wait (its 429's Retry-After)


def _hold_key(url: str, key: str) -> str:
    import hashlib
    return url + "|" + hashlib.sha256((key or "").encode()).hexdigest()[:12]


async def post(url: str, key: str, op: str, body: dict, timeout: float, *, approval: Optional[str] = None,
               idempotency_key: Optional[str] = None, guest_token: Optional[str] = None) -> Dict:
    """Sasha 261 · THE ONE TRANSPORT every family's client sends through: AgAPI's envelope, or the transport's own (timeout /
    unreachable). An AgAPI outage (402/429, a timeout, unreachable) is noted once here — on the tool call in progress, and the
    founder told (agapi_health) — so every surface and family says it the same way.

    Sasha 427 · CR 238: the request is BUILT by the contract package (kanoe_contract.build_request) from the operation's own rules —
    its path, AgAPI-Version, AgAPI-Request-Id, an act's Idempotency-Key, the Approval header. A caller writes no header: it gives the
    facts only it has (the end user's `approval`, an act's own retry key `idempotency_key`, the guest's token) and the package says how
    they travel. An operation the package can't build (not in the contract, or not built yet) is never sent. An act with no Approval IS
    sent (contract 1.145.0, P183): AgAPI's one gate answers it approval_required with its read-back — never judged here."""
    import time
    import httpx
    from agapi import agapi_health as AH
    t0, status, version = time.perf_counter(), None, None
    import kanoe_contract as KC
    try:
        req = KC.build_request(op, body, idempotency_key=idempotency_key or _ACT_KEY.get(), approval_id=approval)   # Sasha 436
    except ValueError as e:   # the package refused to build it: nothing is sent, and the caller hears the contract's own code
        return {"ok": False, "error": {"code": "unknown_operation", "message": f"{e}; not sent"}}
    headers = {"Authorization": f"Bearer {key}", **req["headers"]}
    if _LANE.get():   # Sasha 287 · a test run's lane, said on every call
        headers["AgAPI-Lane"] = _LANE.get()
    if guest_token:   # Sasha's own guest token (via_agapi), carried beside the contract's headers
        headers["X-Sasha-Guest-Token"] = guest_token
    held = _WAIT.get(_hold_key(url, key), 0) - time.time()
    if held > 0:   # Sasha 325 · AgAPI said "slow down" (429, Retry-After): nothing is sent to that key until it has passed — AgAPI's own
        # client contract ("wait retry_after_s, then retry"), never a limit of Sasha's. A refused call counts toward AgAPI's minute too:
        # asking again at once is what kept the 2 Nov flood going.
        return {"ok": False, "error": {"code": "rate_limited", "message": "AgAPI asked Sasha to wait; not sent", "details": {"retry_after_s": int(held) + 1, "held": True}}}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout)) as c:
            r = await c.post(url.rstrip("/") + req["path"], headers=headers, content=req["body"].encode("utf-8"))
        status = r.status_code
        try:   # Sasha 275 · which AgAPI served it, when it says — read apart, so it can never change the answer
            hv = getattr(r, "headers", None) or {}
            version = hv.get("agapi-version") or hv.get("x-agapi-version")
        except Exception:
            version = None
        try:
            env = r.json()
        except Exception:   # not AgAPI's envelope (a proxy's error page): AgAPI didn't answer
            env = {"ok": False, "error": {"code": "unreachable", "message": f"HTTP {r.status_code}"}}
        if isinstance(env, dict) and env.get("ok") is False and isinstance(env.get("error"), dict):
            try:   # P262 · AgAPI's Retry-After travels in its header only: carried onto the refusal, AgAPI's own figure (never Sasha's)
                ra = (getattr(r, "headers", None) or {}).get("retry-after")
                if ra not in (None, ""):
                    env["error"]["details"] = {**(env["error"].get("details") or {}), "retry_after_s": float(ra)}
            except (TypeError, ValueError, AttributeError):
                pass
        if status == 429:   # Sasha 325 · hold that key for AgAPI's Retry-After (30 s when it gives none)
            try:
                wait = float((getattr(r, "headers", None) or {}).get("retry-after") or 30)
            except (TypeError, ValueError):
                wait = 30.0
            _WAIT[_hold_key(url, key)] = time.time() + min(max(wait, 1.0), 120.0)
    except httpx.TimeoutException as e:
        env = {"ok": False, "error": {"code": "timeout", "message": type(e).__name__}}
    except Exception as e:
        env = {"ok": False, "error": {"code": "unreachable", "message": type(e).__name__}}
    if isinstance(env, dict) and not env.get("ok"):   # row 901: AgAPI's 502 carried its cause and nothing kept it — one line, no contents
        log.warning("[agapi] %s → HTTP %s %s in %d ms%s", op, status, (env.get("error") or {}).get("code"), (time.perf_counter() - t0) * 1000,
                    failed_why(env))
    kind = AH.kind_of(env)
    if kind:
        await AH.note(kind, op, url, key, code=(env.get("error") or {}).get("code"))
    from agapi import measure as MS   # Sasha 275 · S1 measure — observation only (an act's events, as Sasha received them)
    MS.agapi_op(op, body, env, int((time.perf_counter() - t0) * 1000), url, version)
    return env


def key_name(target: str) -> str:
    """Sasha 249 · the key's variable NAME, for a 'not configured' line (never its value)."""
    return ENDPOINTS["live" if target == "live" else "sandbox"][2]


def ctx_mode() -> str:
    """Sasha 249 · the mode of sasha.turn's agapi.v0 Ctx. v0 runs Sasha's OWN engine on Duffel TEST inventory only (travel.token()
    refuses a live token; v0.call refuses any other mode), whatever AgAPI a family is routed to — so it is "test" for every family.
    It is said here so the route is the one place that decides it; any other value would stop every v0 tool (bookings, payments)."""
    return "test"


__all__ = ["acting", "lane", "person_mode", "FAMILIES", "PINNED", "ROUTED", "TEST_AIRLINES", "table", "route", "current", "using", "money_target", "endpoint", "target_for", "client_for",
           "post", "key_name", "ctx_mode"]
