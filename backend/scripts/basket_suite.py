"""Sasha 198 · THE BASKET SUITE — part of the deploy gate (scripts/gate.py). Grows with each step R2–R10.

R2 holds the store itself (booking_signer/basket.py) on a scratch guest's scratch trip, in the real database, cleaned up after:
suggested → chosen (one per slice) → the total → held with the payment → Pacioli's booked line and event ledger; another account
can neither read nor choose; the ✕ removes one row. Conversation cases (web, avatar) join at R5/R6.
"""
from __future__ import annotations
import sasha_clock as _CLOCK  # Sasha 431 · the one clock

import asyncio
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.flight_suite import RESULTS, ok  # noqa: E402 — one result list for the whole gate


def _flight(owner: str, n: str, amount: float, slice_key: str) -> dict:
    return {"provider": "duffel", "provider_ref": "off_suite_" + uuid.uuid4().hex[:10], "slice_key": slice_key, "day": "2026-11-12",
            "party": 2, "price_amount": amount, "price_currency": "EUR", "price_source": "quoted",
            "snapshot": {"owner": owner, "flights": n, "from": "MAD", "to": "HAN"}}



async def _a_real_mobile(account: str, n: int = 1) -> None:
    """Sasha 363 · a scratch traveller with a mobile an airline accepts (the booking path asks for one before any hold); never texted."""
    from booking_signer import guest_whatsapp as _GW
    _s, cj = await _GW.api(account, "GET", "/api/booking/contact")
    c = (cj or {}).get("consent") or {}
    await _GW.api(account, "PUT", "/api/booking/contact", {"name": "Gate Traveller", "mobile": __import__("booking_signer.test_identity", fromlist=["number"]).number(n),   # Sasha 386 · the ONE test source
                                                           "consent_version": c.get("version"), "consent_sha256": c.get("sha256")})

async def store_cases(a: str, other: str, trip: str) -> None:
    from booking_signer import basket as BK
    sk = "MAD-HAN 2026-11-12"
    fl = await BK.suggest(a, trip, "flight", [_flight("Iberia", "IB123", 900, sk), _flight("British Airways", "BA45", 950, sk),
                                              _flight("Duffel Airways", "ZZ1", 700, sk)], slice_key=sk)
    st = await BK.suggest(a, trip, "stay", [{"provider": "test_hotel", "day": "2026-11-12", "party": 2, "price_amount": 360,
                                             "price_currency": "EUR", "price_source": "placeholder", "snapshot": {"name": "Metropole Hanoi"}},
                                            {"provider": "test_hotel", "day": "2026-11-15", "party": 2, "price_amount": 240,
                                             "price_currency": "EUR", "price_source": "placeholder", "snapshot": {"name": "Hoi An Riverside"}}])
    rows = await BK.items(a, trip)
    ok("BASKET 1 (Magellan): 3 flights + 2 stays suggested, nothing chosen", len(rows) == 5 and not [r for r in rows if r["state"] != "suggested"],
       f"{len(rows)} rows")
    await BK.choose(a, fl[0])
    await BK.choose(a, fl[1])
    ch = [r for r in await BK.items(a, trip) if r["state"] == "chosen"]
    ok("BASKET 2 (Austen): the Iberia pick, then “actually the BA one” → exactly one chosen, BA",
       len(ch) == 1 and ch[0]["snapshot"]["owner"] == "British Airways", str([c["snapshot"]["owner"] for c in ch]))
    t = BK.total(await BK.items(a, trip))
    ok("BASKET 3: ONE total = the chosen flight + the kept stays, sources said", t["amount"] == 950 + 360 + 240 and t["currency"] == "EUR"
       and t["sources"] == ["placeholder", "quoted"], str(t))
    try:
        await BK.choose(other, fl[2])
        stolen = True
    except BK.BasketError:
        stolen = False
    ok("BASKET 4: another account can neither read nor choose this trip's items", not stolen and await BK.items(other, trip) == [])
    # a "restart": nothing in memory — a fresh read from the rows is the whole truth
    import importlib
    importlib.reload(BK)
    again = await BK.items(a, trip)
    ok("BASKET 5: after a restart the basket is the same (persisted, never in memory)",
       sorted((r["id"], r["state"]) for r in again) == sorted((r["id"], r["state"]) for r in await BK.items(a, trip)) and len(again) == 5)
    removed = await BK.remove(a, st[1])
    ok("BASKET 6: the ✕ removes exactly one row", removed and len(await BK.items(a, trip)) == 4)
    sid = "cs_suite_" + uuid.uuid4().hex[:12]
    held = await BK.hold(a, trip, sid)
    ok("BASKET 7 (Austen): the yes holds the chosen flight + the kept stay, with the payment session in the rows",
       len(held) == 2 and {r["kind"] for r in held} == {"flight", "stay"} and len(await BK.by_session(sid)) == 2)
    f = next(r for r in held if r["kind"] == "flight")
    b = await BK.booked(a, f["id"], booking_reference="SUITE1", order_id="ord_suite")
    ok("BASKET 8 (Pacioli): booked → its status line written from the record",
       b["state"] == "booked" and b["status_line"].startswith("✈️ British Airways BA45 MAD→HAN") and "ref SUITE1 (TEST)" in b["status_line"],
       b["status_line"])
    eid = "evt_suite_" + uuid.uuid4().hex[:10]
    first = await BK.event("suite", eid, "order.created", {"id": eid}, verified=True, item_id=f["id"])
    second = await BK.event("suite", eid, "order.created", {"id": eid}, verified=True, item_id=f["id"])
    ok("BASKET 9 (Pacioli): a provider event is recorded once (a redelivery is not a second)", first and not second)
    s2 = next(r for r in held if r["kind"] == "stay")
    x = await BK.failed(a, s2["id"], "the hotel refused (suite)")
    ok("BASKET 10 (Pacioli): a refused item says NOT booked, with why", x["state"] == "failed" and "NOT booked: the hotel refused" in x["status_line"],
       x["status_line"])


async def view_cases(a: str) -> None:
    """R3 · the plan's hotels become suggested stays; every surface's view shows each stay in its state; a revision keeps a chosen
    stay and never suggests it twice."""
    from booking_signer import basket as BK, plan_store as PS
    days = [{"day": 1, "city": "Hanoi", "hotel": {"name": "Sofitel Legend Metropole Hanoi", "price_from": 300}, "activities": []},
            {"day": 2, "city": "Hanoi", "hotel": None, "activities": []},
            {"day": 3, "city": "Hoi An", "hotel": {"name": "Anantara Hoi An", "price_from": 200}, "activities": []},
            {"day": 4, "city": "Hoi An", "hotel": None, "activities": []}]
    BK.ON = True
    try:
        trip = await PS.save(a, {"title": "Basket view suite", "days": days, "party": 2}, "from 12 November 2026 for 2", _CLOCK.now(timezone.utc))
        st = [r for r in await BK.items(a, trip) if r["kind"] == "stay"]
        ok("BASKET R3-1 (Magellan): the plan's hotels → 2 suggested stays (2 nights Hanoi, 1 night Hoi An), priced as an ESTIMATE",
           [(r["snapshot"]["name"], r["snapshot"]["nights"], r["price_source"]) for r in st]
           == [("Sofitel Legend Metropole Hanoi", 2, "estimate"), ("Anantara Hoi An", 1, "estimate")], str([(r["snapshot"], r["price_amount"]) for r in st]))
        p = await PS.by_id(a, trip)
        v = await PS.view(a, p, [])
        ok("BASKET R3-2: the view (web, WhatsApp, voice) carries each night's stay in its state",
           [((d.get("stay") or {}).get("name"), (d.get("stay") or {}).get("words")) for d in v["days"]][:3]
           == [("Sofitel Legend Metropole Hanoi", "in your plan — not booked")] * 2 + [("Anantara Hoi An", "in your plan — not booked")],
           str([(d.get("date"), d.get("stay")) for d in v["days"]]))
        await BK.choose(a, st[0]["id"])
        t = "\n".join(PS.text(await PS.view(a, await PS.by_id(a, trip), [])))
        ok("BASKET R3-3: WhatsApp/voice text says the chosen stay as chosen, not booked", "🏨 Sofitel Legend Metropole Hanoi: chosen — not booked yet" in t, t[:200])
        await PS.save(a, {"title": "Basket view suite", "days": days, "party": 2}, "from 12 November 2026 for 2", _CLOCK.now(timezone.utc))
        st2 = [(r["snapshot"]["name"], r["state"]) for r in await BK.items(a, trip) if r["kind"] == "stay"]
        ok("BASKET R3-4: a revision keeps the chosen stay and never suggests it twice",
           sorted(st2) == [("Anantara Hoi An", "suggested"), ("Sofitel Legend Metropole Hanoi", "chosen")], str(st2))
    finally:
        BK.ON = None


async def flight_cases(a: str) -> None:
    """R4 · ONE Duffel client: the guided flow's flights come through the one transport, each option carries the one card shape,
    and the flights shown are the basket's suggestions for the trip (Magellan)."""
    import types as _ty
    from booking_signer import basket as BK, travel as T
    import booking_signer.account as ACC
    from app.services.conductor import conduct
    from app.services import duffel as D
    seen = []
    real_http = T.HTTP

    async def spy(method, path, body=None, params=None):
        seen.append(path.split("?")[0])
        return await real_http(method, path, body, params)
    T.HTTP = spy
    BK.ON = True
    sid = "basket-r4-" + uuid.uuid4().hex[:6]
    h = []
    try:
        say = await _web(a, sid)
        for m in ("plan me 6 days in Vietnam from 12 November for 2 of us", "Sounds good", "Alex", "food and culture", "from Madrid", "yes please"):
            _t, r = await say(m)
        card = next((b for b in r.get("bookings") or [] if b.get("trip_pick")), None)
        opts = (card or {}).get("options") or []
        ok("BASKET R4-1: one Duffel client — the conversation's search went through the one transport",
           "/air/offer_requests" in seen and D._request.__doc__ and "ONE DUFFEL CLIENT" in D._request.__doc__, str(seen[:6]))
        ok("BASKET R4-2: every option carries the ONE card shape (id, owner, flights, from/to, departs, amount)",
           bool(opts) and all((o.get("card") or {}).get("id") == o.get("provider_offer_id") and (o.get("card") or {}).get("flights") for o in opts),
           str([(o.get("name"), (o.get("card") or {}).get("flights")) for o in opts][:4]))
        from booking_signer import plan_store as PS
        p = await PS.latest(a)
        sk = {r["slice_key"] for r in await BK.items(a, p["trip_id"]) if r["id"] in {o.get("basket_item_id") for o in opts}} if p else set()
        fl = [r for r in await BK.items(a, p["trip_id"]) if r["kind"] == "flight" and r["slice_key"] in sk] if p else []   # this search's slice
        ok("BASKET R4-3 (Magellan): the flights shown are the trip's suggested flights, one row each, linked by id",
           {o.get("basket_item_id") for o in opts} <= {r["id"] for r in fl} and len(fl) - len(opts) <= 1   # + the proposal's chosen one
           and all(r["state"] in ("suggested", "chosen") and r["price_source"] == "quoted" for r in fl)
           and sum(1 for r in fl if r["state"] == "chosen") == 1, f"{len(fl)} rows, {len(opts)} options")
    finally:
        T.HTTP = real_http
        BK.ON = None


async def _web(a: str, sid: str):
    from app.services.conductor import conduct
    h = []

    async def say(m):
        nonlocal h
        r = await conduct(m, h, user_id=a, signed_in=True, session_id=sid)
        h = r.get("messages") or h
        if r.get("continue_turn"):   # Sasha 202 · as the web client does: the proposal asked for at once, never shown
            first = r.get("response") or ""
            r = await conduct("…", h, user_id=a, signed_in=True, session_id=sid)
            h = r.get("messages") or h
            return f"{first} {r.get('response') or ''}", r
        return r.get("response") or "", r
    return say


# Sasha 253 · item 5 — RETIRED: _whatsapp (wa_brain.web_turn as "WhatsApp's own brain path"). Every account's WhatsApp goes to the
# one brain (wa_agent.agent_turn → sasha.turn_with_quiver, surface "wa" = /s2's agent) — no WhatsApp message reaches web_turn, so
# this suite's WhatsApp channel no longer tested anything WhatsApp does; the web and the avatar channels below still hold R5/R6.


class _Hook:
    def __init__(self, body: bytes, sig: str):
        self._b, self.headers = body, {"x-duffel-signature": sig}

    async def body(self):
        return self._b


async def webhook_cases(a: str) -> None:
    """R8 · Duffel's signed webhooks → Pacioli: no secret → refused; a bad signature → refused, nothing recorded; a schedule
    change → the line says so and the guest is told; a cancellation → the row and its trip item cancelled, told; a redelivery
    is recorded once."""
    import hashlib as _h, hmac as _hm, json as _j
    from booking_signer import basket as BK, duffel_webhook as DW, plan_store as PS
    p = await PS.latest(a)
    fl = [r for r in await BK.items(a, p["trip_id"], ("booked",)) if r["kind"] == "flight" and r.get("order_id")] if p else []
    if not ok("BASKET R8: a booked flight with its Duffel order id to receive events", bool(fl)):
        return
    row, told = fl[0], []

    async def tell(acct, words):
        told.append((acct, words))
    DW.TELL = tell
    secret, old = "whsec_suite_" + uuid.uuid4().hex, os.environ.get("DUFFEL_WEBHOOK_SECRET")

    def signed(ev: dict, key: str = None):
        body = _j.dumps(ev).encode()
        t = str(int(time.time()))
        return _Hook(body, f"t={t},v1=" + _hm.new((key or secret).encode(), t.encode() + b"." + body, _h.sha256).hexdigest())
    ev = lambda typ, obj: {"id": "wev_suite_" + uuid.uuid4().hex[:12], "type": typ, "data": {"object": obj}, "live_mode": False}
    try:
        os.environ.pop("DUFFEL_WEBHOOK_SECRET", None)
        r0 = await DW.webhook(signed(ev("ping.triggered", {})))
        ok("BASKET R8: no DUFFEL_WEBHOOK_SECRET → 503, nothing read", getattr(r0, "status_code", 200) == 503)
        os.environ["DUFFEL_WEBHOOK_SECRET"] = secret
        bad = ev("order_cancellation.confirmed", {"order_id": row["order_id"]})
        r1 = await DW.webhook(signed(bad, key="whsec_wrong"))
        still = await BK.item(a, row["id"])
        ok("BASKET R8: a bad signature → 401; the booking untouched", getattr(r1, "status_code", 200) == 401 and still["state"] == "booked")
        r2 = await DW.webhook(signed(ev("order.airline_initiated_change_detected", {"id": row["order_id"]})))
        ch = await BK.item(a, row["id"])
        ok("BASKET R8: a schedule change → Pacioli's line says so; the guest told", r2.get("ok") and "airline changed the schedule" in ch["status_line"]
           and told and told[-1][0] == a, ch["status_line"])
        cx = ev("order_cancellation.confirmed", {"order_id": row["order_id"]})
        r3 = await DW.webhook(signed(cx))
        c = await BK.item(a, row["id"])

        async def ti(conn):
            return await conn.fetchval("select status from trip_items where id = $1", uuid.UUID(c["trip_item_id"])) if c.get("trip_item_id") else None
        ok("BASKET R8: a cancellation → the row and its trip item cancelled, the guest told", r3.get("ok") and c["state"] == "cancelled"
           and await BK._go(ti) == "cancelled" and "cancelled" in told[-1][1], f"{c['state']} · {told[-1][1][:80]}")
        r4 = await DW.webhook(signed(cx))
        ok("BASKET R8: the same event redelivered → recorded once", r4.get("done") == "already recorded", str(r4))
    finally:
        DW.TELL = None
        if old is None:
            os.environ.pop("DUFFEL_WEBHOOK_SECRET", None)
        else:
            os.environ["DUFFEL_WEBHOOK_SECRET"] = old


async def book_case(ch: str, a: str, say, chosen) -> None:
    """R6 · "book it" → ONE total from the basket (the chosen flight, re-checked at Duffel; an expired offer re-found and KEPT)
    → the read-back → one Stripe TEST checkout → the rows hold the session → paid → every item booked, Pacioli's lines."""
    from booking_signer import basket as BK, trip_book as TB, paid_watch as PW, test_deposit as TD, plan_store as PS
    from scripts.flight_suite import Req, _resp
    import booking_signer.account as ACC
    if not chosen:
        ok(f"BASKET R6 {ch}: a chosen flight to book", False)
        return
    if ch == "avatar":   # the offer expired between the pick and "book it": Sherlock finds the SAME flight again
        async def fn(conn):
            await conn.execute("update trip_basket_items set provider_ref = 'off_expired_suite' where id = $1", uuid.UUID(chosen["id"]))
        await BK._go(fn)
    from booking_signer import passengers as PX
    words, r = await say("Then book it.")   # Sasha 202 · live it fell through to the flight search
    ok(f"BASKET R7 {ch}: the first “book it” asks the travellers' details ONCE, before any total",
       PX.MARK in words and "€" not in words, words[:120])
    words, r = await say("Alex Smith, Mr, 12 March 1985")
    ok(f"BASKET R7 {ch}: one traveller of two → asks for the one missing (never books on placeholders)",
       PX.MARK in words and "1 more traveller" in words, words[:140])
    words, r = await say("Uh, Sam Smith, Ms, 2nd of May 1987")
    saved = await PX.saved(a)
    ok(f"BASKET R7 {ch}: both saved on the account, then the total", [(x["given_name"], x["family_name"], str(x["born_on"]), x["title"]) for x in saved]
       == [("Alex", "Smith", "1985-03-12", "mr"), ("Sam", "Smith", "1987-05-02", "ms")], str(saved)[:160])
    again, _ = await say("book it")
    ok(f"BASKET R7 {ch}: a second “book it” never asks again", PX.MARK not in again and "Shall I book it?" in again, again[:100])
    ok(f"BASKET R6 {ch}: “book it” → ONE total for the stays and flights, from the basket (EU's 9→ line)",
       re.fullmatch(r"Your total is €[\d.,]+ for the stays and flights\. Shall I book it\?", words.strip()) is not None, words[:150])
    real_acc = ACC.account_for
    ACC.account_for = lambda q: getattr(q, "_a", None) or real_acc(q)
    try:
        pr = _resp(await TB.prepare(Req(a, {"from": "Madrid"})))
        lines = (pr.get("read_back") or {}).get("lines") or []
        p = await PS.latest(a)
        fl = [x for x in await BK.items(a, p["trip_id"], ("chosen",)) if x["kind"] == "flight"]
        if ch == "avatar":
            ok("BASKET R6 avatar: the expired offer → the SAME flight re-found (new offer id), the choice kept",
               len(fl) == 1 and fl[0]["provider_ref"] != "off_expired_suite" and fl[0]["snapshot"].get("flights") == chosen["snapshot"].get("flights"),
               str([(x["provider_ref"][:14], x["snapshot"].get("flights")) for x in fl]))
        ok(f"BASKET R6 {ch}: the read-back names the stays and the Iberia flight, its total = the basket's",
           pr.get("ok") and any(l.startswith("🏨") for l in lines) and any("Iberia" in l for l in lines if l.startswith("✈️"))
           and abs(float(pr.get("eur") or 0) - BK.total(await BK.items(a, p["trip_id"]))["amount"]) < 0.01, str(lines[:3])[:160])
        q = _resp(await TB.pay(Req(a, {"read_back_sha256": pr["read_back"]["sha256"], "approval": {"how": "chat", "said": "yes"}})))
        held = await BK.by_session(q.get("session_id") or "-")
        ok(f"BASKET R6 {ch}: one Stripe TEST checkout; the rows hold its session (nothing in memory)",
           q.get("ok") and "checkout.stripe.com" in str(q.get("url")) and len(held) >= 2 and all(h["state"] == "pending_payment" for h in held)
           and not hasattr(TB, "_QUOTES"), f"{len(held)} held")
        real = TD.session_paid

        async def paid(_s):
            return {"amount": 1, "currency": "EUR", "payment": "pi_suite", "created": int(time.time())}
        TD.session_paid = paid   # the ONE simulated step: the person's Apple Pay tap
        try:
            res = await PW.settle(q["session_id"])
        finally:
            TD.session_paid = real
        rows = await BK.by_session(q["session_id"])
        try:
            from scripts import duffel_fake as DF
            fl_row = next((x for x in rows if x["kind"] == "flight"), {})
            last = DF._ORDERS.get(fl_row.get("order_id") or "", {})   # THIS booking's order (other watchers may order meanwhile)
            names = [(x.get("given_name"), x.get("family_name"), x.get("born_on"), x.get("title")) for x in last.get("passengers") or []]
            ok(f"BASKET R7 {ch}: the Duffel order carries the saved travellers, not placeholders",
               names == [("Alex", "Smith", "1985-03-12", "mr"), ("Sam", "Smith", "1987-05-02", "ms")], str(names))
        except ImportError:
            pass
        ok(f"BASKET R6 {ch}: paid → every item booked; the reply is Pacioli's lines word for word",
           (res or {}).get("status") == "booked" and rows and all(x["state"] == "booked" for x in rows)
           and all(x["status_line"] in (res or {}).get("say", "") for x in rows) and "✅ Booked — everything's in your itinerary." in (res or {}).get("say", ""),
           str((res or {}).get("say"))[:200])
    finally:
        ACC.account_for = real_acc


async def pick_cases(guests: dict) -> None:
    """R5 · on web and the avatar's words: the guided trip's pick is the BASKET's — one chosen flight, a re-pick swaps it."""
    from booking_signer import basket as BK, plan_store as PS
    BK.ON = True
    try:
        for ch, (a, first, second) in guests.items():
            sid = uuid.uuid4().hex[:12] + f"-r5-{ch}"   # unique within the first 16 characters (WhatsApp's session key keeps 16)
            say = await _web(a, sid)
            for m in ("plan me 5 days in Vietnam from 12 November for 2 of us", "Sounds good", "Sam", "food and culture"):
                await say(m)
            prop, _ = await say("from Madrid")
            from app.services import conductor as CD
            p0 = await PS.latest(a)
            rows0 = await BK.items(a, p0["trip_id"]) if p0 else []
            ch0 = [x for x in rows0 if x["kind"] == "flight" and x["state"] == "chosen"]
            m0 = re.search(r"about €([\d,]+)", prop)
            ok(f"BASKET 202 {ch}: “Let me put together a schedule…”, then the proposal — a flight already chosen, the total = the basket's",
               prop.startswith(CD.S202_PACE) and "with a flight that fits" in prop and len(ch0) == 1 and bool(m0)
               and abs(float(m0[1].replace(",", "")) - BK.total(rows0)["amount"]) <= 1, prop[:160])
            listed, rr = await say("yes please")
            listed += " ".join(o.get("name") or "" for b in ((rr or {}).get("bookings") or []) if b.get("trip_pick") for o in b.get("options") or [])
            ok(f"BASKET R5 {ch}: the flights listed to choose", "Iberia" in listed and "British Airways" in listed, listed[:160])
            r1, _ = await say(first)
            r2, _ = await say(second)
            p = await PS.latest(a)
            ch_rows = [r for r in await BK.items(a, p["trip_id"]) if r["kind"] == "flight" and r["state"] == "chosen"] if p else []
            ok(f"BASKET R5 {ch}: “{first}” then “{second}” → ONE chosen flight, Iberia, in the basket (Austen)",
               "I've swapped it in" in r1 and "I've swapped it in" in r2 and len(ch_rows) == 1 and ch_rows[0]["snapshot"].get("owner") == "Iberia",
               f"{r2[:70]} | {[c['snapshot'].get('owner') for c in ch_rows]}")
            ok(f"BASKET R5 {ch}: nothing written to the old plan.chosen_flight", not ((p or {}).get("plan") or {}).get("chosen_flight"))
            m2 = re.search(r"The total is now €([\d,]+)\.", r2)
            ok(f"BASKET 202 {ch}: the swap says the new total (= the basket's) — never a bare “Done”",
               bool(m2) and abs(float(m2[1].replace(",", "")) - BK.total(await BK.items(a, p["trip_id"]))["amount"]) <= 1, r2[:100])
            tq, _ = await say("No. What's the total price with the flight and the lodging?")
            ok(f"BASKET 202 {ch}: “No. What's the total…?” is answered with the total (live: it was ignored)",
               tq.startswith("The whole trip comes to about €"), tq[:100])
            await book_case(ch, a, say, ch_rows[0] if ch_rows else None)
    finally:
        BK.ON = None


async def main() -> int:
    from scripts import places_fake   # Sasha 213 · NO live Google Places from a suite (it costs money) — the founder's say-so only
    places_fake.install()
    if os.getenv("SASHA_FLIGHT_SUITE", "") == "skip":
        print("basket suite SKIPPED (SASHA_FLIGHT_SUITE=skip) — this deploy is not covered")
        return 0
    from booking_signer import routes  # noqa: F401 — the Postgres stores
    from booking_signer import guest_accounts as GA, ops, plan_store as PS
    t0, start = time.time(), len(RESULTS)
    guests = []
    try:
        for n in ("basket-suite", "basket-suite-other", "basket-suite-avatar"):
            g, why = await GA.create_guest(n)
            if not g:
                ok("basket suite: scratch guests", False, why)
                return 1
            guests.append(g["account_id"])
        a, other, av = guests
        for i, x in enumerate(guests):
            await _a_real_mobile(x, 3 + i)
        trip = await PS.save(a, {"title": "Basket suite", "days": [{"day": 1, "city": "Hanoi", "activities": []}]},
                             "12 November for 2", _CLOCK.now(timezone.utc))
        if not ok("basket suite: scratch trip", bool(trip)):
            return 1
        await store_cases(a, other, trip)
        await view_cases(a)
        await flight_cases(a)
        await pick_cases({"web": (other, "the British Airways one", "Actually, the Iberia flight please"),
                          "avatar": (av, "Okay. Give me the British Airways fight, please, Sasha.", "Uh, actually the Iberia one.")})
        await webhook_cases(other)
    except Exception as e:
        ok("the basket suite itself", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            run = PS._run()

            async def fn(conn):   # the suite's own events, and those of its guests' items (before the guests take the items)
                return await conn.execute("delete from basket_events where source = 'suite' or event_id like 'wev_suite_%' or item_id in "
                                          "(select id from trip_basket_items where account_id = any($1::uuid[]))",
                                          [uuid.UUID(g) for g in guests])
            print(f"suite events cleaned: {await run(fn)}")
        except Exception as e:
            print(f"suite events NOT cleaned: {type(e).__name__}: {e}")
        for g in guests:   # the trip, its basket rows and its passengers go with the guest (on delete cascade)
            try:
                s, _ = await ops.ADMIN("DELETE", f"/admin/users/{g}", {})
                print(f"scratch guest {g[:8]} deleted (HTTP {s})")
            except Exception as e:
                print(f"scratch guest {g[:8]} NOT deleted: {type(e).__name__}")
    mine = RESULTS[start:]
    failed = [n for n, p, _ in mine if not p]
    print(f"\nbasket suite: {len(mine) - len(failed)}/{len(mine)} passed in {time.time() - t0:.0f}s" + (f" — FAILED: {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
