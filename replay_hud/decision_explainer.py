#!/usr/bin/env python3
"""
Replay HUD decision timeline — presentation layer only.

Strategy rules come from the GitHub bot (orb_backtest_core, orb_strategy,
orb_schedule). Skip reasons delegate to replay_hud.bot_bridge.session_skip_reason().
"""

from __future__ import annotations

from datetime import date, datetime, time as dt_time
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

ET = ZoneInfo("America/New_York")


def _fmt_num(n: float, decimals: int = 1) -> str:
    return f"{n:,.{decimals}f}"


def _fmt_hhmm(hhmm: tuple[int, int]) -> str:
    h, m = hhmm
    suffix = "AM" if h < 12 else "PM"
    hour = h % 12 or 12
    if m:
        return f"{hour}:{m:02d} {suffix}"
    return f"{hour} {suffix}"


def _fmt_bar_time(ts) -> str:
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize(ET)
    else:
        t = t.tz_convert(ET)
    h = t.hour % 12 or 12
    return f"{h}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'} ET"


def _at_time(d: datetime, hhmm: tuple[int, int]) -> datetime:
    return d.replace(hour=hhmm[0], minute=hhmm[1], second=0, microsecond=0)


def _in_window(d: datetime, start: tuple[int, int], end: tuple[int, int]) -> bool:
    return _at_time(d, start) <= d < _at_time(d, end)


def _is_entry_bar_close(ts: datetime, entry_tf: int) -> bool:
    mins = ts.hour * 60 + ts.minute
    if mins < 10 * 60:
        return False
    session_mins = mins - (9 * 60 + 30)
    return session_mins >= 0 and session_mins % entry_tf == 0


def explain_session_decision(
    session_date: date,
    day_df: pd.DataFrame,
    legs: list[Any],
    *,
    entry_tf: int = 15,
    engine_cfg=None,
) -> dict[str, str]:
    """Return brief plain-English explanation of why the bot traded or sat out."""
    import orb_config as config
    from orb_backtest_core import instrument_spec
    from orb_backtest_data import is_trading_session_day
    from orb_window import orb_window_label
    from orb_strategy import (
        classify_entry_bar,
        min_orb_floor_pts,
        orb_range_too_thin,
        volume_ok,
    )

    tick = instrument_spec("MNQ")["tick_size"]
    buf_ticks = int(getattr(config, "BREAKOUT_BUFFER_TICKS", 0))
    buf_pts = buf_ticks * tick
    orb_start = tuple(config.ORB_START)
    orb_end = tuple(config.ORB_END)
    orb_label = orb_window_label(orb_start, orb_end)
    entry_start = tuple(config.ORB_END)
    entry_end = tuple(config.PRIMARY_ENTRY_END)
    avoid_wed = bool(config.AVOID_WEDNESDAY)
    dir_filter = bool(getattr(config, "DIR_FILTER", False))
    min_orb = float(getattr(config, "MIN_ORB_RANGE", 0) or 0)
    min_orb_pct = float(getattr(config, "MIN_ORB_PCT", 0) or 0)

    weekday = session_date.strftime("%A")

    if session_date.weekday() >= 5:
        return _pack(
            "skipped",
            "Weekend — no session",
            "The bot only trades Monday–Friday RTH sessions.",
            "Weekend filter",
        )

    data_cfg = getattr(engine_cfg, "data", None) if engine_cfg else None
    if data_cfg and not is_trading_session_day(session_date, data_cfg):
        return _pack(
            "skipped",
            "Market holiday — no session",
            "NYSE holiday rule: the bot stays flat on full market closures.",
            "Holiday calendar",
        )

    if avoid_wed and session_date.weekday() == 2:
        return _pack(
            "skipped",
            "Wednesday — bot sits out",
            "Avoid-Wednesday rule is on; the bot does not trade midweek sessions.",
            "Avoid Wednesday",
        )

    if day_df.empty:
        return _pack(
            "skipped",
            "No RTH bars for this date",
            "There is no 9:30–4:00 data to evaluate.",
            "Data filter",
        )

    orb_bars = day_df[
        day_df["datetime"].dt.time.map(
            lambda t: dt_time(orb_start[0], orb_start[1]) <= t < dt_time(orb_end[0], orb_end[1])
        )
    ]
    if orb_bars.empty:
        return _pack(
            "no_trade",
            "No ORB could form",
            f"Missing {orb_label} bars, so the opening range never completed.",
            "ORB window",
        )

    orb_high = float(orb_bars["high"].max())
    orb_low = float(orb_bars["low"].min())
    orb_close = float(orb_bars.iloc[-1]["close"])
    orb_range = orb_high - orb_low
    mid = orb_low + orb_range * 0.5
    long_bias = orb_close > mid
    bias_word = "LONG" if long_bias else "SHORT"

    floor = min_orb_floor_pts(
        orb_close,
        min_pts=min_orb if min_orb > 0 else None,
        min_pct=min_orb_pct if min_orb_pct > 0 else None,
    )
    if orb_range_too_thin(
        orb_range,
        reference_price=orb_close,
        min_pct=min_orb_pct if min_orb_pct > 0 else None,
    ):
        floor_txt = _fmt_num(floor, 1) if floor else "minimum"
        return _pack(
            "no_trade",
            "ORB too small — session skipped",
            f"ORB range was {_fmt_num(orb_range, 1)} pts, below the {_fmt_num(floor, 1) if floor else floor_txt} pt floor. "
            "Min-ORB rule drops thin opening ranges.",
            "Min ORB range",
        )

    entries = [l for l in legs if getattr(l, "side", None) == "entry"]
    if entries:
        ent = entries[0]
        tag = (getattr(ent, "tag", "") or "").upper()
        is_long = "L" in tag
        side = "LONG" if is_long else "SHORT"
        when = _fmt_bar_time(ent.dt)
        level = "high" if is_long else "low"
        broke = "above" if is_long else "below"

        body = (
            f"At {when}, a {entry_tf}m bar closed {broke} ORB {level} "
            f"by at least {buf_ticks} ticks ({_fmt_num(buf_pts, 2)} pts) — the breakout entry rule."
        )
        if dir_filter:
            body += (
                f" Direction filter: ORB closed {'above' if long_bias else 'below'} midpoint "
                f"→ {bias_word} bias, so only {bias_word.lower()}s were allowed."
            )
        else:
            body += " Direction filter is off, so either side was allowed."

        body += (
            f" Stop placed at ORB {'low' if is_long else 'high'}; "
            f"max {config.MAX_TRADES_DAY} trade per day."
        )
        return _pack("traded", f"Took a {side} at {when}", body, "15m ORB breakout")

    # No trade — scan 15m entry bars in the window
    completed: list[dict] = []
    bias_blocked = 0

    for _, row in day_df.iterrows():
        ts: datetime = row["datetime"]
        if not _is_entry_bar_close(ts, entry_tf):
            continue
        if not _in_window(ts, entry_start, entry_end):
            continue

        close = float(row["close"])
        completed.append({"time": ts, "close": close, "volume": float(row.get("volume", 0) or 0)})

        _, reason = classify_entry_bar(
            close, orb_high, orb_low, long_bias,
            False, None,
            tick_size=tick,
            breakout_buffer_ticks=buf_ticks,
        )
        if reason in ("bias_blocks_long", "bias_blocks_short"):
            bias_blocked += 1

        prior_vols = [b["volume"] for b in completed[:-1]]
        if not volume_ok(completed[-1]["volume"], prior_vols):
            return _pack(
                "no_trade",
                "Volume too light on breakout bar",
                f"A {entry_tf}m setup at {_fmt_bar_time(ts)} failed the volume filter "
                "(bar volume must beat recent average).",
                "Volume filter",
            )

    if bias_blocked:
        allowed = "long" if long_bias else "short"
        return _pack(
            "no_trade",
            f"Breakouts against {bias_word} bias",
            f"{bias_blocked} {entry_tf}m bar(s) closed beyond the ORB the wrong way. "
            f"Direction filter only allows {allowed} trades when ORB bias is {bias_word} "
            f"(ORB closed {'above' if long_bias else 'below'} midpoint). "
            f"No valid {allowed} breakout before {_fmt_hhmm(entry_end)}.",
            "Direction filter",
        )

    window_end = _fmt_hhmm(entry_end)
    return _pack(
        "no_trade",
        f"No {entry_tf}m breakout through ORB",
        f"From {_fmt_hhmm(entry_start)} to {window_end}, "
        f"price never closed beyond ORB high/low by {buf_ticks} ticks ({_fmt_num(buf_pts, 2)} pts) "
        f"on a {entry_tf}m bar. ORB bias was {bias_word}.",
        "15m ORB breakout",
    )


def _pack(outcome: str, headline: str, body: str, rule: str) -> dict[str, str]:
    return {
        "outcome": outcome,
        "headline": headline,
        "body": body,
        "rule": rule,
    }


def _bar_unix(ts) -> int:
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize(ET)
    else:
        t = t.tz_convert(ET)
    return int(t.timestamp())


def _session_skip_reason(
    session_date: date,
    day_df: pd.DataFrame,
    *,
    engine_cfg=None,
    orb_range: float | None = None,
    orb_close: float | None = None,
    min_orb: float = 0,
    min_orb_pct: float = 0,
) -> str | None:
    from replay_hud.bot_bridge import session_skip_reason

    return session_skip_reason(
        session_date,
        day_df,
        engine_cfg=engine_cfg,
        orb_range=orb_range,
        orb_close=orb_close,
    )


def build_entry_checks(
    session_date: date,
    day_df: pd.DataFrame,
    legs: list[Any],
    *,
    entry_tf: int = 15,
    engine_cfg=None,
) -> list[dict[str, Any]]:
    """Per 15m entry-bar verdicts for chart wicks + session log."""
    import orb_config as config
    from orb_backtest_core import instrument_spec
    from orb_strategy import classify_entry_bar

    tick = instrument_spec("MNQ")["tick_size"]
    buf_ticks = int(getattr(config, "BREAKOUT_BUFFER_TICKS", 0))
    buf_pts = buf_ticks * tick
    orb_end = tuple(config.ORB_END)
    entry_start = tuple(config.ORB_END)
    entry_end = tuple(config.PRIMARY_ENTRY_END)
    dir_filter = bool(getattr(config, "DIR_FILTER", False))
    min_orb = float(getattr(config, "MIN_ORB_RANGE", 0) or 0)
    min_orb_pct = float(getattr(config, "MIN_ORB_PCT", 0) or 0)

    orb_bars = day_df[
        day_df["datetime"].dt.time.map(
            lambda t: dt_time(config.ORB_START[0], config.ORB_START[1])
            <= t
            < dt_time(orb_end[0], orb_end[1])
        )
    ]
    orb_high = float(orb_bars["high"].max()) if not orb_bars.empty else None
    orb_low = float(orb_bars["low"].min()) if not orb_bars.empty else None
    orb_close = float(orb_bars.iloc[-1]["close"]) if not orb_bars.empty else None
    orb_range = (orb_high - orb_low) if orb_high is not None and orb_low is not None else None
    long_bias = bool(orb_close > (orb_low + orb_range * 0.5)) if orb_range and orb_close else False
    bias_word = "LONG" if long_bias else "SHORT"
    long_trig = (orb_high + buf_pts) if orb_high is not None else None
    short_trig = (orb_low - buf_pts) if orb_low is not None else None

    skip = _session_skip_reason(
        session_date,
        day_df,
        engine_cfg=engine_cfg,
        orb_range=orb_range,
        orb_close=orb_close,
        min_orb=min_orb,
        min_orb_pct=min_orb_pct,
    )
    if skip:
        return []

    entry_bar_time: int | None = None
    entry_is_long: bool | None = None
    for leg in legs:
        if getattr(leg, "side", None) != "entry":
            continue
        entry_bar_time = _bar_unix(leg.dt)
        entry_is_long = "L" in (getattr(leg, "tag", "") or "").upper()
        break

    checks: list[dict[str, Any]] = []
    for _, row in day_df.iterrows():
        ts: datetime = row["datetime"]
        if not _is_entry_bar_close(ts, entry_tf):
            continue

        t = _bar_unix(ts)
        close = float(row["close"])
        in_window = _in_window(ts, entry_start, entry_end)

        if orb_high is None or orb_low is None:
            checks.append({
                "time": t,
                "close": close,
                "verdict": "no_orb",
                "message": f"{entry_tf}m entry bar — ORB never formed.",
            })
            continue

        if not in_window:
            checks.append({
                "time": t,
                "close": close,
                "verdict": "outside_window",
                "message": (
                    f"{entry_tf}m close {_fmt_num(close)} — after entry window "
                    f"(ends {_fmt_hhmm(entry_end)}), not evaluated."
                ),
            })
            continue

        if entry_bar_time == t:
            side = "LONG" if entry_is_long else "SHORT"
            checks.append({
                "time": t,
                "close": close,
                "verdict": "taken_long" if entry_is_long else "taken_short",
                "message": (
                    f"TRADE TAKEN — {side} entry on this {entry_tf}m close ({_fmt_num(close)}). "
                    f"Closed {'above' if entry_is_long else 'below'} ORB "
                    f"{'high' if entry_is_long else 'low'} + {buf_ticks}-tick buffer."
                ),
            })
            continue

        direction, reason = classify_entry_bar(
            close, orb_high, orb_low, long_bias,
            False, None,
            tick_size=tick,
            breakout_buffer_ticks=buf_ticks,
        )

        if direction == "long":
            checks.append({
                "time": t,
                "close": close,
                "verdict": "signal_long",
                "message": (
                    f"LONG signal — {entry_tf}m close {_fmt_num(close)} above ORB high "
                    f"{_fmt_num(long_trig)}."
                ),
            })
            continue
        if direction == "short":
            checks.append({
                "time": t,
                "close": close,
                "verdict": "signal_short",
                "message": (
                    f"SHORT signal — {entry_tf}m close {_fmt_num(close)} below ORB low "
                    f"{_fmt_num(short_trig)}."
                ),
            })
            continue

        if reason == "bias_blocks_long":
            checks.append({
                "time": t,
                "close": close,
                "verdict": "blocked_long",
                "message": (
                    f"No long — close {_fmt_num(close)} broke above ORB high but bias is {bias_word}; "
                    f"direction filter blocks longs."
                ),
            })
            continue
        if reason == "bias_blocks_short":
            checks.append({
                "time": t,
                "close": close,
                "verdict": "blocked_short",
                "message": (
                    f"No short — close {_fmt_num(close)} broke below ORB low but bias is {bias_word}; "
                    f"direction filter blocks shorts."
                ),
            })
            continue

        # inside ORB — show gap to allowed trigger
        if long_bias and long_trig is not None:
            gap = close - long_trig
            checks.append({
                "time": t,
                "close": close,
                "verdict": "inside",
                "message": (
                    f"No long — {entry_tf}m close {_fmt_num(close)} still inside ORB. "
                    f"Need close above {_fmt_num(long_trig)} ({_fmt_num(abs(gap), 1)} pts "
                    f"{'short' if gap < 0 else 'past'}). Wicks don't count — close only."
                ),
            })
        elif short_trig is not None:
            gap = short_trig - close
            checks.append({
                "time": t,
                "close": close,
                "verdict": "inside",
                "message": (
                    f"No short — {entry_tf}m close {_fmt_num(close)} still inside ORB. "
                    f"Need close below {_fmt_num(short_trig)} ({_fmt_num(abs(gap), 1)} pts "
                    f"{'short' if gap > 0 else 'past'}). Wicks don't count — close only."
                ),
            })
        else:
            checks.append({
                "time": t,
                "close": close,
                "verdict": "inside",
                "message": f"No signal — {entry_tf}m close {_fmt_num(close)} inside ORB.",
            })

    return checks


def build_decision_log(
    session_date: date,
    day_df: pd.DataFrame,
    legs: list[Any],
    *,
    entry_tf: int = 15,
    engine_cfg=None,
    trade_explanation: dict[str, str] | None = None,
    orb_high: float | None = None,
    orb_low: float | None = None,
    orb_range: float | None = None,
    long_bias: bool | None = None,
    session_open_time: int = 0,
    orb_end_time: int = 0,
    entry_end_time: int = 0,
) -> list[dict[str, Any]]:
    """Full chronological decision log — every reason a trade was or wasn't taken."""
    import orb_config as config
    from orb_backtest_core import instrument_spec
    from orb_strategy import classify_entry_bar

    tick = instrument_spec("MNQ")["tick_size"]
    buf_ticks = int(getattr(config, "BREAKOUT_BUFFER_TICKS", 0))
    buf_pts = buf_ticks * tick
    entry_start = tuple(config.ORB_END)
    entry_end = tuple(config.PRIMARY_ENTRY_END)
    min_orb = float(getattr(config, "MIN_ORB_RANGE", 0) or 0)
    min_orb_pct = float(getattr(config, "MIN_ORB_PCT", 0) or 0)

    orb_close = None
    if orb_high is not None and orb_low is not None and orb_range is not None:
        orb_bars = day_df[
            day_df["datetime"].dt.time.map(
                lambda t: dt_time(config.ORB_START[0], config.ORB_START[1])
                <= t
                < dt_time(config.ORB_END[0], config.ORB_END[1])
            )
        ]
        if not orb_bars.empty:
            orb_close = float(orb_bars.iloc[-1]["close"])

    skip = _session_skip_reason(
        session_date,
        day_df,
        engine_cfg=engine_cfg,
        orb_range=orb_range,
        orb_close=orb_close,
        min_orb=min_orb,
        min_orb_pct=min_orb_pct,
    )

    bias_word = "LONG" if long_bias else "SHORT"
    long_trig = (orb_high + buf_pts) if orb_high is not None else None
    short_trig = (orb_low - buf_pts) if orb_low is not None else None
    last_chance_times = {(14, 0), (14, 15)}

    entry_bar_time: int | None = None
    entry_is_long: bool | None = None
    entry_bar_dt = None
    for leg in legs:
        if getattr(leg, "side", None) != "entry":
            continue
        entry_bar_time = _bar_unix(leg.dt)
        entry_bar_dt = leg.dt
        entry_is_long = "L" in (getattr(leg, "tag", "") or "").upper()
        break

    log: list[dict[str, Any]] = []

    for note in build_session_notes(
        session_date,
        day_df,
        session_open_time=session_open_time,
        orb_end_time=orb_end_time,
        orb_range=orb_range,
        orb_close=orb_close,
        engine_cfg=engine_cfg,
    ):
        log.append({
            "time": note["time"],
            "kind": "session_skip",
            "verdict": "no_trade",
            "message": note["message"],
        })

    if orb_high is not None and orb_low is not None:
        log.append({
            "time": orb_end_time,
            "kind": "orb_set",
            "verdict": "orb_complete",
            "message": (
                f"ORB set — high {_fmt_num(orb_high)} · low {_fmt_num(orb_low)} · "
                f"range {_fmt_num(orb_range, 1)} pts · {bias_word} bias "
                f"(ORB close {'above' if long_bias else 'below'} midpoint)."
            ),
        })

    if skip == "orb_thin":
        log.sort(key=lambda e: e["time"])
        return log

    for _, row in day_df.iterrows():
        ts: datetime = row["datetime"]
        if not _is_entry_bar_close(ts, entry_tf):
            continue

        t = _bar_unix(ts)
        close = float(row["close"])
        bar_clock = _fmt_bar_time(ts)
        in_window = _in_window(ts, entry_start, entry_end)
        is_last_chance = (ts.hour, ts.minute) in last_chance_times
        lc = "LAST ENTRY CHANCE — " if is_last_chance else ""

        if skip in ("wednesday", "holiday", "weekend"):
            log.append({
                "time": t,
                "kind": "entry_check",
                "verdict": "session_skip",
                "message": (
                    f"{lc}{bar_clock} — no entry check. "
                    f"Session skipped ({skip.replace('_', ' ')})."
                ),
            })
            continue

        if orb_high is None or orb_low is None:
            log.append({
                "time": t,
                "kind": "entry_check",
                "verdict": "no_orb",
                "message": f"{bar_clock} — ORB not ready; no entry evaluation.",
            })
            continue

        if not in_window:
            log.append({
                "time": t,
                "kind": "entry_check",
                "verdict": "outside_window",
                "message": (
                    f"{bar_clock} — {entry_tf}m close {_fmt_num(close)}. "
                    f"Entry window ended at {_fmt_hhmm(entry_end)}; not evaluated."
                ),
            })
            continue

        if entry_bar_time == t:
            side = "LONG" if entry_is_long else "SHORT"
            log.append({
                "time": t,
                "kind": "trade_taken",
                "verdict": "taken_long" if entry_is_long else "taken_short",
                "message": (
                    f"TRADE TAKEN — {side} on {entry_tf}m close {_fmt_num(close)}. "
                    f"Bias {bias_word} · broke ORB {'high' if entry_is_long else 'low'} "
                    f"+ {buf_ticks} ticks ({_fmt_num(buf_pts, 2)} pts)."
                ),
            })
            continue

        if entry_bar_time is not None and t > entry_bar_time:
            direction, _ = classify_entry_bar(
                close, orb_high, orb_low, long_bias,
                False, None, tick_size=tick, breakout_buffer_ticks=buf_ticks,
            )
            if direction:
                log.append({
                    "time": t,
                    "kind": "entry_check",
                    "verdict": "ignored_after_trade",
                    "message": (
                        f"{lc}{bar_clock} — {direction.upper()} breakout on {entry_tf}m close "
                        f"{_fmt_num(close)} ignored. Already in/traded since "
                        f"{_fmt_bar_time(entry_bar_dt)} (max {config.MAX_TRADES_DAY} trade/day)."
                    ),
                })
            else:
                log.append({
                    "time": t,
                    "kind": "entry_check",
                    "verdict": "after_trade",
                    "message": (
                        f"{bar_clock} — no new entry. Trade already taken at "
                        f"{_fmt_bar_time(entry_bar_dt)}."
                    ),
                })
            continue

        direction, reason = classify_entry_bar(
            close, orb_high, orb_low, long_bias,
            False, None, tick_size=tick, breakout_buffer_ticks=buf_ticks,
        )

        if direction == "long":
            log.append({
                "time": t,
                "kind": "entry_check",
                "verdict": "signal_long",
                "message": (
                    f"{lc}{bar_clock} — LONG entry qualifies (bias {bias_word}). "
                    f"{entry_tf}m close {_fmt_num(close)} above trigger {_fmt_num(long_trig)}."
                ),
            })
            continue
        if direction == "short":
            log.append({
                "time": t,
                "kind": "entry_check",
                "verdict": "signal_short",
                "message": (
                    f"{lc}{bar_clock} — SHORT entry qualifies (bias {bias_word}). "
                    f"{entry_tf}m close {_fmt_num(close)} below trigger {_fmt_num(short_trig)}."
                ),
            })
            continue

        if reason == "bias_blocks_long":
            log.append({
                "time": t,
                "kind": "entry_check",
                "verdict": "blocked_long",
                "message": (
                    f"{lc}{bar_clock} — no long. Close {_fmt_num(close)} broke ORB high "
                    f"but bias is {bias_word}; direction filter blocks longs."
                ),
            })
            continue
        if reason == "bias_blocks_short":
            log.append({
                "time": t,
                "kind": "entry_check",
                "verdict": "blocked_short",
                "message": (
                    f"{lc}{bar_clock} — no short. Close {_fmt_num(close)} broke ORB low "
                    f"but bias is {bias_word}; direction filter blocks shorts."
                ),
            })
            continue

        # Inside ORB — bias-specific messaging
        near_thresh = 40.0
        if long_bias and long_trig is not None:
            gap = long_trig - close
            near = 0 < gap <= near_thresh
            log.append({
                "time": t,
                "kind": "entry_check",
                "verdict": "near_long" if near else "inside_long",
                "message": (
                    f"{lc}{bar_clock} — no long (bias {bias_word}). {entry_tf}m close "
                    f"{_fmt_num(close)} did not close above {_fmt_num(long_trig)} "
                    f"({_fmt_num(gap, 1)} pts below trigger)."
                    + (" 5m may look strong but only the 15m close counts." if near else "")
                    + " Wicks do not count."
                ),
            })
        elif short_trig is not None:
            gap = close - short_trig
            near = 0 < gap <= near_thresh
            log.append({
                "time": t,
                "kind": "entry_check",
                "verdict": "near_short" if near else "inside_short",
                "message": (
                    f"{lc}{bar_clock} — no short (bias {bias_word}). {entry_tf}m close "
                    f"{_fmt_num(close)} did not close below {_fmt_num(short_trig)} "
                    f"({_fmt_num(gap, 1)} pts above trigger)."
                    + (" 5m may look broken out but only the 15m close counts." if near else "")
                    + " Wicks do not count."
                ),
            })
        else:
            log.append({
                "time": t,
                "kind": "entry_check",
                "verdict": "inside",
                "message": f"{lc}{bar_clock} — no signal. {entry_tf}m close {_fmt_num(close)} inside ORB.",
            })

    if entry_bar_time is None and not skip:
        for note in build_session_close_note(
            session_date,
            day_df,
            legs,
            entry_end_time=entry_end_time,
            entry_tf=entry_tf,
            engine_cfg=engine_cfg,
            trade_explanation=trade_explanation,
        ):
            log.append({
                "time": note["time"],
                "kind": "day_summary",
                "verdict": "no_trade_summary",
                "message": note["message"],
            })
        if not any(e["verdict"] == "no_trade_summary" for e in log):
            log.append({
                "time": entry_end_time,
                "kind": "day_summary",
                "verdict": "window_closed",
                "message": (
                    f"ENTRY WINDOW CLOSED ({_fmt_hhmm(entry_end)}) — no trade taken. "
                    f"Bias was {bias_word}."
                ),
            })

    log.sort(key=lambda e: e["time"])
    return log


def build_session_notes(
    session_date: date,
    day_df: pd.DataFrame,
    *,
    session_open_time: int,
    orb_end_time: int,
    orb_range: float | None,
    orb_close: float | None,
    engine_cfg=None,
) -> list[dict[str, Any]]:
    """One-shot session-level notes (Wednesday sit-out, thin ORB, etc.)."""
    import orb_config as config
    from orb_strategy import min_orb_floor_pts

    min_orb = float(getattr(config, "MIN_ORB_RANGE", 0) or 0)
    min_orb_pct = float(getattr(config, "MIN_ORB_PCT", 0) or 0)
    skip = _session_skip_reason(
        session_date,
        day_df,
        engine_cfg=engine_cfg,
        orb_range=orb_range,
        orb_close=orb_close,
        min_orb=min_orb,
        min_orb_pct=min_orb_pct,
    )
    # Calendar skips log at session open; ORB-thin logs once ORB completes (ORB_END bar).
    early_skip = skip in ("wednesday", "holiday", "weekend")
    note_time = session_open_time if early_skip else orb_end_time

    notes: list[dict[str, Any]] = []
    if skip == "wednesday":
        notes.append({
            "time": note_time,
            "type": "no_trade",
            "message": "NO TRADE — Wednesday sit-out (Avoid Wednesday rule).",
        })
    elif skip == "holiday":
        notes.append({
            "time": note_time,
            "type": "no_trade",
            "message": "NO TRADE — NYSE holiday (market closed).",
        })
    elif skip == "weekend":
        notes.append({
            "time": note_time,
            "type": "no_trade",
            "message": "NO TRADE — weekend (no RTH session).",
        })
    elif skip == "orb_thin" and orb_range is not None:
        floor = min_orb_floor_pts(
            orb_close or 0,
            min_pts=min_orb if min_orb > 0 else None,
            min_pct=min_orb_pct if min_orb_pct > 0 else None,
        )
        floor_txt = _fmt_num(floor, 1) if floor else "minimum"
        notes.append({
            "time": note_time,
            "type": "no_trade",
            "message": (
                f"NO TRADE — ORB range {_fmt_num(orb_range, 1)} pts below "
                f"{floor_txt} pt minimum (thin ORB filter)."
            ),
        })
    return notes


def build_session_close_note(
    session_date: date,
    day_df: pd.DataFrame,
    legs: list[Any],
    *,
    entry_end_time: int,
    entry_tf: int = 15,
    engine_cfg=None,
    trade_explanation: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """End-of-entry-window summary when the bot never took a trade."""
    entries = [l for l in legs if getattr(l, "side", None) == "entry"]
    if entries:
        return []

    import orb_config as config
    from orb_strategy import min_orb_floor_pts

    min_orb = float(getattr(config, "MIN_ORB_RANGE", 0) or 0)
    min_orb_pct = float(getattr(config, "MIN_ORB_PCT", 0) or 0)
    orb_bars = day_df[
        day_df["datetime"].dt.time.map(
            lambda t: dt_time(config.ORB_START[0], config.ORB_START[1])
            <= t
            < dt_time(config.ORB_END[0], config.ORB_END[1])
        )
    ]
    orb_close = float(orb_bars.iloc[-1]["close"]) if not orb_bars.empty else None
    orb_range = None
    if not orb_bars.empty:
        orb_range = float(orb_bars["high"].max() - orb_bars["low"].min())

    skip = _session_skip_reason(
        session_date,
        day_df,
        engine_cfg=engine_cfg,
        orb_range=orb_range,
        orb_close=orb_close,
        min_orb=min_orb,
        min_orb_pct=min_orb_pct,
    )
    if skip in ("wednesday", "holiday", "weekend", "no_data"):
        return []

    exp = trade_explanation or explain_session_decision(
        session_date, day_df, legs, entry_tf=entry_tf, engine_cfg=engine_cfg,
    )
    if exp.get("outcome") != "no_trade":
        return []

    entry_end = tuple(config.PRIMARY_ENTRY_END)
    buf_ticks = int(getattr(config, "BREAKOUT_BUFFER_TICKS", 0))

    if exp.get("rule") == "Direction filter":
        msg = (
            f"NO TRADE — no valid {entry_tf}m entry before {_fmt_hhmm(entry_end)}. "
            f"{exp['body']}"
        )
    else:
        msg = (
            f"NO TRADE — no {entry_tf}m bar closed outside ORB high/low "
            f"(+{buf_ticks} ticks) before {_fmt_hhmm(entry_end)}. "
            f"{exp['body']}"
        )

    return [{
        "time": entry_end_time,
        "type": "no_trade_summary",
        "message": msg,
    }]