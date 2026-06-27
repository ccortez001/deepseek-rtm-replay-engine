"""
Single gateway to the GitHub ORB bot — replay code must import bot logic only through here.

No local copies of strategy rules. Trading truth: orb_backtest_core.run_backtest().
Policy truth: hud_execution_logic() after force_orb_import() (pinned to bot repo VERSION).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from replay_hud.orb_loader import force_orb_import, orb_root_from_paths

_GITHUB_DEFAULT = Path(r"C:\Users\Trader\Documents\GitHub\ORB-trading-Bot")


def bootstrap(paths: dict | None = None, *, orb_root: Path | None = None) -> dict[str, Any]:
    """Load verified bot modules from paths.json orb_bot_root (purges stale clones)."""
    root = orb_root or orb_root_from_paths(paths or {})
    return force_orb_import(root)


def policy_snapshot() -> dict[str, Any]:
    """Canonical live bot settings — same as dashboard / paper compare."""
    from orb_hud_logic import hud_execution_logic

    return hud_execution_logic()


def repo_root_from_engine(engine_cfg) -> Path | None:
    data = getattr(engine_cfg, "data", None) if engine_cfg else None
    raw = getattr(data, "repo_root", None) if data else None
    return Path(raw) if raw else None


def session_skip_reason(
    session_date: date,
    day_df,
    *,
    engine_cfg=None,
    orb_range: float | None = None,
    orb_close: float | None = None,
) -> str | None:
    """Why the bot would not trade — delegates to orb_schedule + orb_strategy only."""
    import orb_config as config
    from orb_backtest_data import is_trading_session_day
    from orb_schedule import is_trading_day_on
    from orb_strategy import orb_range_too_thin

    repo = repo_root_from_engine(engine_cfg)

    if session_date.weekday() >= 5:
        return "weekend"
    if day_df.empty:
        return "no_data"

    data_cfg = getattr(engine_cfg, "data", None) if engine_cfg else None
    if data_cfg and not is_trading_session_day(session_date, data_cfg):
        return "holiday"

    if not is_trading_day_on(session_date, repo_root=repo):
        if session_date.weekday() == 2 and config.AVOID_WEDNESDAY:
            return "wednesday"
        return "holiday"

    if orb_range is not None and orb_range_too_thin(
        orb_range,
        reference_price=orb_close,
    ):
        return "orb_thin"
    return None


def compute_session_orb(
    bars: list[dict[str, Any]],
    session_date: date,
) -> dict[str, Any]:
    """ORB high/low/range — same rules as orb_backtest_core / live HUD."""
    from orb_hud_logic import resolve_session_orb
    from orb_strategy import finalize_orb

    raw = resolve_session_orb(bars, session_date)
    hi = float(raw.get("high") or 0)
    lo = float(raw.get("low") or 0)
    if hi <= 0 or lo <= 0 or hi <= lo:
        return {
            "high": None,
            "low": None,
            "range": None,
            "close": None,
            "long_bias": None,
            "done": False,
            "source": raw.get("source"),
        }
    import orb_config as config
    from datetime import datetime, time as dt_time
    from zoneinfo import ZoneInfo

    et = ZoneInfo("America/New_York")
    orb_bars = [
        b for b in bars
        if datetime.fromtimestamp(int(b["time"]), tz=et).date() == session_date
        and dt_time(config.ORB_START[0], config.ORB_START[1])
        <= datetime.fromtimestamp(int(b["time"]), tz=et).time()
        < dt_time(config.ORB_END[0], config.ORB_END[1])
    ]
    orb_close = float(orb_bars[-1]["close"]) if orb_bars else hi
    fin = finalize_orb(hi, lo, orb_close)
    return {
        "high": hi,
        "low": lo,
        "range": float(fin["range"]),
        "close": orb_close,
        "long_bias": bool(fin["long_bias"]),
        "done": bool(raw.get("done")),
        "source": raw.get("source"),
    }


def run_session_backtest(day_df, *, entry_tf: int, capital: float, engine_cfg):
    """Execute one session through the bot replay engine."""
    from orb_backtest_core import run_backtest

    return run_backtest(day_df, "MNQ", entry_tf, capital, engine_cfg=engine_cfg)


def orb_complete_bar_time(
    bars: list[dict[str, Any]],
    session_date: date | None = None,
) -> int | None:
    """First 5m bar open at or after ORB_END — matches orb_backtest_core finalize."""
    import orb_config as config
    from datetime import datetime, time as dt_time
    from zoneinfo import ZoneInfo

    if not bars:
        return None
    et = ZoneInfo("America/New_York")
    orb_end = dt_time(config.ORB_END[0], config.ORB_END[1])
    for bar in sorted(bars, key=lambda b: int(b.get("time") or 0)):
        ts = int(bar.get("time") or 0)
        if ts <= 0:
            continue
        dt = datetime.fromtimestamp(ts, tz=et)
        if session_date is not None and dt.date() != session_date:
            continue
        if dt.time() >= orb_end:
            return ts
    return None


def build_replay_chart_annotations(
    legs: list[Any],
    bars: list[dict[str, Any]],
    session_date: date,
) -> dict[str, Any]:
    """Chart markers + price lines from GitHub bot modules (dashboard parity)."""
    from orb_backtest_chart import (
        _dt_unix,
        _trade_windows,
        build_trade_details,
        chart_stop_label,
        compute_orb_from_bars,
        resolve_trade_direction,
        trade_chart_annotations,
    )
    from orb_diagnostics.chart_live import _snap_markers_to_bar_times
    from orb_hud_logic import resolve_session_orb

    orb_raw = resolve_session_orb(bars, session_date)
    orb = compute_orb_from_bars(bars)
    orb_high = float(orb.get("high") or orb_raw.get("high") or 0)
    orb_low = float(orb.get("low") or orb_raw.get("low") or 0)
    orb_range = float(orb.get("range") or orb_raw.get("range") or 0)
    if orb_range <= 0 and orb_high > 0 and orb_low > 0:
        orb_range = orb_high - orb_low

    long_bias = None
    if orb_high > 0 and orb_low > 0:
        fin = compute_session_orb(bars, session_date)
        long_bias = fin.get("long_bias")

    orb_yellow = "#f0b429"
    price_lines: list[dict[str, Any]] = []
    if orb_high > 0 and orb_low > 0:
        orb_mid = round((orb_high + orb_low) / 2.0, 2)
        price_lines.extend([
            {"price": orb_high, "color": orb_yellow, "title": "ORB high", "kind": "orb_high"},
            {"price": orb_low, "color": orb_yellow, "title": "ORB low", "kind": "orb_low"},
            {"price": orb_mid, "color": orb_yellow, "title": "ORB mid", "kind": "orb_mid"},
        ])

    markers: list[dict[str, Any]] = []
    trades = _trade_windows(legs)
    has_trade = bool(trades)
    entry_time: int | None = None

    if trades:
        trade = dict(trades[0])
        direction = resolve_trade_direction(trade, orb)
        merged = {**trade, "bars": bars, "direction": direction}
        ann = trade_chart_annotations(merged, orb)
        markers = list(ann.get("markers") or [])
        price_lines.extend(ann.get("price_lines") or [])

        details = build_trade_details(merged)
        initial_stop = details.get("initial_stop")
        if initial_stop is not None and float(initial_stop) > 0:
            price_lines.append({
                "price": float(initial_stop),
                "color": "#f5555d",
                "title": chart_stop_label("ORB"),
                "kind": "stop",
            })

        if not entry_time and trade.get("entry_dt"):
            entry_time = _dt_unix(str(trade["entry_dt"]))

    markers = _snap_markers_to_bar_times(markers, bars)
    for m in markers:
        if str(m.get("text") or "").lower() == "entry":
            entry_time = int(m.get("time") or 0)
            break

    return {
        "markers": markers,
        "price_lines": price_lines,
        "orb_complete_time": orb_complete_bar_time(bars, session_date),
        "entry_time": entry_time,
        "orb": {
            "high": orb_high if orb_high > 0 else None,
            "low": orb_low if orb_low > 0 else None,
            "range": orb_range if orb_range > 0 else None,
            "long_bias": long_bias,
        },
        "has_trade": has_trade,
    }