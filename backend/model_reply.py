"""Sasha 435 · THE ONE READER OF A MODEL'S REPLY — what a Messages API response says, by its stop_reason, never by "is there text".

Found (row 2341 → 2343): Julia twice said "I don't have a measurement for that." to "Which destinations have you measured?". Reproduced
3 of 5 times on the prompt of that day: stop_reason max_tokens, content [thinking, thinking], no text — the model's own thinking (on by
default on Claude Sonnet 5.5, adaptive) filled max_tokens=400 before it said a word, and the caller read the cut-off as a finished empty
reply. max_tokens is a hard ceiling on EVERYTHING generated, thinking included, and the model can't see it: it is never a length control
(a reply's length is its prompt's), and a reply that hit it is cut, not finished.

  · reply(r) → (text, ending): ending "finished" only for stop_reason end_turn WITH text; "tool_use" (the caller runs the tools); every
    other ending is named as the API names it (max_tokens, refusal, pause_turn, stop_sequence, …) or "no_text" / "unknown" — never
    read as a reply. A missing or unknown stop_reason is not a finished one.
  · CEILING: max_tokens for a turn, sized for thinking as well as the reply (the API guide's non-streaming default) — a ceiling, not a length.

Julia reads through it (products/luxury/julia.py). Every other model call in Sasha moves onto it in its own ticket (Tyler, Sasha 435).
"""
from __future__ import annotations

from typing import Any, Tuple

#: the ceiling for one non-streaming turn — thinking AND reply (Claude API guide: size max_tokens for thinking; ~16000 non-streaming)
CEILING = 16000

FINISHED, TOOL_USE = "finished", "tool_use"


def text_of(r: Any) -> str:
    """The reply's text blocks, read by block type (a response may open with a thinking block whose text is empty)."""
    return " ".join(b.text for b in (getattr(r, "content", None) or []) if getattr(b, "type", None) == "text").strip()


def reply(r: Any) -> Tuple[str, str]:
    """→ (text, ending). Text is returned ONLY when the ending is FINISHED; a cut or refused reply's partial text is never handed on."""
    stop = getattr(r, "stop_reason", None)
    if stop == "tool_use":
        return "", TOOL_USE
    if stop == "end_turn":
        text = text_of(r)
        return (text, FINISHED) if text else ("", "no_text")
    return "", str(stop) if isinstance(stop, str) and stop else "unknown"


__all__ = ["CEILING", "FINISHED", "TOOL_USE", "reply", "text_of"]
