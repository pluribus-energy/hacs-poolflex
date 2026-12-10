"""Run maths shared with the PoolFlex agent (mvp1.0/agent/poolflex_agent/fleet.py, makeup.py).

Pure and dependency-free, so the same cases can be tested against both copies. Definitions
are in the PoolFlex repo's CLAUDE.md, "Scheduled run" and "Makeup runs":

- 5-minute averages of the power sensor; missing data counts as not running.
- Running: an average at or above 80% of the steady peak (the highest 5-minute average in
  24 h), never below 0.05 kW.
- A window is complete within 10 minutes of its scheduled length, partial above 5 minutes,
  none below that. The makeup decision counts 95% as complete.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

RUN_FRACTION = 0.8
MIN_RUN_KW = 0.05
COMPLETE_FRACTION = 0.95  # makeup decision
RUN_SHORT_TOLERANCE_S = 10 * 60  # "complete" for the run-status sensor and Oculus
NONE_BELOW_S = 5 * 60
DECIDE_BEFORE_S = 90
DECIDE_UNTIL_S = 3 * 3600

_UNIT_TO_KW = {"w": 0.001, "kw": 1.0, "mw": 1000.0}

Buckets = list[tuple[float, float | None]]


def to_kw(value, unit: str | None) -> float | None:
    """Parse a power state into kW; None for unavailable/unknown/non-numeric."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return v * _UNIT_TO_KW.get((unit or "W").strip().lower(), 0.001)


def bucket_series(points: Buckets, start: float, end: float, step: float) -> Buckets:
    """Time-weighted average of a step-wise series per bucket.

    ``points`` are (timestamp, value) changes in time order; a value holds until the next
    change and ``None`` means no reading. A bucket with no reading at all is ``None``.
    """
    out: Buckets = []
    n = max(0, math.ceil((end - start) / step))
    idx = 0
    current: float | None = None
    while idx < len(points) and points[idx][0] <= start:
        current = points[idx][1]
        idx += 1
    for b in range(n):
        b0 = start + b * step
        b1 = min(b0 + step, end)
        t = b0
        area = covered = 0.0
        while True:
            t_next = points[idx][0] if idx < len(points) and points[idx][0] < b1 else b1
            if current is not None and t_next > t:
                area += current * (t_next - t)
                covered += t_next - t
            t = t_next
            if t >= b1:
                break
            current = points[idx][1]
            idx += 1
        out.append((b0, round(area / covered, 4) if covered else None))
    return out


def _minutes(hhmm: str | None) -> int | None:
    if not hhmm or ":" not in hhmm:
        return None
    h, m = hhmm.split(":")[:2]
    return int(h) * 60 + int(m)


def windows(on: str | None, off: str | None, tz: str, now: float) -> list[dict]:
    """Yesterday's and today's scheduled windows on the local clock (Unix seconds)."""
    a, b = _minutes(on), _minutes(off)
    if a is None or b is None or a == b:
        return []
    zone = ZoneInfo(tz)
    today = datetime.fromtimestamp(now, zone).date()
    out = []
    for day in (today - timedelta(days=1), today):
        start = datetime(day.year, day.month, day.day, a // 60, a % 60, tzinfo=zone)
        end_day = day if b > a else day + timedelta(days=1)
        end = datetime(end_day.year, end_day.month, end_day.day, b // 60, b % 60, tzinfo=zone)
        out.append({"date": day.isoformat(), "start": start.timestamp(), "end": end.timestamp()})
    return out


def threshold_kw(buckets: Buckets) -> float:
    vals = [v for _, v in buckets if v is not None]
    return max(RUN_FRACTION * (max(vals) if vals else 0.0), MIN_RUN_KW)


def run_seconds(buckets: Buckets, step: float, thr: float, start: float, end: float) -> float:
    total = 0.0
    for t0, v in buckets:
        lo, hi = max(t0, start), min(t0 + step, end)
        if v is not None and v >= thr and hi > lo:
            total += hi - lo
    return total


def decide(window: dict, buckets: Buckets, step: float, current_kw: float | None, now: float) -> dict:
    """The makeup decision for one window, as the agent makes it."""
    start, end = window["start"], window["end"]
    thr = threshold_kw(buckets)
    ran = run_seconds(buckets, step, thr, start, min(now, end))
    if now < end and current_kw is not None and current_kw >= thr:
        ran += end - now
    scheduled = end - start
    base = {
        "window_date": window["date"], "start": start, "end": end,
        "scheduled_min": round(scheduled / 60), "ran_min": round(ran / 60),
        "threshold_kw": round(thr, 3), "decided_at": now,
    }
    if ran >= COMPLETE_FRACTION * scheduled:
        return {**base, "state": "ok", "missing_min": 0, "until": None}
    missing = min(scheduled - ran, scheduled)
    return {**base, "state": "running", "missing_min": math.ceil(missing / 60),
            "until": math.ceil(max(now, end) + missing)}


def level(ran_s: float, scheduled_s: float) -> str:
    if ran_s >= scheduled_s - RUN_SHORT_TOLERANCE_S:
        return "complete"
    return "partial" if ran_s >= NONE_BELOW_S else "none"


def run_status(on: str | None, off: str | None, tz: str, buckets: Buckets, step: float, now: float) -> dict | None:
    """The window to show now and how it went.

    Before today's window opens it's "waiting", with yesterday's result; inside it,
    "running"; after it, "complete", "partial" or "none".
    """
    ws = windows(on, off, tz, now)
    if not ws:
        return None
    thr = threshold_kw(buckets)
    yesterday, today = ws
    # A window that crosses midnight may still be open from yesterday.
    current = today if now >= today["start"] else yesterday
    ran = run_seconds(buckets, step, thr, current["start"], min(now, current["end"]))
    scheduled = current["end"] - current["start"]
    out = {
        "window_date": current["date"], "start": current["start"], "end": current["end"],
        "scheduled_min": round(scheduled / 60), "ran_min": round(ran / 60), "threshold_kw": round(thr, 3),
    }
    if now < current["end"]:
        return {**out, "status": "running"}
    if current is yesterday and now < today["start"]:
        # Between yesterday's window and today's: show yesterday's result while waiting.
        return {**out, "status": "waiting", "last_result": level(ran, scheduled)}
    return {**out, "status": level(ran, scheduled)}
