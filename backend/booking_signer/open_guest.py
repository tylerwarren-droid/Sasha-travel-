"""Sasha 420 · AgAPI's trips.open_guest, SASHA'S HALF — the ONE endpoint AgAPI calls to find or open the trip T (and its person) for a
booking item. Server to server only; no booking logic (nothing is held, priced or sent here).

  POST /api/booking/trips/open-guest
    signed: X-Kanoe-Invite-Signature (ops.agapi_signed — AgAPI's ONE signed call to Sasha, SASHA_AGAPI_INVITE_SECRET)
    body, one of (AgAPI's trips_open_guest_in, the two proofs of §3.6.1):
      the SITE's form   {"given_name", "family_name", "email", "phone", "item_ref"}  — a guest who is not yet anyone
      the DOOR's form   {"person": "sasha:<account>", "item_ref"}                     — the person a door already holds; AgAPI has
                        checked Q79 (the message's WhatsApp number is a verified link on that person) BEFORE calling: the one source
    → 200 {"ok": true, "trip_ref": "trip:<T>", "person": "sasha:<account>", "opened": true|false}
         person is users.register's external_ref for that account: AgAPI's end_user is the one registered with it.
         opened false = this item already had its T (a retry, or the other door): the same T, never a second.
    DOOR form (P164, Tyler's ruling (a)): the four are read from the ACCOUNT once (account_guest) and written onto the T like a
    site guest's; 409 details_not_given {missing} when the account lacks any — nothing is opened, nothing guessed.
    refusals (nothing opened): 401 unsigned · 422 invalid_input · 404 no_such_person (door form) · 409 item_taken (the item is on
    another person's T) · 503 store_down (AgAPI then holds nothing — its own rule when Sasha does not answer)

  WHO: the site form's email → sign_up.person (THE one writer of a person by address; an address that already has an account is that
  person — KANOE Q14). Their details as given go on THIS T's travelers, never onto the account (a typed address proves nothing).
  T: trip_record.open_for_item (THE one writer of an item's T, one per item_ref, race-safe). Q14's "shown only after the manage link"
  is held there: the T is listed by no reader until one asks AgAPI's proof.
  Idempotent by the item_ref (a durable key, across deploys): the same call again answers the same T.

  P154 · POST /api/booking/trips/guest  {"trip_ref": "trip:<T>"}  (signed the same way; READ-ONLY)
    → 200 {"ok": true, "trip_ref", "given_name", "family_name", "email", "phone"} — trip_record.guest_of, THE one read, for any trip:
         the traveller as given for that trip, never the account's (AgAPI reads it at trip.hold, and again at the press to compare)
    refusals: 401 unsigned · 422 invalid_input · 404 unknown_trip · 409 details_not_given {missing: [field names]} (the trip holds no
    complete guest — never guessed) · 503 store_down

    cd backend && python -m unittest tests.test_s420_open_guest -v
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any, Dict, Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

log = logging.getLogger("booking_signer.open_guest")
router = APIRouter(prefix="/trips", tags=["booking-trips"])

ITEM_REF = re.compile(r"lst_[0-9A-HJKMNP-TV-Z]{26}")   # AgAPI's kanoe_item_ref
PERSON = re.compile(r"sasha:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")
SITE = {"given_name": 120, "family_name": 120, "email": 254, "phone": 32}
STORE_RUN = None   # tests replace it; else plan_store's


def _no(status: int, rule: str, message: str) -> JSONResponse:
    return JSONResponse({"ok": False, "rule": rule, "message": message}, status_code=status)


def _run():
    from . import plan_store as PS
    return STORE_RUN or PS._run()


async def open_guest(body: Dict[str, Any]):
    from . import sign_up as SU, trip_record as TR
    item = str(body.get("item_ref") or "")
    if not ITEM_REF.fullmatch(item):
        return _no(422, "invalid_input", "item_ref is AgAPI's lst_ id")
    run = _run()
    if run is None:
        return _no(503, "store_down", "Sasha's trip record is not reachable — nothing was opened")
    if "person" in body:   # the DOOR's form
        if set(body) != {"person", "item_ref"}:
            return _no(422, "invalid_input", "the door's form is {person, item_ref}")
        m = PERSON.fullmatch(str(body.get("person") or ""))
        if not m:
            return _no(422, "invalid_input", "person is sasha:<account>")
        account = m.group(1)
        try:
            got = await account_guest(run, account)
        except Exception as e:
            log.error("[open_guest] the person wasn't read: %s", type(e).__name__)
            return _no(503, "store_down", "Sasha's trip record is not reachable — nothing was opened")
        if got is None:
            return _no(404, "no_such_person", "Sasha has no such person")
        if "missing" in got:
            log.warning("[open_guest] a door's person lacks: %s", ",".join(got["missing"]))   # field names only, never a value
            return JSONResponse({"ok": False, "rule": "details_not_given", "message": "the account does not hold every detail; "
                                 "nothing was opened", "missing": got["missing"]}, status_code=409)
        opened_by, travellers = "door", [got["guest"]]
    else:                  # the SITE's form
        if set(body) != set(SITE) | {"item_ref"}:
            return _no(422, "invalid_input", "the site's form is {given_name, family_name, email, phone, item_ref}")
        given = {k: str(body.get(k) or "").strip() for k in SITE}
        if any(not v or len(v) > SITE[k] for k, v in given.items()) or not SU.may_sign_in(given["email"]):
            return _no(422, "invalid_input", "every detail is needed, within its length, and the email must be an address")
        account = await SU.person(given["email"])
        if not account:
            return _no(503, "store_down", "the person could not be opened or read — nothing was opened")
        opened_by, travellers = "site_form", [given]
    try:
        tid, opened = await run(lambda c: TR.open_for_item(c, uuid.UUID(account), item, opened_by, travellers))
    except TR.ItemTaken:
        log.warning("[open_guest] an item asked for a second person: refused")
        return _no(409, "item_taken", "this booking item is already on another person's trip")
    except Exception as e:
        log.error("[open_guest] the trip wasn't opened: %s", type(e).__name__)
        return _no(503, "store_down", "Sasha's trip record is not reachable — nothing was opened")
    log.info("[open_guest] %s T for an item (%s)", "opened" if opened else "found", opened_by)   # never a name, address or number
    return {"ok": True, "trip_ref": TR.ref(tid), "person": f"sasha:{account}", "opened": opened}


async def account_guest(run, account: str) -> Optional[Dict[str, Any]]:
    """P164 (Tyler's ruling (a)) · a DOOR's person, read from the account ONCE, when the door opens the T: the account holder's
    saved_passengers name, the auth.users email, the verified WhatsApp number (guest_channels: a row exists only once the number is
    linked by its code). Written onto the T by open_for_item exactly as a site guest's are; never read again at booking time
    (trip_record.guest_of reads the T). A read that fails RAISES (unknown is never "missing").
    → None: no such person · {"missing": [field names]} · {"guest": {the four}}"""
    from . import contacts as CT, guest_whatsapp as GW
    row = await run(lambda c: c.fetchrow(
        "select u.email, p.given_name, p.family_name from auth.users u left join lateral (select given_name, family_name "
        "from saved_passengers where account_id = u.id and is_account_holder order by created_at limit 1) p on true "
        "where u.id = $1", uuid.UUID(account)))
    if row is None:
        return None
    if GW.STORE is None:
        raise RuntimeError("the WhatsApp channel store is not set")
    ch = await GW.STORE.channel_of_account(account)
    got = {"given_name": str(row["given_name"] or "").strip(), "family_name": str(row["family_name"] or "").strip(),
           "email": str(row["email"] or "").strip(), "phone": CT.e164((ch or {}).get("number_e164")) or ""}
    missing = [k for k in SITE if not got[k]]
    return {"missing": missing} if missing else {"guest": got}


TRIP_REF = re.compile(r"trip:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")


async def guest(body: Dict[str, Any]):
    """P154 · AgAPI's read of a trip's guest (DESIGN §3.3: at trip.hold, and again at the press to compare). READ-ONLY."""
    from . import trip_record as TR
    m = TRIP_REF.fullmatch(str(body.get("trip_ref") or "")) if set(body) == {"trip_ref"} else None
    if not m:
        return _no(422, "invalid_input", "the body is {trip_ref: \"trip:<T>\"}")
    run = _run()
    if run is None:
        return _no(503, "store_down", "Sasha's trip record is not reachable")
    try:
        got = await run(lambda c: TR.guest_of(c, uuid.UUID(m.group(1))))
    except Exception as e:
        log.error("[open_guest] the guest wasn't read: %s", type(e).__name__)
        return _no(503, "store_down", "Sasha's trip record is not reachable")
    if got is None:
        return _no(404, "unknown_trip", "Sasha has no such trip")
    if "missing" in got:
        log.warning("[open_guest] a trip's guest is incomplete: %s", ",".join(got["missing"]))   # field names only, never a value
        return JSONResponse({"ok": False, "rule": "details_not_given", "message": "this trip holds no complete guest",
                             "missing": got["missing"]}, status_code=409)
    return {"ok": True, "trip_ref": body["trip_ref"], **got["guest"]}


@router.post("/guest")
async def guest_route(request: Request):
    from . import ops
    raw, no = await ops.agapi_signed(request)
    if no:
        return no
    try:
        body = json.loads(raw or "{}")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return _no(422, "invalid_input", "the body is a JSON object")
    return await guest(body)


@router.post("/open-guest")
async def open_guest_route(request: Request):
    from . import ops
    raw, no = await ops.agapi_signed(request)
    if no:
        return no
    try:
        body = json.loads(raw or "{}")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return _no(422, "invalid_input", "the body is a JSON object")
    return await open_guest(body)


__all__ = ["router", "account_guest", "open_guest", "open_guest_route", "guest", "guest_route"]
