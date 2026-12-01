"""Sasha 431 · THE GATE FILLS — a merge never needs a hand-run recording redeploy to pass its own gate.

Found (row 2312, measured on sasha_measures): every recording run holds replies that ACT WITH A DATE (12–40 of them), and such a reply is
replayed only on the day it was recorded (Sasha 386). The gate ran in strict replay unless a person set SASHA_GATE_RECORD=1, so the first
deploy of EVERY new day failed — the same commit 6a9dbfc was re-recorded by hand on 26, 27 and 29 Nov — and the refusal blamed "a build
whose gate failed" for a date-expired reply too. Now: the gate's one mode fills (a usable recording replayed, a missing or expired one
live once and recorded), the refusal names its reason, and the after-verdict extras run when a run went live.

    cd backend && python -m unittest tests.test_s431_gate_fills -v
"""
from __future__ import annotations

import asyncio
import os
import pathlib
import re
import unittest
from unittest import mock

import booking_signer  # noqa: F401 — installs the gateway, as the service does
from booking_signer import model_gateway as MG
from tests import test_s353_gateway as T353

ROOT = pathlib.Path(__file__).resolve().parents[1]
GATE = (ROOT / "scripts" / "gate.py").read_text()
TOOL_WITH_DAY = {"type": "tool_use", "id": "toolu_1", "name": "hold_venue", "input": {"day": "2026-11-28", "time": "21:30"}}


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


class Store(T353.Replays):
    def __init__(self):
        super().__init__()
        self.ok = set()

    async def passed(self, b):
        return b in self.ok

    async def mark_passed(self, b):
        self.ok.add(b)


class TheGateFills(unittest.TestCase):
    def setUp(self):
        T353.fresh()
        self.store = Store()
        MG.REPLAYS = self.store
        MG._LIVE["n"] = 0
        self.addCleanup(setattr, MG, "REPLAYS", None)
        self.addCleanup(setattr, MG, "STORE", None)
        self.ask = {"model": "claude-haiku-4-5", "max_tokens": 5, "messages": [{"role": "user", "content": "Saturday at half past nine"}]}

    def keep(self, **rec):
        self.store.d[MG.replay_key(MG.prepare(dict(self.ask)))] = {"reply": {**T353.REPLY, "content": [TOOL_WITH_DAY]}, **rec}

    def gate_call(self, build_id="dep_today"):
        sent = []

        async def go():
            with mock.patch.dict(os.environ, {"SASHA_MODEL_REPLAY": "record", "RAILWAY_DEPLOYMENT_ID": build_id}):
                await T353.client(sent).messages.create(**self.ask)
        run(go())
        return sent

    def test_a_dated_reply_from_yesterday_is_filled_live_by_the_gate_itself_and_said_why(self):
        self.keep(build="dep_yesterday", day="2026-11-27")
        self.store.ok.add("dep_yesterday")                                      # a PASSED build: only the day expired it
        with self.assertLogs("booking_signer.model_gateway", "INFO") as logs:
            sent = self.gate_call()
        self.assertEqual((len(sent), MG.went_live()), (1, 1))                   # live once, no flag set by anyone
        self.assertIn("acts with a date and was recorded on 2026-11-27", "\n".join(logs.output))
        self.assertNotIn("did not pass", "\n".join(logs.output))                # never blamed on a failed build again
        self.assertEqual(self.gate_call(), [])                                  # the same day's next deploy: from the record
        self.assertEqual(MG.went_live(), 1)

    def test_a_usable_recording_is_replayed_and_nothing_goes_live(self):
        self.store.d[MG.replay_key(MG.prepare(dict(self.ask)))] = {"reply": T353.REPLY, "build": "dep_passed", "day": "2026-11-27"}
        self.store.ok.add("dep_passed")
        self.assertEqual(self.gate_call(), [])
        self.assertEqual(MG.went_live(), 0)

    def test_the_two_refusals_name_different_reasons(self):
        with mock.patch.object(MG, "recorded_on", return_value="2026-12-01"):
            dated = run(MG._unusable({"reply": {"content": [TOOL_WITH_DAY]}, "build": "b_ok", "day": "2026-11-29"}))
            self.store.ok.add("b_ok")
            failed = run(MG._unusable({"reply": T353.REPLY, "build": "b_failed", "day": "2026-12-01"}))
            fine = run(MG._unusable({"reply": T353.REPLY, "build": "b_ok", "day": "2026-11-01"}))
        self.assertIn("acts with a date", dated)
        self.assertIn("whose gate did not pass", failed)
        self.assertIsNone(fine)

    def test_the_gate_has_one_mode_and_nobody_sets_it(self):
        self.assertIn('os.environ["SASHA_MODEL_REPLAY"] = "record"   # Sasha 431', GATE)
        self.assertNotIn("SASHA_GATE_RECORD", GATE)
        self.assertNotRegex(GATE, r'SASHA_MODEL_REPLAY"\]?\s*=\s*"replay"')
        self.assertEqual(re.findall(r'os\.environ\["SASHA_MODEL_REPLAY"\]\s*=', GATE), ['os.environ["SASHA_MODEL_REPLAY"] ='])

    def test_the_loop5_probe_measures_a_live_model_only_when_the_run_went_live(self):
        self.assertIn("live = _MGl.went_live()", GATE)
        self.assertIn('!= "off" and live:', GATE)                              # loop-5 probe
        # Sasha 431 (clock): the voice proof books on every deploy (real day, AgAPI's R10 spacing) — test_s431_one_clock holds it
        self.assertNotIn('os.environ.get("SASHA_MODEL_REPLAY")', GATE)          # no reader of a mode a person sets

    def test_no_message_tells_anyone_to_set_a_recording_flag(self):
        for f in ("booking_signer/model_gateway.py", "scripts/gate.py"):
            self.assertNotIn("record once with", (ROOT / f).read_text(), f)


if __name__ == "__main__":
    unittest.main()
