"""Sasha 431 · THE ONE CLOCK — every read of the time in Sasha's code is a call here, and its NAME says what it means.

  · now(tz) / today(tz) / utcnow() — THE DAY AS THE PERSON AND THE MODEL LIVE IT: what she is told ("Today is …"), which day "Saturday"
    is, whether a date has passed, the year "12 November" falls in. The deploy gate PINS it (pin()), so its recorded replies — which act
    with dates — hold on every day, not only the day they were recorded (row 2312: the first deploy of every new day failed).
  · real_now(tz) / real_today() / real_utcnow() — THE MACHINE'S TIME, never pinned: when a row was written, how long a hold lives, which
    day a cost or a cap is counted on, a log or a calendar stamp, a deletion window. Anything compared with the database's own now().

Unpinned, both are the same time. tests/test_s431_one_clock.py holds that no other module reads the clock (datetime.now / utcnow /
date.today); a CTO drop that brings them back is converted by scripts/stage_b_clock_431.py (CLAUDE.md, Stage B).
"""
from __future__ import annotations

import time as _time
from contextlib import contextmanager
from datetime import date, datetime, timezone, tzinfo
from typing import Iterator, Optional

_PIN: dict = {"at": None, "mono": None}   # the pinned instant, and the monotonic time it was pinned at: the pinned clock still runs


def real_now(tz: Optional[tzinfo] = None) -> datetime:
    return datetime.now(tz)


def real_utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def real_today() -> date:
    return date.today()


def pinned_at() -> Optional[datetime]:
    return _PIN["at"]


def now(tz: Optional[tzinfo] = None) -> datetime:
    """The lived instant — real, unless the gate pinned it (then the pinned instant plus the time since, so durations still pass)."""
    at = _PIN["at"]
    if at is None:
        return datetime.now(tz)
    t = at + __import__("datetime").timedelta(seconds=_time.monotonic() - _PIN["mono"])
    return t.astimezone(tz) if tz is not None else t.astimezone().replace(tzinfo=None)   # no tz: naive local, as datetime.now()


def utcnow() -> datetime:
    return now(timezone.utc).replace(tzinfo=None)


def today(tz: Optional[tzinfo] = None) -> date:
    """The lived calendar day — in tz when given (the venue's, Madrid's…), else the machine's local day, as date.today()."""
    return now(tz).date()


def pin(at: datetime) -> None:
    if at.tzinfo is None:
        raise ValueError("pin an instant (timezone-aware): the day differs by zone, and the gate's must not depend on the deploy's hour")
    _PIN.update(at=at, mono=_time.monotonic())


def release() -> None:
    _PIN.update(at=None, mono=None)


@contextmanager
def pinned(at: datetime) -> Iterator[None]:
    prev = dict(_PIN)
    pin(at)
    try:
        yield
    finally:
        _PIN.update(prev)


__all__ = ["now", "utcnow", "today", "real_now", "real_utcnow", "real_today", "pin", "release", "pinned", "pinned_at"]
