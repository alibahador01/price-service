"""
scheduler.py
تولید زمان‌بندی روزانه پیام‌های کانال — فقط منطق خالص.
بدون شبکه و بدون I/O.

این فایل فقط تعیین می‌کند «کِی» پیام‌های کانال ارسال شوند.
"""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

DEFAULT_TIMEZONE = "Asia/Tehran"

SCHEDULE_VERSION = 3

# پنج job مجاز برای انتشار روزانه
JOB_COUNTS: Dict[str, int] = {
    "big_list": 1,
    "small_list": 1,
    "arbitrage": 1,
    "whale_alert": 1,
    "market_pulse": 1,
}

# بازه‌های ارسال روزانه به دقیقه از نیمه‌شب محلی
DAILY_SEND_WINDOWS_MINUTES: List[Tuple[int, int]] = [
    (13 * 60, 16 * 60),  # 13:00–16:00
    (17 * 60, 20 * 60),  # 17:00–20:00
    (21 * 60, 25 * 60),  # 21:00–01:00 روز بعد
]

# ظرفیت هر بازه؛ جمعش باید دقیقاً برابر مجموع JOB_COUNTS باشد
DAILY_SEND_WINDOW_CAPACITY: List[int] = [2, 1, 2]

GLOBAL_MIN_GAP_MINUTES = 30

# شناسه قدیمی؛ عمداً زمان‌بندی نمی‌شود
GOODNIGHT_JOB = "goodnight"

# --- تنظیمات قدیمی برای سازگاری؛ در منطق جدید استفاده نمی‌شوند ---
MIN_SPACING_MINUTES: Dict[str, int] = {
    "small_list": 120,
    "big_list": 300,
    "crypto_intel": 300,
    "market_pulse": 300,
    "whale_alert": 300,
    "arbitrage": 300,
}
ACTIVE_WINDOW_START_MIN = 11 * 60
ACTIVE_WINDOW_END_MIN = 26 * 60


def _total_job_occurrences() -> int:
    total = 0
    for job, count in JOB_COUNTS.items():
        if not isinstance(job, str) or not job:
            raise ValueError("JOB_COUNTS contains an invalid job name")
        if not isinstance(count, int) or count < 0:
            raise ValueError(f"JOB_COUNTS[{job!r}] must be a non-negative integer")
        total += count
    return total


def _validate_schedule_config() -> None:
    if len(DAILY_SEND_WINDOWS_MINUTES) != len(DAILY_SEND_WINDOW_CAPACITY):
        raise ValueError(
            "DAILY_SEND_WINDOWS_MINUTES and DAILY_SEND_WINDOW_CAPACITY "
            "must have the same length"
        )

    for start, end in DAILY_SEND_WINDOWS_MINUTES:
        if not isinstance(start, int) or not isinstance(end, int) or end <= start:
            raise ValueError("invalid daily send window")

    for capacity in DAILY_SEND_WINDOW_CAPACITY:
        if not isinstance(capacity, int) or capacity < 0:
            raise ValueError("window capacity must be a non-negative integer")

    if sum(DAILY_SEND_WINDOW_CAPACITY) != _total_job_occurrences():
        raise ValueError(
            "sum(DAILY_SEND_WINDOW_CAPACITY) must equal "
            "sum(JOB_COUNTS.values())"
        )


def _segment_pick(rng: random.Random, seg_start: float, seg_end: float) -> int:
    span = seg_end - seg_start
    margin = min(span * 0.15, 20.0)

    if span - 2 * margin <= 1:
        return round((seg_start + seg_end) / 2.0)

    return round(rng.uniform(seg_start + margin, seg_end - margin))


def _enforce_global_min_gap(
    entries: List[Tuple[str, int]],
    min_gap: int,
) -> List[Tuple[str, int]]:
    ordered = sorted(entries, key=lambda item: item[1])
    adjusted: List[Tuple[str, int]] = []
    last_time: Optional[int] = None

    for job, minute in ordered:
        current = minute
        if last_time is not None:
            current = max(current, last_time + min_gap)

        adjusted.append((job, current))
        last_time = current

    return adjusted


def generate_minute_offsets(
    local_date: date,
    seed_extra: str = "",
) -> Dict[str, List[int]]:
    _validate_schedule_config()

    rng = random.Random(
        "{}|{}|schedule-v{}".format(
            local_date.isoformat(),
            seed_extra,
            SCHEDULE_VERSION,
        )
    )

    jobs: List[str] = []
    for job in sorted(JOB_COUNTS):
        jobs.extend([job] * JOB_COUNTS[job])

    rng.shuffle(jobs)

    offsets: Dict[str, List[int]] = {job: [] for job in JOB_COUNTS}
    cursor = 0

    for (win_start, win_end), capacity in zip(
        DAILY_SEND_WINDOWS_MINUTES,
        DAILY_SEND_WINDOW_CAPACITY,
    ):
        if capacity == 0:
            continue

        window_jobs = jobs[cursor:cursor + capacity]
        cursor += capacity

        segment_span = (win_end - win_start) / float(capacity)
        picks: List[Tuple[str, int]] = []

        for slot_index, job in enumerate(window_jobs):
            seg_start = win_start + slot_index * segment_span
            seg_end = win_start + (slot_index + 1) * segment_span
            picks.append((job, _segment_pick(rng, seg_start, seg_end)))

        if len(picks) > 1:
            picks = _enforce_global_min_gap(picks, GLOBAL_MIN_GAP_MINUTES)

        for job, minute in picks:
            offsets[job].append(minute)

    for job in offsets:
        offsets[job].sort()

    return offsets


def _minute_offset_to_datetime(
    local_date: date,
    minute_offset: int,
    tz: Any,
) -> datetime:
    base = datetime(
        local_date.year,
        local_date.month,
        local_date.day,
        tzinfo=tz,
    )
    return base + timedelta(minutes=minute_offset)


def build_schedule_state(
    local_date: date,
    tz_name: str = DEFAULT_TIMEZONE,
    seed_extra: str = "",
) -> Dict[str, Any]:
    if ZoneInfo is None:
        raise RuntimeError("zoneinfo unavailable on this Python runtime")

    tz = ZoneInfo(tz_name)
    offsets = generate_minute_offsets(local_date, seed_extra=seed_extra)

    jobs: Dict[str, List[Dict[str, Any]]] = {}

    for job in sorted(JOB_COUNTS):
        minutes = offsets.get(job)
        expected = JOB_COUNTS[job]

        if minutes is None or len(minutes) != expected:
            raise RuntimeError(f"invalid generated offsets for job {job!r}")

        jobs[job] = [
            {
                "time": _minute_offset_to_datetime(local_date, minute, tz).isoformat(),
                "sent": False,
            }
            for minute in minutes
        ]

    return {
        "version": SCHEDULE_VERSION,
        "date": local_date.isoformat(),
        "timezone": tz_name,
        "jobs": jobs,
    }


def _is_valid_schedule_state(
    state: Any,
    local_date: date,
) -> bool:
    if not isinstance(state, dict):
        return False

    if state.get("date") != local_date.isoformat():
        return False

    if state.get("version") != SCHEDULE_VERSION:
        return False

    jobs = state.get("jobs")
    if not isinstance(jobs, dict):
        return False

    if set(jobs) != set(JOB_COUNTS):
        return False

    for job, count in JOB_COUNTS.items():
        occurrences = jobs.get(job)

        if not isinstance(occurrences, list) or len(occurrences) != count:
            return False

        for occurrence in occurrences:
            if not isinstance(occurrence, dict):
                return False
            if not isinstance(occurrence.get("time"), str):
                return False
            if not isinstance(occurrence.get("sent"), bool):
                return False

            try:
                datetime.fromisoformat(occurrence["time"])
            except (TypeError, ValueError):
                return False

    return True


def get_or_create_today_schedule(
    stored_state: Optional[Dict[str, Any]],
    local_date: date,
    tz_name: str = DEFAULT_TIMEZONE,
    seed_extra: str = "",
) -> Dict[str, Any]:
    same_day = (
        isinstance(stored_state, dict)
        and stored_state.get("date") == local_date.isoformat()
    )

    if _is_valid_schedule_state(stored_state, local_date):
        return stored_state

    fresh = build_schedule_state(
        local_date,
        tz_name=tz_name,
        seed_extra=seed_extra,
    )

    if same_day and isinstance(stored_state, dict):
        old_jobs = stored_state.get("jobs")

        if isinstance(old_jobs, dict):
            for job, count in JOB_COUNTS.items():
                old_occurrences = old_jobs.get(job)

                if not isinstance(old_occurrences, list):
                    continue

                sent_count = sum(
                    1
                    for item in old_occurrences
                    if isinstance(item, dict) and item.get("sent") is True
                )

                for index in range(min(sent_count, count)):
                    fresh["jobs"][job][index]["sent"] = True

    return fresh


def due_jobs(
    schedule_state: Dict[str, Any],
    now: datetime,
) -> List[Tuple[str, int]]:
    due: List[Tuple[str, int, datetime]] = []

    jobs = schedule_state.get("jobs", {})
    if not isinstance(jobs, dict):
        return []

    for job, occurrences in jobs.items():
        if job not in JOB_COUNTS:
            continue

        if not isinstance(occurrences, list):
            continue

        for index, occurrence in enumerate(occurrences):
            if not isinstance(occurrence, dict):
                continue

            if occurrence.get("sent"):
                continue

            try:
                occurrence_time = datetime.fromisoformat(occurrence["time"])
            except (KeyError, TypeError, ValueError):
                continue

            now_for_compare = now

            if occurrence_time.tzinfo is None and now_for_compare.tzinfo is not None:
                occurrence_time = occurrence_time.replace(tzinfo=now_for_compare.tzinfo)
            elif occurrence_time.tzinfo is not None and now_for_compare.tzinfo is None:
                now_for_compare = now_for_compare.replace(tzinfo=occurrence_time.tzinfo)

            if occurrence_time <= now_for_compare:
                due.append((job, index, occurrence_time))

    due.sort(key=lambda item: item[2])

    return [(job, index) for job, index, _ in due]


def mark_sent(
    schedule_state: Dict[str, Any],
    job: str,
    index: int,
) -> None:
    try:
        schedule_state["jobs"][job][index]["sent"] = True
    except (KeyError, IndexError, TypeError):
        pass
