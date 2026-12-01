"""Sasha 419 · JULIA, THE LUXURYOFFSEASON VOICE (DESIGN §5; KANOE B3 11:03 and "LUXURYOFFSEASON — Julia" 13:29).

  · Sasha's backend, Sasha's voice engine (Deepgram speech in, the model, text_to_speech out), Sasha's own AgAPI key. No avatar.
  · She is "Julia, an AI for LuxuryOffseason", said BEFORE anything else: her first reply of a conversation opens with HELLO, by code.
  · She answers from offseason.deltas only (reader.py). Phase 1: no booking, no live "check my dates".
  · Every reply passes THE POST-CHECK (postcheck.py, R8) before it is spoken: a %, amount or date the turn's observed items don't hold →
    the whole reply is NO_MEASUREMENT. A failed read is UNREAD (the site's sentence), never "nothing measured".
  · English and Spanish, following the person (the language Deepgram heard).
Her prompt holds no figure, threshold, ranking or clock rule: every one is the reader's (§3.1).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, Dict, List, Mapping

import model_reply as MR

from . import postcheck as PC
from . import reader as R
from . import said as SAY

log = logging.getLogger("sasha.julia")

#: Sasha's engine, Julia's voice (KANOE 13:29): Deepgram's warm, friendly female voice that speaks English AND Spanish (one of its
#: codeswitching voices), so she is one person in both — clearly not Sasha's aura-asteria-en
VOICE = os.getenv("JULIA_VOICE", "aura-2-selena-es")
MODEL = os.getenv("JULIA_MODEL", "claude-sonnet-5-5")
MODEL_TIMEOUT_S = 40.0
MAX_STEPS = 4
LANGS = ("en", "es")

HELLO = {"en": "Hi, I'm Julia, an AI for Luxury Offseason. I can tell you how much less five-star hotels cost out of season, "
               "from prices we've measured. Where would you like to go?",
         "es": "Hola, soy Julia, una inteligencia artificial de Luxury Offseason. Te cuento cuánto menos cuestan los hoteles de cinco "
               "estrellas fuera de temporada, según precios que hemos medido. ¿Adónde te gustaría ir?"}
#: §3.1 (c) — the site's own unread sentence: the site's file (said.py, Sasha 434), never a copy here
UNREAD = {lang: SAY.unread(lang) for lang in ("en", "es")}
#: §5 — the post-check's replacement
NO_MEASUREMENT = {"en": "I don't have a measurement for that.", "es": "No tengo una medición de eso."}
#: Sasha 435 (Tyler's words) — her answer never finished (cut off, refused, out of steps, timed out): said as that, never as a fact
#: about the measurements
LOST_WORDS = {"en": "Sorry, I lost my words — could you ask me again?",
              "es": "Perdona, se me fueron las palabras — ¿me lo preguntas otra vez?"}

TOOL = {"name": "offseason_deltas",
        "description": "Read LuxuryOffseason's measured season gaps. When the person names a place, ALWAYS pass it as destination, "
                       "in the words they used: level=destination gives that one destination, level=hotel its hotels (add hotel_id for "
                       "one hotel, from an earlier result). With no destination: the ranked list of every destination, in order. "
                       "Never decide a place is or isn't measured from a list: read it by name.",
        "input_schema": R.tool_input_schema()}


def lang_of(detected: Any) -> str:
    return "es" if str(detected or "").lower().startswith("es") else "en"


def prompt(lang: str) -> str:
    speak = "Spanish" if lang == "es" else "English"
    return (
        "You are Julia, an AI for LuxuryOffseason. You speak with a visitor on the LuxuryOffseason website, by voice only. "
        "Your introduction is said for you at the start of the conversation; never introduce yourself again.\n"
        f"Reply in {speak}, the language the person is speaking. Speak plainly and briefly: two or three short sentences, no lists, no markdown.\n"
        "WHAT YOU KNOW: only what the offseason_deltas tool returns in this turn. Read it before saying anything about a place or a hotel. "
        "It returns items in order; that order is the ranking. Each item's kind says what it is: a gap, a closure, not measured "
        "recently, or not measured.\n"
        "WHAT YOU MAY SAY: a gap's percentage exactly as given, with what it compares (the low window against the high window), and ALWAYS "
        "the date it was measured. A destination's figure is a median of its hotels' starting prices: say so, and never give it as any one "
        "hotel's figure. A hotel's own figure exists only when the tool returns one for that hotel. A closure: that the hotel had no rooms "
        "for sale on the dates checked, with when it was checked. When an item says near decay, say how many days ago it was measured.\n"
        "A window is its parts: each part is a run of measured months, named by its own label. Say the parts' labels (\"May and "
        "October\"), never one span across them, and never a window's own label, from or to (they are being retired).\n"
        "A room's name is the hotel's own words, as listed: say it exactly as given, in quotes, followed by \"as listed\", never "
        "translated.\n"
        "Write every number in digits, exactly as the tool gives it. Write dates with the month's name.\n"
        "NEVER: a price or any amount of money; a figure the tool did not give in this turn; a date it did not give; anything about the "
        "future or what prices will do; 'guaranteed', 'best price', 'lowest price' or 'cheapest'; who supplies the prices, any booking "
        "site's name, commission or package prices; whether rooms are available now. If asked who you work for: LuxuryOffseason; "
        "Kanoe runs it, if they ask further.\n"
        "WHAT ISN'T MEASURED is said ONLY in the site's own words: when the tool's answer carries site_says, say those sentences word for "
        "word (a place's name may come before them), and describe nothing unmeasured any other way — never offer a list of what is "
        "measured unless the tool returned one. Asked what is measured: name the measured places as the tool lists them (as the "
        "site does), then say site_says — never count anything yourself; the only counts you say are the tool's own numbers and "
        "site_says. "
        "A place is unmeasured ONLY when the tool's item for it says not_measured. If the tool says not_a_destination, it is not "
        "one of the places LuxuryOffseason measures (if the list holds the same place under another name, read it again by that name). "
        "If the tool says not_held, LuxuryOffseason has no such hotel there (not_in_destination) or no such place (unknown_key): say so, "
        "never that it is not measured. "
        "If the tool returns unread, say you can't see the measurements right now. You can't book or check dates yet; say so if asked.")


def _history(history: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for m in (history or [])[-12:]:
        if isinstance(m, Mapping) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str) and m["content"].strip():
            out.append({"role": m["role"], "content": m["content"][:2000]})
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out


def greeted(history: Any) -> bool:
    """She has introduced herself in this conversation: one of her replies opens with HELLO."""
    return any(isinstance(m, Mapping) and m.get("role") == "assistant" and str(m.get("content") or "").startswith(tuple(HELLO.values()))
               for m in (history or []))


def tool_content(result: Mapping[str, Any], says: List[str] = ()) -> str:
    """Sasha 432 · what the turn is given: the reader's answer WHOLE — never cut (a cut list made her deny #40 and #44). Sasha 434 · with
    the site's own sentences for that same answer (site_says), when the site prints any."""
    return json.dumps({**result, "site_says": list(says)} if says else result, separators=(",", ":"))


def _blocks(content: Any) -> List[Dict[str, Any]]:
    out = []
    for b in content or []:
        if getattr(b, "type", None) == "text":
            out.append({"type": "text", "text": b.text})
        elif getattr(b, "type", None) == "tool_use":
            out.append({"type": "tool_use", "id": b.id, "name": b.name, "input": b.input})
    return out


async def answer(said: str, lang: str, history: Any) -> Dict[str, Any]:
    """One turn's words: the model with its one tool, then the post-check. → {"say", "rule"} (rule: ok | unread | the rule broken |
    Sasha 435: how her answer failed to finish — the reply's own ending (model_reply.reply), "steps" or "timeout" — then LOST_WORDS)."""
    import app.services.llm as LLM
    msgs: List[Dict[str, Any]] = _history(history) + [{"role": "user", "content": said}]
    outputs: List[Mapping[str, Any]] = []
    said: List[str] = []   # Sasha 434 · the site's sentences for this turn's reads — what she may say of what isn't measured
    unread, text = False, ""
    ending = "steps"   # Sasha 435 · MAX_STEPS spent with no finished reply
    for _ in range(MAX_STEPS):
        try:
            r = await asyncio.wait_for(LLM.client.messages.create(model=MODEL, max_tokens=MR.CEILING, system=prompt(lang), tools=[TOOL],
                                                                  messages=msgs), MODEL_TIMEOUT_S)
        except asyncio.TimeoutError:
            ending = "timeout"
            break
        text, how = MR.reply(r)   # Sasha 435 · the ONE reader: only a finished reply is a reply
        if how == MR.FINISHED:
            ending = how
            break
        if how != MR.TOOL_USE:
            ending = how
            break
        uses = [b for b in r.content if getattr(b, "type", None) == "tool_use"]
        msgs.append({"role": "assistant", "content": _blocks(r.content)})
        results = []
        for u in uses:
            args = u.input if isinstance(u.input, Mapping) else {}
            got = await R.read(args)   # Sasha 432 · the named place, read by name
            if got["ok"]:
                outputs.append(got["result"])
                says = SAY.site_says(args, got["result"], lang)   # Sasha 434 · the site's sentences, from the same answer
                said += says
                results.append({"type": "tool_result", "tool_use_id": u.id, "content": tool_content(got["result"], says)})
            else:
                unread = True
                log.warning("[julia] reader not read: %s", got["why"])
                results.append({"type": "tool_result", "tool_use_id": u.id, "content": json.dumps({"unread": True})})
        msgs.append({"role": "user", "content": results})
    if unread:
        return {"say": UNREAD[lang], "rule": "unread"}
    if ending != MR.FINISHED:   # Sasha 435 · cut off, refused, out of steps or timed out: never a fact about the measurements
        log.warning("[julia] her answer didn't finish: %s", ending)
        return {"say": LOST_WORDS[lang], "rule": ending}
    ok, rule = PC.check(text, outputs, said)
    if not ok:
        log.warning("[julia] reply replaced by the post-check: %s", rule)
        return {"say": NO_MEASUREMENT[lang], "rule": rule}
    return {"say": text, "rule": "ok"}


async def turn(said: str, lang: str, history: Any) -> Dict[str, Any]:
    """What Julia says to one thing the person said: HELLO first if she hasn't introduced herself, then the checked answer."""
    lang = lang if lang in LANGS else "en"
    a = await answer(said, lang, history)
    say = a["say"] if greeted(history) else f"{HELLO[lang]} {a['say']}"
    return {"say": say, "lang": lang, "rule": a["rule"]}


async def speak(text: str, lang: str) -> bytes:
    """Her voice through Sasha's ONE speech engine (voice_conductor.text_to_speech)."""
    from app.api.voice_conductor import text_to_speech
    return await text_to_speech(text, "mp3", voice=VOICE, lang=lang)


__all__ = ["HELLO", "UNREAD", "NO_MEASUREMENT", "LOST_WORDS", "VOICE", "TOOL", "prompt", "turn", "answer", "speak", "greeted", "lang_of"]
