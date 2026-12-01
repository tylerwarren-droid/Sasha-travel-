"""Sasha 435 · ONLY A FINISHED REPLY IS SPOKEN — the reply read by its stop_reason (model_reply.py), never by "is there text".

Found (rows 2341/2343): twice, Julia answered "Which destinations have you measured?" with "I don't have a measurement for that.".
Reproduced 3 of 5 times on that day's prompt (claude-sonnet-5-5, AgAPI live): the turn's second response was
    stop_reason "max_tokens", content [thinking, thinking], output_tokens 400 of max_tokens 400
— her thinking (on by default) filled max_tokens before she said a word, and answer() read the cut-off as a finished, empty reply.
The same reader would have spoken a reply cut mid-sentence. Now: only end_turn with text is a reply; every other ending is named and she
says LOST_WORDS (Tyler's words), never a claim about the measurements; max_tokens is a ceiling for thinking AND reply (model_reply.CEILING).

    cd backend && python -m unittest tests.test_s435_julia_reply_finishes -v
"""
from __future__ import annotations

import asyncio
import inspect
import types
import unittest
from unittest import mock

import model_reply as MR
from products.luxury import julia as J
from tests.test_s419_julia import B, OUT, Stop, TheTurn

HELLOED = [{"role": "assistant", "content": J.HELLO["en"]}]
LIST = lambda b: {"ok": True, "result": OUT[0]}   # noqa: E731


def R(stop, *blocks):
    return types.SimpleNamespace(stop_reason=stop, content=list(blocks))


class TheOneReader(unittest.TestCase):
    def test_only_end_turn_with_text_is_finished(self):
        self.assertEqual(MR.reply(R("end_turn", B(type="thinking", thinking=""), B(type="text", text="Hi."))), ("Hi.", MR.FINISHED))
        self.assertEqual(MR.reply(R("tool_use", B(type="tool_use", id="t", name="x", input={}))), ("", MR.TOOL_USE))
        self.assertEqual(MR.reply(R("end_turn", B(type="thinking", thinking=""))), ("", "no_text"))

    def test_a_cut_or_refused_reply_is_never_a_reply_even_with_text(self):
        for stop in ("max_tokens", "refusal", "pause_turn", "stop_sequence", "model_context_window_exceeded"):
            self.assertEqual(MR.reply(R(stop, B(type="text", text="Luxor shows a gap of 40%. That's the median of"))), ("", stop))

    def test_unknown_is_not_finished(self):
        self.assertEqual(MR.reply(types.SimpleNamespace(content=[B(type="text", text="Hi.")])), ("", "unknown"))
        self.assertEqual(MR.reply(R(None, B(type="text", text="Hi."))), ("", "unknown"))


class TheTurnAsRecorded(unittest.TestCase):
    go, ASK = TheTurn.go, TheTurn.ASK

    def test_found_on_1_dec_thinking_filled_the_cap(self):
        """The recorded step: max_tokens, two thinking blocks, no text — she says she lost her words, never "no measurement"."""
        out, _, _ = self.go(self.ASK + [Stop([B(type="thinking", thinking=""), B(type="thinking", thinking="")], "max_tokens")], LIST,
                            history=HELLOED)
        self.assertEqual((out["say"], out["rule"]), (J.LOST_WORDS["en"], "max_tokens"))
        self.assertNotEqual(out["say"], J.NO_MEASUREMENT["en"])

    def test_a_reply_cut_mid_sentence_is_never_spoken(self):
        out, _, _ = self.go(self.ASK + [Stop([B(type="text", text="Testisle was a median 40% lower in November than in July, measured")],
                                             "max_tokens")], LIST, history=HELLOED)
        self.assertEqual((out["say"], out["rule"]), (J.LOST_WORDS["en"], "max_tokens"))

    def test_refused_no_text_and_out_of_steps(self):
        out, _, _ = self.go(self.ASK + [Stop([], "refusal")], LIST, history=HELLOED)
        self.assertEqual((out["say"], out["rule"]), (J.LOST_WORDS["en"], "refusal"))
        out, _, _ = self.go(self.ASK + [Stop([B(type="thinking", thinking="")], "end_turn")], LIST, history=HELLOED)
        self.assertEqual((out["say"], out["rule"]), (J.LOST_WORDS["en"], "no_text"))
        out, _, _ = self.go(self.ASK * J.MAX_STEPS, LIST, history=HELLOED)
        self.assertEqual((out["say"], out["rule"]), (J.LOST_WORDS["en"], "steps"))
        es, _, _ = self.go(self.ASK + [Stop([], "max_tokens")], LIST, history=HELLOED, lang="es")
        self.assertEqual(es["say"], J.LOST_WORDS["es"])

    def test_a_turn_that_times_out_is_said_not_raised(self):
        async def hang(*a, **k):
            raise asyncio.TimeoutError
        with mock.patch("asyncio.wait_for", hang):
            out = asyncio.run(J.answer("Which destinations have you measured?", "en", HELLOED))
        self.assertEqual((out["say"], out["rule"]), (J.LOST_WORDS["en"], "timeout"))

    def test_a_finished_reply_still_passes_the_post_check(self):
        out, _, _ = self.go(self.ASK + [[B(type="text", text="Testisle is 70% cheaper in November, measured in June 2037!")]], LIST,
                            history=HELLOED)
        self.assertEqual((out["say"], out["rule"]), (J.NO_MEASUREMENT["en"], "number"))   # a finished reply with an unsupported figure


class TheCeiling(unittest.TestCase):
    def test_max_tokens_is_the_ceiling_for_thinking_and_reply_never_a_length(self):
        seen = {}

        async def create(**kw):
            seen.update(kw)
            return R("end_turn", B(type="text", text="Hello! Where would you like to go?"))
        import app.services.llm as LLM
        with mock.patch.object(LLM, "client", types.SimpleNamespace(messages=types.SimpleNamespace(create=create))):
            asyncio.run(J.answer("hi", "en", HELLOED))
        self.assertEqual(seen["max_tokens"], MR.CEILING)
        self.assertGreaterEqual(MR.CEILING, 16000)

    def test_julia_reads_replies_only_through_the_one_reader(self):
        src = inspect.getsource(J.answer)
        self.assertIn("MR.reply(r)", src)
        self.assertNotIn('b.type == "text"', src)
        self.assertNotIn("max_tokens=400", inspect.getsource(J))


if __name__ == "__main__":
    unittest.main()
