"""Sasha 231 · MEMORY ACROSS VISITS on /s2 — per account: the recent conversation, a short running summary, and anything unfinished
(a hold awaiting their yes, a question she asked). On return: "Welcome back — we were looking at <thing>. Want to carry on?"

Before 231 the conversation lived only in the open tab (S2App's history, sent back each turn): closing /s2 lost it. The holds
(_HELD in venues / v0 / s2_tools / s2_whatsapp / s2_manage) lived in the process for 15 minutes, with nothing on the page to say so.

  remember(account, session, said, reply, seen)   after each /s2 turn (awaited in the turn's stream — never fire-and-forget)
  closing(account)                                "thanks / bye": nothing to carry on unless a hold still waits for a yes
  recall(account, session)                        on return: {line, recent, screen, pending} — and the cards she showed are on
                                                  screen again for this new session (she may name them)
MASKS ONLY: every line is read through the chat's own guards (vault + Keep) before it's kept — a passport, card or ID value is never
stored; what the Keep shows is its mask ("Passport ES ••••456"). Photos are not kept on the cards (no photo fetch on return).
Stored in s2_memory (booking_signer/sql/041_s2_memory.sql); until it's applied, this process's memory (a restart forgets;
nothing fails). Kept OFFER_FOR (24 h) for the "carry on" line; replaced by the next visit's turns.
"""
from __future__ import annotations
import sasha_clock as _CLOCK  # Sasha 431 · the one clock

import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

log = logging.getLogger("agapi.s2_memory")
NOW = lambda: _CLOCK.real_now(timezone.utc)   # noqa: E731
KEEP = 20                                  # the lines the model hears (user + Sasha) — read from `messages`
MESSAGES_MAX = 200                         # Sasha 349 · THE CONVERSATION: every message in and out, each with its cards and its tool
CARDS_MAX = 12000                          # a message's cards (json chars) kept with it — what the page draws again on return
LINE_MAX = 700
OFFER_FOR = timedelta(hours=24)
SUMMARY_MAX = 6
_MEM: Dict[str, dict] = {}                 # account → memory, until 041 is applied
RUN = "auto"                               # tests: None → memory
REMOVED = "[removed]"


def _run():
    if RUN != "auto":
        return RUN
    from booking_signer import plan_store as PS
    return PS._run()


def masked(text: str) -> str:
    """A line as it may be kept: a secret (card, password, passport/ID number) never — the whole line goes."""
    t = str(text or "")[:LINE_MAX]
    from booking_signer.vault import guard as G
    if G.looks_like_secret(t):
        return REMOVED
    try:
        from agapi import s2_keep as K
        if K.guard(t):
            return REMOVED
    except Exception:
        pass
    return t


# ── Sasha 349 · THE ONE CONVERSATION RECORD per person (sasha-prod's s2_memory row, `messages`) ────────────────────────────────
# Every message in and out — on /s2, /next and WhatsApp — each {at, dir: "in"|"out", ch, tool, text, cards?}. An outbound message names
# the TOOL that sent it (a space: "sasha" = travel, "diligence", "campus", "relocation", "espana"): a reply answers THAT tool. A reply is
# ONE payload — its text with its cards — so on return the page draws both again, from here (never a second copy in the tab).
# `recent` (the model's last lines) is read from it; nothing else keeps the conversation.

#: Sasha 392 · EU 287 S11 (Sasha 387 part 1, Tyler's go) · the tools whose answer reports a booking's STATE — a line of hers from such a
#: turn is kept for the person's own scrollback, but handed to the model only as a POINTER to the ONE booking record, never its words
BOOKING_TOOLS = frozenset({"hold_venue", "book_venue", "cancel_venue", "change_venue", "running_late", "hold_booking", "book",
                           "change_booking", "cancel_booking", "get_status", "my_plans", "group_book", "group_confirm", "book_all"})
POINTER = "[An earlier booking update was here. Its details are not in this line.]"   # Sasha 393 · names no tool, asks for nothing


def booked_turn(calls) -> bool:
    return any(isinstance(c, dict) and c.get("tool") in BOOKING_TOOLS for c in calls or [])


def message(direction: str, ch: str, text: str, tool: Optional[str] = None, cards: Optional[list] = None, booking: bool = False) -> dict:
    m = {"at": NOW().isoformat(), "dir": "in" if direction == "in" else "out", "ch": str(ch or "s2")[:12], "text": masked(text)}
    if booking and m["dir"] == "out":
        m["booking"] = True   # Sasha 392 · this line reported a booking: the model hears a pointer to the record, never these words
    if tool:
        m["tool"] = str(tool)[:20]
    if cards:
        try:
            if len(json.dumps(cards, default=str)) <= CARDS_MAX:
                m["cards"] = json.loads(json.dumps(cards, default=str))
        except (TypeError, ValueError):
            pass
    return m


def messages_of(m: Optional[dict]) -> List[dict]:
    """The conversation, oldest first (a row written before 349 has only `recent`: read as its messages, without cards)."""
    m = m or {}
    if isinstance(m.get("messages"), list):
        return [x for x in m["messages"] if isinstance(x, dict)]
    return [{"at": m.get("updated_at"), "dir": "in" if x.get("role") == "user" else "out", "ch": "s2", "text": str(x.get("content") or "")}
            for x in m.get("recent") or [] if x.get("role") in ("user", "assistant")]


def recent_of(m: Optional[dict], n: int = KEEP) -> List[dict]:
    """The model's last lines, from the record (role/content; `cards` marks the line that showed some)."""
    out = [{"role": "user" if x["dir"] == "in" else "assistant",
            "content": POINTER if (x.get("booking") and x["dir"] == "out") else (x.get("text") or ""),   # Sasha 392 · a pointer, never the words
            **({"cards": True} if x.get("cards") else {})}
           for x in messages_of(m) if x.get("text") or x.get("cards")]
    return out[-n:]


def appended(m: dict, *msgs: dict) -> dict:
    m["messages"] = (messages_of(m) + [x for x in msgs if x])[-MESSAGES_MAX:]
    m.pop("recent", None)   # the record is the one place (a pre-349 row's lines are now its messages)
    return m


def last_out_tool(m: Optional[dict], ch: str = "wa") -> Optional[str]:
    """The tool that sent the last message out to this person on this channel (a reply there answers THAT tool)."""
    for x in reversed(messages_of(m)):
        if x.get("dir") == "out" and x.get("tool") and x.get("ch") == ch:
            return x["tool"]
    return None


async def record(account: Optional[str], *msgs: dict) -> None:
    """Messages said outside a turn's memory fold (WhatsApp's sends and arrivals, AD's hand-over) — appended to the ONE record."""
    if not account or not msgs:
        return
    try:
        m = (await _load(account)) or {}
        appended(m, *msgs)
        m["updated_at"] = NOW().isoformat()
        await _save(account, m)
    except Exception as e:
        log.warning("[memory] a message not recorded: %s", type(e).__name__)


async def last_tool(account: Optional[str], ch: str = "wa") -> Optional[str]:
    return last_out_tool(await _load(account), ch) if account else None


def _thing_of_ribbon(ribbon: str) -> str:
    """'5 Indian restaurants in Madrid · tonight 21:00' → 'Indian restaurants in Madrid, tonight 21:00'."""
    t = re.sub(r"^\d+\s+", "", str(ribbon or "").strip())
    t = re.sub(r"^for “([^”]*)” in ", r"\1 in ", t)   # Sasha 248 · the ribbon quotes the search: '5 for “Indian” in Madrid'
    return re.sub(r"\s*·\s*", ", ", t).strip(" ,")


def _question(reply: str) -> Optional[str]:
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", str(reply or "").strip()) if p.strip()]
    return parts[-1][:200] if parts and parts[-1].endswith("?") else None


def _card(c: dict) -> dict:
    return {k: c[k] for k in ("place_id", "name", "rating", "rating_count", "area", "address", "type", "open_at",
                              "website", "type_source", "google_type") if c.get(k) is not None}   # Sasha 248 · where its type came from


def fold(mem: Optional[dict], said: str, reply: str, seen: dict) -> dict:
    """The memory after one turn. `seen` is what the turn showed: {"ribbon", "cards", "focus", "calls": [{tool, ok, status}]}."""
    m = {"summary": [], "thing": None, "pending": None, "screen": None, **(mem or {})}
    if seen.get("ch") != "wa":   # WhatsApp's messages are recorded where they arrive and leave (guest_whatsapp), once
        appended(m, message("in", seen.get("ch") or "s2", said), message("out", seen.get("ch") or "s2", reply, seen.get("tool") or "sasha",
                                                                          seen.get("payload") or None, booking=booked_turn(seen.get("calls"))))
    else:
        appended(m)
    calls = seen.get("calls") or []
    status = {c.get("tool"): c.get("status") for c in calls if c.get("ok")}
    ran = {c.get("tool") for c in calls if c.get("ok")}
    if seen.get("cards"):
        m["screen"] = {"cards": [_card(c) for c in seen["cards"] if c.get("place_id")][:8], "ribbon": seen.get("ribbon"), "focus": seen.get("focus")}
    topic = None
    if "search_venues" in ran and seen.get("ribbon"):
        topic = _thing_of_ribbon(seen["ribbon"])
        m["thing"], m["pending"] = topic, None
        m["decided"] = None   # Sasha 239 · a new search: nothing chosen from it (yet)
    if "read_booking_route" in ran or "hold_venue" in ran:   # Sasha 239 · THEY chose a place (a tap, or naming it): only then "decided"
        name = seen.get("held") or next((c.get("name") for c in ((m.get("screen") or {}).get("cards") or [])
                                          if seen.get("focus") and c.get("place_id") == seen.get("focus")), None)
        if name:
            m["decided"] = {"what": masked(str(name))[:120], "state": "chosen — not booked yet"}
    held = next((t for t, s in status.items() if s == "awaiting_yes"), None)
    if held:
        what = (seen.get("held") or (_thing_of_ribbon(seen["ribbon"]) if held == "hold_venue" and seen.get("ribbon") else None)
                or m.get("thing") or "your booking")
        m["pending"] = {"kind": "hold", "tool": held, "what": what, "at": NOW().isoformat()}
        m["thing"] = topic = f"{what} — it's ready, waiting for your yes" if held == "hold_venue" else what
        if held == "hold_venue" and seen.get("held"):
            m["decided"] = {"what": masked(str(seen["held"]))[:120], "state": "chosen and read back — waiting for their yes"}
    step_pending(m, calls, reply, made=bool(held))
    if any(status.get(t) in ("confirmed", "requested", "sent", "booked") for t in ("book_venue", "book", "send_email", "send_whatsapp")) \
            or re.search(r"✅\s*Booked", reply or ""):
        topic = topic or "done: " + (m.get("thing") or "your booking")
        m["thing"], m["pending"], m["decided"] = None, None, None
    if topic and masked(topic) != REMOVED:
        m["summary"] = ([s for s in m["summary"] if s != topic] + [topic])[-SUMMARY_MAX:]
    m["updated_at"] = NOW().isoformat()
    return m


def step_pending(m: dict, calls: list, reply: str, made: bool = False) -> dict:
    """Sasha 354 · WHAT IS PENDING NOW — ONE record, written by the turn that made it: a trip's read-back waiting for the yes, a pick that
    waits for "keep or switch?" (an earlier choice of that flight is waiting for payment), else her question. The LATEST turn decides: a
    question asked after a read-back is what a "yes" answers (never the older read-back); a yes given ends the read-back's wait (what
    waits then is the payment — the basket's own state, read by agapi/pending). `made`: a venue's read-back this turn (fold's own)."""
    from agapi.s2_status import HELD as _HELD_ST
    calls = calls or []
    done = lambda tool, st=None: any(c.get("tool") == tool and c.get("ok") and (st is None or c.get("status") == st) for c in calls)
    if done("hold_booking", _HELD_ST):
        m["pending"] = {"kind": "yes", "scope": "trip", "what": m.get("thing") or "your trip", "at": NOW().isoformat()}
        made = True
    if done("choose_offer", "pending_pick"):
        m["pending"] = {"kind": "pick", "scope": "trip", "at": NOW().isoformat()}
        made = True
    if done("book") and (m.get("pending") or {}).get("kind") == "yes":
        m["pending"] = None
    # P262 · the stay door's steps (agapi/stay_door): a rate list → a pick; a read-back → a yes; an act under way → a wait; its link → done
    stay = next((c.get("status") for c in reversed(calls) if c.get("tool") in ("check_stay", "hold_stay", "stay_pay_link") and c.get("ok")),
                None)
    if stay in ("rates", "read_back", "checking", "hold_expired"):   # P278 · an expired hold → its "try again?" waits for the yes
        m["pending"] = {"kind": {"rates": "stay_pick", "read_back": "yes", "checking": "stay_wait",
                                 "hold_expired": "stay_recheck"}[stay], "scope": "stay",
                        "at": NOW().isoformat()}
        made = True
    elif stay == "link" and (m.get("pending") or {}).get("scope") == "stay":
        m["pending"] = None
    q = _question(reply)
    if (m.get("pending") or {}).get("kind") in ("question", "retry"):
        m["pending"] = None   # a question (and a retry offered) is only unfinished until her next reply
    if any(c.get("tool") in ("hold_venue", "book_venue") and c.get("code") == "not_sent" for c in calls) and not made:
        # Sasha 437 · a booking request went unsent THIS turn: her "try again?" is what a yes answers — the SAME request, resent
        # (agapi/pending reads whether it still can: booking_request.pending; else it is her question, as before). Found by the
        # sandbox proof (2 Dec 13:25): the bare yes reached the model as an open question, it called no tool, and nothing was resent.
        m["pending"] = {"kind": "retry", "tool": "book_venue", **({"asked": masked(q)} if q else {}), "at": NOW().isoformat()}
        return m
    asked = [c for c in calls if c.get("tool") == "plan_trip" and c.get("status") == "ask" and c.get("missing")]
    if asked and not made:   # T-1 · the trip planner asked for a missing field (Q112): THIS question is pending, for that field — the
        # next plan_trip without it says so instead of asking again (agapi/trip_planner._asked_already). Asked once, never guessed.
        m["pending"] = {"kind": "question", "for": "plan_trip:" + asked[-1]["missing"], **({"asked": masked(q)} if q else {}),
                        "at": NOW().isoformat()}
        return m
    if q and not made:
        m["pending"] = {"kind": "question", "asked": masked(q), "at": NOW().isoformat()}   # her latest question is what's pending
    return m


async def note_pending(account: Optional[str], calls: list, reply: str) -> None:
    """Sasha 354 · the turn itself writes what is pending now — wherever it runs (the web routes, the voice pathway, WhatsApp, the gate's
    loops): found by the gate, a turn run outside the web routes left nothing pending, so its read-back's "Yes." met "nothing is waiting".
    The routes' own fold (remember) writes the same; twice is the same record."""
    if not account:
        return
    run = _run()
    if run is None:
        return
    try:
        m = (await _db_load(run, account)) or {}
        before = dict(m.get("pending") or {}) or None
        venue = any(c.get("tool") == "hold_venue" and c.get("ok") and c.get("status") == "awaiting_yes" for c in calls or [])
        if venue:
            from agapi import venues as VN
            m["pending"] = {"kind": "hold", "tool": "hold_venue", "what": str((VN._HELD.get(account) or {}).get("venue") or "your booking")[:120],
                            "at": NOW().isoformat()}
        step_pending(m, calls, reply, made=venue)
        if m.get("pending") != before:
            await _db_save(run, account, m)
    except Exception as e:
        log.warning("[memory] what's pending not kept: %s", type(e).__name__)


async def _db_load(run, account: str) -> Optional[dict]:
    """The account's row in s2_memory (None: no row). Raises when the table can't be read."""
    row = await run(lambda c: c.fetchrow("select memory from s2_memory where account_id = $1", uuid.UUID(account)))
    if row:
        v = row["memory"]
        return json.loads(v) if isinstance(v, str) else dict(v)
    return None


async def _db_save(run, account: str, m: dict) -> None:
    await run(lambda c: c.execute(
        "insert into s2_memory (account_id, memory, updated_at) values ($1, $2::jsonb, now()) "
        "on conflict (account_id) do update set memory = excluded.memory, updated_at = now()",
        # Sasha 233 · the pool's jsonb codec encodes once — a json.dumps here stored a JSON STRING (it loaded fine, but SQL
        # saw text, not an object); rows written that way still load (the str branch in _db_load)
        uuid.UUID(account), json.loads(json.dumps(m, default=str))))


async def _load(account: str) -> Optional[dict]:
    run = _run()
    if run is not None and account not in _MEM:
        try:
            return await _db_load(run, account)
        except Exception as e:
            log.info("[memory] not read (%s) — memory", type(e).__name__)
    return _MEM.get(account)


async def _save(account: str, m: dict) -> None:
    run = _run()
    if run is not None and account not in _MEM:
        try:
            await _db_save(run, account, m)
            return
        except Exception as e:
            log.info("[memory] not stored (%s) — kept in memory", type(e).__name__)
    _MEM[account] = m


# ── Sasha 249 · ONE MEMORY (EU 245 step 9): what lived only in a process — the claim and case pointers ({case_id, target}), the
# read-backs waiting for a yes, the handover note, the cards on screen, the openers already said, the open outcomes, the space —
# is kept in the account's s2_memory row too, each under its own `kind` (memory.kinds.<kind>; no migration: s2_memory's jsonb).
# These read and write the TABLE only: with no table (tests, a store that's down) they answer {} / False and the caller's own
# process copy is the memory, exactly as before. Callers keep that copy (one worker, one replica) and read the table when the
# copy is empty — after a restart.

async def kinds(account: Optional[str]) -> Dict[str, Any]:
    """Every kind kept for this account ({} when the table isn't there or has nothing)."""
    run = _run()
    if run is None or not account:
        return {}
    try:
        return dict(((await _db_load(run, account)) or {}).get("kinds") or {})
    except Exception as e:
        log.info("[memory] kinds not read (%s)", type(e).__name__)
        return {}


async def kind(account: Optional[str], name: str) -> Any:
    return (await kinds(account)).get(name)


async def put_kinds(account: Optional[str], values: Dict[str, Any]) -> bool:
    """{kind: value, or None to forget it} into the account's row (the rest of its memory untouched). True when stored."""
    run = _run()
    if run is None or not account or not values:
        return False
    try:
        m = (await _db_load(run, account)) or {}
        k = dict(m.get("kinds") or {})
        for n, v in values.items():
            if v is None:
                k.pop(n, None)
            else:
                k[n] = v
        m["kinds"] = k
        await _db_save(run, account, m)
        return True
    except Exception as e:
        log.info("[memory] kinds not stored (%s) — this process keeps them", type(e).__name__)
        return False


async def put_kind(account: Optional[str], name: str, value: Any) -> bool:
    return await put_kinds(account, {name: value})


async def screen_has_cards(account: Optional[str]) -> bool:
    """Sasha 397 · a card is on THIS conversation's screen: one of her lines in the one record (since "New chat") carried cards, on a door
    that has a screen (not WhatsApp). The alarm's truth for "it's on your screen" (395/396: "drawn this turn" was too narrow)."""
    if not account:
        return False
    m = await _load(account) or {}
    return any(x.get("dir") == "out" and x.get("cards") and x.get("ch") != "wa" for x in messages_of(m))


def before_this(lines: List[dict], said: Optional[str]) -> List[dict]:
    """This turn's own message is already in the record (recorded where it arrived): it is the turn, not its history."""
    if said and lines and lines[-1].get("role") == "user" and lines[-1].get("content") in (said, masked(said)):
        return lines[:-1]
    return lines


async def conversation(account: Optional[str], session: Optional[str] = None, said: Optional[str] = None, n: int = KEEP) -> List[dict]:
    """Sasha 392 · THE ONE READER of conversation history, for every door (S2, /next, WhatsApp, the voice / REST door): the ONE record's
    lines (role / content; a line that reported a booking is a POINTER to the booking record — recent_of). No door keeps a history of
    its own and none is taken from a client (Sasha 249's verified_history is retired: the page's copy is never a source).
    session: S2 / /next — only THIS session's lines (none for another session). said: this turn's own message, never its history."""
    if not account:
        return []
    m = await _load(account) or {}
    lines = [{"role": x["role"], "content": str(x.get("content") or "")} for x in recent_of(m, n) if x.get("role") in ("user", "assistant")]
    # Sasha 396 · ONE conversation per account for EVERY door: a page's session is not a boundary ("New chat" — clear_conversation — is the
    # one). Before: S2 heard only its own page session's lines, so desktop and phone each started empty and moved the record's session
    # between them (EU 288 §5.2). `session` is kept in the signature for the callers; it no longer filters.
    return before_this(lines, said)


async def door_history(account: Optional[str], signed: bool, said: Optional[str], page_lines) -> List[dict]:
    """Sasha 392 · the conversation at a door the page sends its lines to (the REST chat, the voice page — the CTO's conductor): a signed-in
    person's is the ONE record (the page's copy is never read); the public demo has no person — no record, and it books nothing — so its
    page's lines are its only conversation. The ONE place a page's lines are accepted."""
    if signed and account:
        return await conversation(account, said=said)
    return [{"role": x["role"], "content": str(x.get("content") or "")} for x in (page_lines or [])
            if isinstance(x, dict) and x.get("role") in ("user", "assistant")][-KEEP:]


async def door_said(account: Optional[str], signed: bool, ch: str, said: str, result: Optional[dict]) -> None:
    """Sasha 392 · the conductor's turn at that door, in the ONE record (a signed-in person's; the turns voice_turn answered are recorded
    there: result["recorded"]). A reply that reported a booking is marked — the model hears a pointer to the record."""
    r = result or {}
    if not (signed and account and str(r.get("response") or "").strip()) or r.get("recorded"):
        return
    booked = bool(r.get("booking_ref") or r.get("bookings") or r.get("booking_cancel") or r.get("trip_book"))
    await record(account, message("in", ch, said), message("out", ch, str(r["response"]), "conductor", booking=booked))


async def accounts_with(name: str) -> List[tuple]:
    """[(account, value)] for every account that has this kind kept (the outcomes sweep, after a restart)."""
    run = _run()
    if run is None:
        return []
    try:
        rows = await run(lambda c: c.fetch(
            "select account_id, memory -> 'kinds' -> $1 as v from s2_memory "
            "where jsonb_typeof(memory) = 'object' and memory -> 'kinds' ? $1", name))
    except Exception as e:
        log.info("[memory] %s not listed (%s)", name, type(e).__name__)
        return []
    out = []
    for r in rows or []:
        v = r["v"]
        out.append((str(r["account_id"]), json.loads(v) if isinstance(v, str) else v))
    return out


async def remember(account: str, session: Optional[str], said: str, reply: str, seen: dict) -> dict:
    if any(c.get("tool") == "hold_venue" and c.get("status") == "awaiting_yes" for c in seen.get("calls") or []):
        from agapi import venues as VN
        h = VN._HELD.get(account) or {}
        if h.get("venue"):   # the place she read back, by its name
            seen = {**seen, "held": str(h["venue"])[:120]}
    if (session or "").startswith("wa:"):   # WhatsApp's brain: its messages are recorded at the door (guest_whatsapp), once
        seen = {**seen, "ch": "wa"}
    before = await _load(account) or {}
    m = fold(before, said, reply, seen)
    m["session"] = (session or "")[:64]
    # Sasha 249 · how many of `recent`'s lines are THIS conversation's (verified_history compares only those)
    same = bool(before) and before.get("session") == m["session"]
    m["session_lines"] = min(len(recent_of(m)), (int(before.get("session_lines") or 0) if same else 0) + 2)
    await _save(account, m)
    return m


async def closing(account: str, said: str, reply: str) -> None:
    """They said thanks / that's all / bye: nothing to carry on — unless a hold still waits for their yes."""
    m = fold(await _load(account), said, reply, {})
    if not (m.get("pending") or {}).get("kind") == "hold":
        m["thing"], m["pending"] = None, None
    await _save(account, m)


def _hold_live(account: str, p: dict) -> bool:
    """A remembered hold is offered as waiting only while its read-back still stands (same tool, not yet expired)."""
    try:
        from agapi import yes_gate as YG
        h = YG._held({"hold_venue": "book_venue", "hold_booking": "book"}.get(p.get("tool"), p.get("tool")), account)
        if not h or not h.get("at"):
            return False
        from agapi.v0 import READ_BACK_TTL_S
        return (NOW() - h["at"]).total_seconds() <= READ_BACK_TTL_S
    except Exception:
        return False


def line_for(m: Optional[dict], account: str) -> Optional[str]:
    if not m or not m.get("thing"):
        return None
    try:
        if NOW() - datetime.fromisoformat(m["updated_at"]) > OFFER_FOR:
            return None
    except Exception:
        return None
    thing = m["thing"]
    p = m.get("pending") or {}
    if p.get("kind") == "hold" and not _hold_live(account, p):
        thing = p.get("what") or thing   # the read-back has lapsed: what it was, read back again if they carry on
    d = m.get("decided") or {}
    if d.get("what") and d["what"] not in thing:   # Sasha 239 · a pick is said as theirs ONLY when they made it
        return f"Welcome back — you'd chosen {d['what']} ({thing}). Want to carry on?"
    return f"Welcome back — we were looking at {thing}. Want to carry on?"


def pickup_of(m: Optional[dict], account: str) -> str:
    """Sasha 296 · COMING BACK: her first words after a return to the page (voice.pickup_line) — what they were on, as line_for knows
    it (the same 24 h), a read-back still waiting for their yes, or nothing remembered. Read only: nothing is kept or handed over."""
    from app.agent import voice as V
    if not m or not m.get("thing"):
        return V.pickup_line(None)
    try:
        if NOW() - datetime.fromisoformat(m["updated_at"]) > OFFER_FOR:
            return V.pickup_line(None)
    except Exception:
        return V.pickup_line(None)
    p = m.get("pending") or {}
    if p.get("kind") == "hold" and p.get("what"):
        return V.pickup_line(p["what"], ready=_hold_live(account, p))
    return V.pickup_line(m["thing"])


async def pickup(account: str) -> str:
    return pickup_of(await _load(account), account)


def handover(m: dict) -> str:
    """Sasha 239 · what the model is told on return (found live: "Oven Mozzarella is the one you've picked" when nothing was picked).
    Decided only if they decided; otherwise they were looking — and it must not say they chose."""
    d = m.get("decided") or {}
    thing = m.get("thing") or "something"
    if d.get("what"):
        return (f"What you remember from before they left: they were looking at {thing}, and THEY chose {d['what']} "
                f"({d.get('state') or 'chosen'}). Nothing else was chosen or booked.")
    return (f"What you remember from before they left: they were looking at {thing}. They had NOT chosen or booked anything — never "
            f"say they picked or chose one; if it helps, ask which they'd like.")


# ── Sasha 246 · HOW SHE STARTS: every return, on /s2, /next and WhatsApp, only "Hey <first name>, what can I help you with?" —
# never mid-sentence, never the last topic. Memory and history are kept exactly as before; she uses them when THEY refer to them.
OPEN = "Hey {name}, what can I help you with?"
ASK_NAME = "Hi, I'm Sasha. What should I call you?"     # a new person, once
OPEN_NO_NAME = "Hey, what can I help you with?"         # asked once already, never told


def _clean_name(name: str) -> Optional[str]:
    n = re.sub(r"[^\w'’ -]", "", str(name or ""), flags=re.UNICODE).strip().split()
    return n[0][:40].capitalize() if n and not any(ch.isdigit() for ch in n[0]) else None


async def first_name(account: str) -> Optional[str]:
    """Their saved contact's first name, else the name they told her (remember_name)."""
    try:
        from booking_signer import contacts as CT
        row = await CT.STORE.get(account) if CT.STORE is not None else None
        n = _clean_name((row or {}).get("name") or "")
        if n:
            return n
    except Exception as e:
        log.info("[memory] no contact name: %s", type(e).__name__)
    return _clean_name(((await _load(account)) or {}).get("name") or "")


async def set_name(account: str, name: str) -> Optional[str]:
    n = _clean_name(name)
    if n:
        m = (await _load(account)) or {}
        m["name"] = n
        await _save(account, m)
    return n


async def opening(account: str) -> str:
    """The one opening line. A person she has no name for is asked once ("What should I call you?"), then never again."""
    n = await first_name(account)
    if n:
        return OPEN.format(name=n)
    m = (await _load(account)) or {}
    if m.get("name_asked"):
        return OPEN_NO_NAME
    m["name_asked"] = NOW().isoformat()
    await _save(account, m)
    return ASK_NAME


async def recall(account: str, session: Optional[str], surface: Optional[str] = None) -> dict:
    """On return: the opening line (Sasha 246), the recent conversation (masked), the cards she'd shown (on screen again, for this
    session) — what she remembers is kept and handed to the model, never recited.
    Sasha 273 · + last_at: the conversation's last turn (fold's updated_at) — /s2's rule 4 (lib/presence-rule.mjs reappear) greets only
    after 30 minutes, on a new day or with news; so on /s2 (surface "s2") the model is not told she greeted: it sees it in the history
    when she did."""
    m = await _load(account)
    line = line_for(m, account)
    opening_line = await opening(account)
    last_at = (m or {}).get("updated_at")
    if not m or not line:   # Sasha 349 · no "welcome back" line — the conversation still comes back, whole (it was dropped here)
        return {"line": opening_line, "recent": recent_of(m), "messages": messages_of(m), "screen": None, "summary": (m or {}).get("summary") or [],
                "last_at": last_at}
    scr = m.get("screen") or None
    if scr and scr.get("cards") and session:
        from app.agent import sasha as AG
        from agapi import venues as VN
        AG._SCREEN[session] = {"cards": scr["cards"], "ribbon": scr.get("ribbon"), "names": [c.get("name") for c in scr["cards"] if c.get("name")]}
        VN.remember_cards(account, scr["cards"], at=0)   # Sasha 390 · restored: history on their screen, never this request's pick
    p = m.get("pending") or {}
    note = handover(m)
    if session:   # Sasha 239 · the model's first turn back hears exactly what was (and wasn't) decided
        from app.agent import sasha as AG
        AG._HANDOVER[session] = note + ((" They have just come back to the conversation — never bring this up yourself; use it only when "
                                          "THEY refer to it.") if surface == "s2" else
                                         (" They have just come back and you greeted them with \"" + opening_line + "\" — never bring "
                                          "this up yourself; use it only when THEY refer to it."))
        # Sasha 249 · ONE MEMORY: kept in the table too, so the first turn back hears it even if this process restarted between
        await put_kinds(account, {"handover": {"session": session, "note": AG._HANDOVER[session]},
                                  **({"screen": {"session": session, "cards": scr["cards"], "ribbon": scr.get("ribbon"),
                                                 "names": [c.get("name") for c in scr["cards"] if c.get("name")]}}
                                     if scr and scr.get("cards") else {})})
    return {"line": opening_line, "recent": recent_of(m), "messages": messages_of(m), "screen": scr, "summary": m.get("summary") or [], "handover": note,
            "last_at": last_at,
            "pending": ({"kind": "hold", "what": p.get("what"), "waiting": _hold_live(account, p)} if p.get("kind") == "hold" else
                        {"kind": "question", "asked": p.get("asked")} if p.get("kind") == "question" else None)}


# ── Sasha 265 · item 3 · NEW CHAT: the conversation is cleared in its ONE place — this record — for /s2, /next and WhatsApp alike.
# Its lines, its summary, what she was looking at / waiting on, the cards on screen, the handover and the openers go; the read-backs
# she showed in it are forgotten (a "yes" in the new chat can never land on them). Bookings, trips and receipts are not here (the trip
# record, the acts, the ledger) — nor are her name for them, or the kinds that track an act (venue_acts, prepared, outcomes_open …).
CONVERSATION = ("messages", "recent", "summary", "thing", "pending", "screen", "decided", "session", "session_lines")
CONVERSATION_KINDS = ("handover", "screen", "openers", "trip_now")   # Sasha 398 · + the trip this conversation is about (a pointer)


async def clear_conversation(account: str) -> dict:
    m = (await _load(account)) or {}
    gone = [k for k in CONVERSATION if m.get(k)]
    for k in CONVERSATION:
        m.pop(k, None)
    kept = {n: v for n, v in (m.get("kinds") or {}).items() if n not in CONVERSATION_KINDS}
    gone += [f"kinds.{n}" for n in (m.get("kinds") or {}) if n in CONVERSATION_KINDS]
    m["kinds"] = kept
    m["cleared_at"] = NOW().isoformat()
    await _save(account, m)
    from agapi import venues as VN, yes_gate as YG
    for store in (YG._RB, YG._APV):
        for key in [k for k in store if k[0] == account]:
            store.pop(key, None)
    VN._SHOWN.pop(account, None)
    VN.request_closed(account)   # Sasha 392 · a new chat is a new request: none of its words carry over
    from app.agent import voice as V
    V.forget_acks(account)   # Sasha 273 · item 8: a new chat is a new request
    return {"cleared": gone, "kept": sorted(kept)}


__all__ = ["remember", "closing", "recall", "fold", "line_for", "masked", "opening", "first_name", "set_name", "OPEN", "ASK_NAME",
           "kinds", "kind", "put_kinds", "put_kind", "accounts_with", "conversation", "screen_has_cards", "before_this", "door_history", "door_said", "clear_conversation",
           "message", "messages_of", "recent_of", "record", "last_tool", "last_out_tool", "MESSAGES_MAX"]
