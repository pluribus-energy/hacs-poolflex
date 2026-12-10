"""Run maths: the agent's makeup cases, the run-status sensor, and the sync check with the agent."""

import ast
from datetime import datetime
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.poolflex import core
from custom_components.poolflex.core import bucket_series, decide, run_status, windows

PR = ZoneInfo("America/Puerto_Rico")
TZ = "America/Puerto_Rico"
# The PoolFlex agent's source lives in a private repo; point POOLFLEX_AGENT_SRC at its
# mvp1.0/agent/poolflex_agent folder to run the sync checks (CI there does).
AGENT = Path(os.environ.get("POOLFLEX_AGENT_SRC") or Path(__file__).resolve().parents[2] / "mvp1.0/agent/poolflex_agent")
SHARED = {
    "fleet.py": ["to_kw", "bucket_series"],
    "makeup.py": ["_minutes", "windows", "threshold_kw", "run_seconds", "decide"],
}


def at(d, h, m=0):
    return datetime(2026, 12, d, h, m, tzinfo=PR).timestamp()


def buckets(now, fn, hours=24):
    start = (now - hours * 3600) // 300 * 300
    return [(t, fn(t)) for t in range(int(start), int(now), 300)]


def normal(t):
    h = datetime.fromtimestamp(t, PR).hour
    return 1.1 if 15 <= h < 19 else 0.002


W = {"date": "2026-12-09", "start": at(9, 15), "end": at(9, 19)}


def _functions(path: Path) -> dict[str, str]:
    tree = ast.parse(path.read_text())
    out = {}
    for n in tree.body:
        if isinstance(n, ast.FunctionDef):
            if n.body and isinstance(n.body[0], ast.Expr) and isinstance(getattr(n.body[0], "value", None), ast.Constant):
                n.body = n.body[1:]  # docstrings may differ
            n.returns = None  # annotations may be spelled differently; behavior may not
            for arg in n.args.args:
                arg.annotation = None
            for node in ast.walk(n):
                if isinstance(node, ast.AnnAssign):
                    node.annotation = ast.Constant(None)
            out[n.name] = ast.dump(n)
    return out


@pytest.mark.skipif(not AGENT.exists(), reason="agent source not in this checkout")
def test_shared_functions_match_the_agent():
    mine = _functions(Path(core.__file__))
    for file, names in SHARED.items():
        theirs = _functions(AGENT / file)
        for name in names:
            assert mine[name] == theirs[name], f"{name} differs from the agent's {file}"


def test_shared_constants_match_the_agent():
    src = (AGENT / "makeup.py").read_text() if AGENT.exists() else ""
    for line in ("COMPLETE_FRACTION = 0.95", "RUN_FRACTION = 0.8", "MIN_RUN_KW = 0.05", "DECIDE_BEFORE_S = 90"):
        if src:
            assert line in src
    assert (core.COMPLETE_FRACTION, core.RUN_FRACTION, core.MIN_RUN_KW, core.DECIDE_BEFORE_S) == (0.95, 0.8, 0.05, 90)


def test_watts_and_bad_states():
    assert core.to_kw("1100", "W") == 1.1
    assert core.to_kw("1.1", "kW") == 1.1
    assert core.to_kw("unavailable", "W") is None


def test_bucket_series_time_weighted():
    out = bucket_series([(0.0, 0.0), (150.0, 2.0), (350.0, None)], 100, 400, 100)
    assert out == [(100, 1.0), (200, 2.0), (300, 2.0)]


def test_windows_and_overnight():
    ws = windows("15:00", "19:00", TZ, at(9, 18))
    assert [w["date"] for w in ws] == ["2026-12-08", "2026-12-09"]
    assert windows("22:00", "06:00", TZ, at(9, 3))[0]["end"] == at(9, 6)
    assert windows("12:00", "12:00", TZ, at(9, 3)) == []


def test_makeup_decisions_match_agent_cases():
    now = W["end"] - 75
    d = decide(W, buckets(now, normal), 300, current_kw=1.1, now=now)
    assert d["state"] == "ok" and d["ran_min"] == 240 and d["threshold_kw"] == 0.88
    cut = lambda t: None if at(9, 16, 30) <= t < at(9, 18) else normal(t)  # noqa: E731
    d = decide(W, buckets(now, cut), 300, current_kw=1.1, now=now)
    assert d["state"] == "running" and d["missing_min"] == 90 and d["until"] == W["end"] + 90 * 60
    late = at(9, 20)
    d = decide(W, buckets(late, lambda t: None if t >= at(9, 17) else normal(t)), 300, current_kw=0.002, now=late)
    assert d["ran_min"] == 120 and d["until"] == late + 120 * 60


def test_run_status_through_the_day():
    full = lambda now: buckets(now, normal)  # noqa: E731
    # Before today's window: waiting, with yesterday's result.
    s = run_status("15:00", "19:00", TZ, full(at(9, 10)), 300, at(9, 10))
    assert s["status"] == "waiting" and s["last_result"] == "complete" and s["window_date"] == "2026-12-08"
    s = run_status("15:00", "19:00", TZ, full(at(9, 17)), 300, at(9, 17))
    assert s["status"] == "running" and s["ran_min"] == 120
    s = run_status("15:00", "19:00", TZ, full(at(9, 20)), 300, at(9, 20))
    assert s["status"] == "complete" and s["ran_min"] == 240
    short = lambda t: 0.002 if at(9, 17) <= t else normal(t)  # noqa: E731
    assert run_status("15:00", "19:00", TZ, buckets(at(9, 20), short), 300, at(9, 20))["status"] == "partial"
    off = lambda t: 0.002 if t >= at(9, 12) else normal(t)  # noqa: E731
    assert run_status("15:00", "19:00", TZ, buckets(at(9, 20), off), 300, at(9, 20))["status"] == "none"


def test_run_status_overnight_window_still_open():
    night = lambda t: 1.0 if datetime.fromtimestamp(t, PR).hour in (22, 23, 0, 1) else 0.002  # noqa: E731
    s = run_status("22:00", "02:00", TZ, buckets(at(9, 1), night), 300, at(9, 1))
    assert s["status"] == "running" and s["window_date"] == "2026-12-08" and s["ran_min"] == 180
