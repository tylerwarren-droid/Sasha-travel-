"""Sasha 431 · STAGE B — THE ONE CLOCK, re-applied after a CTO drop (CLAUDE.md, Stage B). Run from backend/:

    python3 scripts/stage_b_clock_431.py            # rewrite, then re-apply the lived reads in backend/app; refuses loudly on a moved anchor
    python3 scripts/stage_b_clock_431.py --check    # change nothing; exit 1 if any direct clock read is left

1. Every direct read of the clock outside sasha_clock.py — datetime.now(…), datetime.utcnow(), date.today(), under any alias — becomes the
   machine's time (sasha_clock.real_*): a CTO file keeps exactly the time it had.
2. The reads in backend/app that mean THE DAY AS THE PERSON AND THE MODEL LIVE IT (LIVED_IN_APP) are put back on sasha_clock.now/today,
   the clock the deploy gate pins. Each is found by its exact line; a line that moved STOPS the script by name — never skipped.
Repo-owned modules carry their own choice in their code; tests/test_s431_one_clock.py fails on any direct read left anywhere.
"""
from __future__ import annotations

import ast
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SKIP = ("tests/", "venv/", ".venv/", "sasha_clock.py")
IMPORT = "import sasha_clock as _CLOCK  # Sasha 431 · the one clock\n"
REAL = {"now": "_CLOCK.real_now", "utcnow": "_CLOCK.real_utcnow", "today": "_CLOCK.real_today"}

#: Sasha 431 · backend/app's reads of the LIVED day (the CTO's files; every drop loses them): (file, the converted line's text, the lived one)
LIVED_IN_APP = [
    ("app/agent/sasha.py", "extra = system_prompt(_CLOCK.real_now(timezone.utc))[len(P.AGENT_SYSTEM):]",
     "extra = system_prompt(_CLOCK.now(timezone.utc))[len(P.AGENT_SYSTEM):]"),
    ("app/agent/sasha.py", 'system=(f"Today is {_CLOCK.real_today().isoformat()}.', 'system=(f"Today is {_CLOCK.today().isoformat()}.'),
    ("app/services/conductor.py", "_stay = await _hotel_web(user_message, user_id, _CLOCK.real_now(_tz.utc))",
     "_stay = await _hotel_web(user_message, user_id, _CLOCK.now(_tz.utc))"),
    ("app/services/conductor.py", "_st, _en = _ps189.dates_of(_plan_words, _n, _CLOCK.real_now().date())",
     "_st, _en = _ps189.dates_of(_plan_words, _n, _CLOCK.today())"),
    ("app/services/smart_sasha_agent.py", "Current year: {_CLOCK.real_now().year}.", "Current year: {_CLOCK.today().year}."),
    ("app/services/smart_sasha_agent.py", "year = _CLOCK.real_now().year", "year = _CLOCK.today().year"),
    ("app/services/smart_sasha_agent.py", "next_month = _CLOCK.real_now() + timedelta(days=30)", "next_month = _CLOCK.now() + timedelta(days=30)"),
    ("app/services/smart_sasha_agent.py", "start = _CLOCK.real_now() + timedelta(days=30)", "start = _CLOCK.now() + timedelta(days=30)"),
    ("app/services/duffel.py", "today = _CLOCK.real_today().isoformat()", "today = _CLOCK.today().isoformat()"),
    ("app/services/ratehawk.py", "today = _CLOCK.real_today()", "today = _CLOCK.today()"),
    ("app/services/hotels_db.py", "checkin = _CLOCK.real_today() + timedelta(days=30)", "checkin = _CLOCK.today() + timedelta(days=30)"),
]


def _names(tree: ast.AST):
    """What each local name means: the datetime CLASS, the date CLASS, or the datetime MODULE (any alias, at any depth)."""
    cls_dt, cls_d, mod = set(), set(), set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module == "datetime":
            for a in n.names:
                (cls_dt if a.name == "datetime" else cls_d if a.name == "date" else set()).add(a.asname or a.name)
        elif isinstance(n, ast.Import):
            for a in n.names:
                if a.name == "datetime":
                    mod.add(a.asname or a.name)
    return cls_dt, cls_d, mod


def _pattern(src: str):
    """The calls that read the clock in src, by the names its own imports give the datetime class, the date class and the module
    (any alias, at any depth). A regex over those names — it reaches inside f-strings, where Python 3.9's AST gives no columns."""
    cls_dt, cls_d, mod = _names(ast.parse(src))
    alts = [rf"{re.escape(n)}\.(now|utcnow)\(" for n in cls_dt] + [rf"{re.escape(n)}\.(today)\(" for n in cls_d] + \
           [rf"{re.escape(m)}\.datetime\.(now|utcnow)\(" for m in mod] + [rf"{re.escape(m)}\.date\.(today)\(" for m in mod] + \
           [r"__import__\([\"']datetime[\"']\)\.datetime\.(now|utcnow)\(", r"__import__\([\"']datetime[\"']\)\.date\.(today)\("]
    return re.compile(r"(?<![\w.])(?:" + "|".join(alts) + ")")


def reads(src: str):
    """[(start, end of the func part, kind)] of every direct clock read in src."""
    rx = _pattern(src)
    if rx is None:
        return []
    return [(m.start(), m.end() - 1, next(g for g in m.groups() if g)) for m in rx.finditer(src)]


def _with_import(src: str) -> str:
    if IMPORT.strip() in src:
        return src
    tree = ast.parse(src)
    at = 0
    for st in tree.body:
        is_doc = isinstance(st, ast.Expr) and isinstance(getattr(st, "value", None), ast.Constant) and isinstance(st.value.value, str)
        is_future = isinstance(st, ast.ImportFrom) and st.module == "__future__"
        if is_doc or is_future:
            at = st.end_lineno
            continue
        break
    lines = src.splitlines(keepends=True)
    return "".join(lines[:at]) + IMPORT + "".join(lines[at:])


def convert(src: str) -> str:
    found = reads(src)
    if not found:
        return src
    for a, b, attr in reversed(found):
        src = src[:a] + REAL[attr] + src[b:]
    return _with_import(src)


def files():
    for p in sorted(ROOT.rglob("*.py")):
        rel = p.relative_to(ROOT).as_posix()
        if not any(rel.startswith(s) or rel == s or f"/{s}" in f"/{rel}" for s in SKIP) and "__pycache__" not in rel:
            yield rel, p


def main(argv) -> int:
    left = [(rel, len(reads(p.read_text()))) for rel, p in files() if reads(p.read_text())]
    if "--check" in argv:
        for rel, n in left:
            print(f"⛔ {rel}: {n} direct clock read(s) — run scripts/stage_b_clock_431.py")
        return 1 if left else 0
    changed = 0
    for rel, p in files():
        s = p.read_text()
        t = convert(s)
        if t != s:
            p.write_text(t)
            changed += 1
    for rel, old, new in LIVED_IN_APP:
        p = ROOT / rel
        s = p.read_text()
        if new in s:
            continue
        if s.count(old) != 1:
            raise SystemExit(f"⛔ STOP: {rel} — the line for a LIVED read moved in this drop ({old[:60]}…). Put it on _CLOCK.now/today by hand.")
        p.write_text(s.replace(old, new))
    print(f"one clock: {changed} file(s) converted; {len(LIVED_IN_APP)} lived read(s) in backend/app in place")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
