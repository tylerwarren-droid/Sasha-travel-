"""Sasha 420 · AgAPI's trips.open_guest, Sasha's half: POST /api/booking/trips/open-guest finds or opens THE trip T for a booking item
(and its person), signed by AgAPI, idempotent by item_ref, no booking logic. Placeholders only — no real name, address or number.

    cd backend && python -m unittest tests.test_s420_open_guest -v
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import time
import unittest
import uuid
from unittest import mock

from booking_signer import guest_whatsapp as GW, open_guest as OG, ops, sign_up as SU, test_identity as TI, trip_record as TR

ITEM = "lst_01JZ0000000000000000000000"
ITEM2 = "lst_01JZ0000000000000000000001"
GUEST, DOOR, OTHER = TI.email("s420-guest"), TI.email("s420-door"), TI.email("s420-other")
SITE = {"given_name": "Test", "family_name": "Guest", "email": GUEST, "phone": TI.number(42), "item_ref": ITEM}


class _Conn:
    """trips + auth.users, in memory — the queries open_guest, sign_up.person and trip_record.open_for_item make."""
    def __init__(self, db):
        self.db = db

    def transaction(self):
        db = self.db

        class _T:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False
        db["tx"] += 1
        return _T()

    async def execute(self, sql, *a):
        assert "pg_advisory_xact_lock" in sql
        self.db["locks"].append(a[0])

    async def fetchval(self, sql, *a):
        if "from auth.users where id" in sql:
            return a[0] if str(a[0]) in self.db["users"].values() else None
        if "from auth.users where lower(email)" in sql:
            return self.db["users"].get(a[0].lower())
        if sql.startswith("insert into trips"):
            tid = uuid.uuid4()
            self.db["trips"].append({"id": tid, "owner_id": a[0], "title": a[1], "destinations": a[2], "travelers": a[3]})
            return tid
        raise AssertionError(sql)

    async def fetchrow(self, sql, *a):
        if "from auth.users u left join lateral" in sql:   # P164 · a door's person: email + the account holder's saved name
            email = next((e for e, i in self.db["users"].items() if i == str(a[0])), None)
            if email is None:
                return None
            h = self.db["holders"].get(str(a[0])) or {}
            return {"email": email, "given_name": h.get("given_name"), "family_name": h.get("family_name")}
        if sql.startswith("select travelers from trips where id = $1"):   # P154 · the guest read — a read, nothing else
            self.db["reads"] += 1
            return next(({"travelers": t["travelers"]} for t in self.db["trips"] if t["id"] == a[0]), None)
        assert "destinations->>'kanoe' = $1 and destinations->'items' ? $2" in sql
        for t in self.db["trips"]:
            d = t["destinations"]
            if d.get("kanoe") == a[0] and a[1] in (d.get("items") or []):
                return t
        return None


class OpenGuest(unittest.TestCase):
    def setUp(self):
        self.db = {"users": {}, "trips": [], "locks": [], "tx": 0, "reads": 0, "holders": {}}
        self.wa = GW.MemoryGuestStore()
        self.admin = []

        async def run(fn):
            return await fn(_Conn(self.db))

        async def admin(method, path, body):
            self.admin.append((method, path))
            e = body["email"]
            if e in self.db["users"]:
                return 422, {"msg": "A user with this email address has already been registered"}
            self.db["users"][e] = str(uuid.uuid4())
            return 201, {"id": self.db["users"][e]}
        for p in (mock.patch.object(GW, "STORE", self.wa), mock.patch.object(OG, "STORE_RUN", run), mock.patch.object(SU, "STORE_RUN", run), mock.patch.object(ops, "ADMIN", admin)):
            p.start()
            self.addCleanup(p.stop)

    def door_person(self, name=True, number=True):
        """A Sasha user as a door holds them: an account, its holder row, its verified WhatsApp link (each optional)."""
        acct = str(uuid.uuid4())
        self.db["users"][DOOR] = acct
        if name:
            self.db["holders"][acct] = {"given_name": "Test", "family_name": "Door"}
        if number:
            self.wa.channels["k"] = {"account_id": acct, "number_e164": TI.number(43)}
        return acct

    def call(self, body):
        r = asyncio.run(OG.open_guest(body))
        return (r.status_code, json.loads(r.body)) if hasattr(r, "status_code") else (200, r)

    def test_the_site_form_opens_a_person_and_their_T(self):
        s, r = self.call(dict(SITE))
        self.assertEqual(s, 200)
        acct = self.db["users"][GUEST]
        self.assertEqual(r, {"ok": True, "trip_ref": f"trip:{self.db['trips'][0]['id']}", "person": f"sasha:{acct}", "opened": True})
        t = self.db["trips"][0]
        self.assertEqual(str(t["owner_id"]), acct)
        self.assertEqual(t["destinations"], {"kanoe": TR.GUEST, "items": [ITEM], "opened_by": "site_form"})
        self.assertEqual(t["travelers"], [{k: SITE[k] for k in ("given_name", "family_name", "email", "phone")}])   # on THIS T only
        self.assertNotIn("plan", t["destinations"])   # Q14: no reader of trips lists it until AgAPI's manage proof

    def test_the_same_item_again_is_the_same_T(self):
        _, a = self.call(dict(SITE))
        _, b = self.call(dict(SITE))
        self.assertEqual(a["trip_ref"], b["trip_ref"])
        self.assertEqual((a["opened"], b["opened"]), (True, False))
        self.assertEqual(len(self.db["trips"]), 1)
        self.assertEqual(self.db["locks"], ["trips.open_guest:" + ITEM] * 2)   # under the item's lock, every time

    def test_an_address_that_already_has_an_account_is_that_person(self):
        self.db["users"][GUEST] = existing = str(uuid.uuid4())
        _, r = self.call({**SITE, "email": GUEST.upper()})
        self.assertEqual(r["person"], f"sasha:{existing}")   # Q14: one person, one record — never a second account

    def test_the_door_form_writes_the_accounts_details_once_onto_T(self):
        acct = self.door_person()
        s, r = self.call({"person": f"sasha:{acct}", "item_ref": ITEM2})
        self.assertEqual((s, r["person"], r["opened"]), (200, f"sasha:{acct}", True))
        self.assertEqual(self.db["trips"][0]["destinations"]["opened_by"], "door")
        self.assertEqual(self.db["trips"][0]["travelers"],   # P164 (a): the same field a site guest's go on
                         [{"given_name": "Test", "family_name": "Door", "email": DOOR, "phone": TI.number(43)}])
        self.assertEqual(self.admin, [])   # no person is opened by the door's form

    def test_a_door_person_missing_a_detail_is_refused_and_nothing_opened(self):
        for kw, missing in (({"name": False}, ["given_name", "family_name"]), ({"number": False}, ["phone"]),
                            ({"name": False, "number": False}, ["given_name", "family_name", "phone"])):
            self.db["holders"].clear(); self.wa.channels.clear()
            acct = self.door_person(**kw)
            s, r = self.call({"person": f"sasha:{acct}", "item_ref": ITEM2})
            self.assertEqual((s, r["rule"], r["missing"]), (409, "details_not_given", missing), kw)
        self.assertEqual(self.db["trips"], [])

    def test_a_door_whose_channel_store_is_unknown_opens_nothing(self):
        acct = self.door_person()
        with mock.patch.object(GW, "STORE", None):
            s, r = self.call({"person": f"sasha:{acct}", "item_ref": ITEM2})
        self.assertEqual((s, r["rule"]), (503, "store_down"))   # unknown is never "missing"
        self.assertEqual(self.db["trips"], [])

    def test_the_door_form_for_nobody_opens_nothing(self):
        s, r = self.call({"person": f"sasha:{uuid.uuid4()}", "item_ref": ITEM})
        self.assertEqual((s, r["rule"]), (404, "no_such_person"))
        self.assertEqual(self.db["trips"], [])

    def test_an_item_on_someone_elses_T_is_refused(self):
        self.call(dict(SITE))
        other = self.door_person()   # a complete door person, so the item is what refuses
        s, r = self.call({"person": f"sasha:{other}", "item_ref": ITEM})
        self.assertEqual((s, r["rule"]), (409, "item_taken"))
        self.assertEqual(len(self.db["trips"]), 1)

    def test_a_bad_body_opens_nothing(self):
        for body in ({**SITE, "item_ref": "nope"}, {**SITE, "email": "not-an-address"}, {**SITE, "phone": ""},
                     {**SITE, "born_on": "2000-01-01"}, {"person": "usr_X", "item_ref": ITEM}, {"person": "sasha:x", "item_ref": ITEM, "x": 1}):
            s, r = self.call(body)
            self.assertEqual((s, r["rule"]), (422, "invalid_input"), body)
        self.assertEqual((self.db["trips"], self.admin), ([], []))

    def test_a_store_that_does_not_answer_is_503_never_a_trip_ref(self):
        async def down(fn):
            raise ConnectionError("down")
        with mock.patch.object(OG, "STORE_RUN", down):
            s, r = self.call({"person": f"sasha:{uuid.uuid4()}", "item_ref": ITEM})
        self.assertEqual((s, r["rule"]), (503, "store_down"))
        self.assertNotIn("trip_ref", r)


class TheGuestRead(OpenGuest):
    """P154 · POST /api/booking/trips/guest {trip_ref} — the one read of a trip's guest, for any trip, read-only."""

    def read(self, body):
        r = asyncio.run(OG.guest(body))
        return (r.status_code, json.loads(r.body)) if hasattr(r, "status_code") else (200, r)

    def test_a_site_guest_is_read_back_exactly_as_given(self):
        _, opened = self.call(dict(SITE))
        trips_before = [dict(t) for t in self.db["trips"]]
        s, r = self.read({"trip_ref": opened["trip_ref"]})
        self.assertEqual(s, 200)
        self.assertEqual(r, {"ok": True, "trip_ref": opened["trip_ref"], **{k: SITE[k] for k in TR.GUEST_FIELDS}})
        self.assertEqual(self.db["trips"], trips_before)   # read-only: nothing written
        self.assertEqual((self.db["tx"], len(self.db["locks"])), (1, 1))   # only the open's own transaction and lock

    def test_twice_is_the_same_answer_for_the_press_to_compare(self):
        _, opened = self.call(dict(SITE))
        self.assertEqual(self.read({"trip_ref": opened["trip_ref"]}), self.read({"trip_ref": opened["trip_ref"]}))

    def test_an_unknown_trip_is_404(self):
        s, r = self.read({"trip_ref": f"trip:{uuid.uuid4()}"})
        self.assertEqual((s, r["rule"]), (404, "unknown_trip"))

    def test_a_door_trip_is_read_by_the_same_one_rule(self):
        acct = self.door_person()
        _, opened = self.call({"person": f"sasha:{acct}", "item_ref": ITEM2})
        self.db["holders"].clear(); self.wa.channels.clear()   # the account is never read at booking time: T holds them
        s, r = self.read({"trip_ref": opened["trip_ref"]})
        self.assertEqual((s, r), (200, {"ok": True, "trip_ref": opened["trip_ref"], "given_name": "Test", "family_name": "Door",
                                        "email": DOOR, "phone": TI.number(43)}))

    def test_a_trip_without_a_complete_guest_says_which_fields_never_guesses(self):
        tid = uuid.uuid4()
        self.db["trips"].append({"id": tid, "owner_id": uuid.uuid4(), "title": "Your stay", "destinations": {}, "travelers": []})
        s, r = self.read({"trip_ref": f"trip:{tid}"})
        self.assertEqual((s, r["rule"], r["missing"]), (409, "details_not_given", list(TR.GUEST_FIELDS)))
        self.assertNotIn("given_name", r)

    def test_a_bad_body_is_422(self):
        for body in ({}, {"trip_ref": "nope"}, {"trip_ref": f"trip:{uuid.uuid4()}", "x": 1}, {"trip_id": str(uuid.uuid4())}):
            self.assertEqual(self.read(body)[0], 422, body)
        self.assertEqual(self.db["reads"], 0)


class SignedThroughTheRealMount(unittest.TestCase):
    """The route on the real app (/api/booking/*): past the booking key (gate.EXEMPT), and only with AgAPI's signature."""

    def post(self, raw, sig=None):
        return self.post_to("/api/booking/trips/open-guest", raw, sig)

    def post_to(self, path, raw, sig=None):
        asyncio.set_event_loop(asyncio.new_event_loop())   # app.main's imports make an asyncio.Lock (3.9 needs a loop)
        from fastapi.testclient import TestClient
        from app.main import app
        h = {"content-type": "application/json", **({"X-Kanoe-Invite-Signature": sig} if sig else {})}
        return TestClient(app).post(path, content=raw, headers=h)

    def sign(self, secret, raw):
        t, n = str(int(time.time())), secrets.token_hex(12)
        return f"t={t},n={n},v1=" + hmac.new(secret.encode(), f"{t}.{n}.{raw}".encode(), hashlib.sha256).hexdigest()

    def test_unsigned_is_refused_and_signed_reaches_it(self):
        raw = json.dumps({"item_ref": "nope"})
        with mock.patch.dict(os.environ, {"SASHA_AGAPI_INVITE_SECRET": "s3cret-for-tests"}):
            r = self.post(raw)
            self.assertEqual((r.status_code, r.json()["rule"]), (401, "unsigned"))
            r = self.post(raw, self.sign("wrong", raw))
            self.assertEqual((r.status_code, r.json()["rule"]), (401, "unsigned"))
            sig = self.sign("s3cret-for-tests", raw)
            r = self.post(raw, sig)
            self.assertEqual((r.status_code, r.json()["rule"]), (422, "invalid_input"))   # through the door, to the body check
            self.assertEqual(self.post(raw, sig).status_code, 401)   # the same nonce twice: refused

    def test_the_guest_read_is_signed_the_same_way(self):
        raw = json.dumps({"trip_ref": "nope"})
        with mock.patch.dict(os.environ, {"SASHA_AGAPI_INVITE_SECRET": "s3cret-for-tests"}):
            self.assertEqual(self.post_to("/api/booking/trips/guest", raw).status_code, 401)
            r = self.post_to("/api/booking/trips/guest", raw, self.sign("s3cret-for-tests", raw))
            self.assertEqual((r.status_code, r.json()["rule"]), (422, "invalid_input"))

    def test_no_secret_on_the_server_refuses_everything(self):
        raw = json.dumps({"item_ref": ITEM})
        with mock.patch.dict(os.environ, {"SASHA_AGAPI_INVITE_SECRET": ""}):
            self.assertEqual(self.post(raw, self.sign("", raw)).status_code, 401)
