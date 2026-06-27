#!/usr/bin/env python3
"""Build per-session replay payloads for the local Replay HUD."""

from __future__ import annotations

import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
ET = ZoneInfo("America/New_York")


def _fmt_num(n: float, decimals: int = 2) -> str:
    return f"{n:,.{decimals}f}"


def _fmt_money(n: float, signed: bool = True) -> str:
    if signed:
        return f"${n:+,.0f}"
    return f"${n:,.0f}"


def _load_paths() -> dict:
    p = ROOT / "paths.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _setup_orb(orb_root: Path) -> dict:
    from replay_hud.bot_bridge import bootstrap

    return bootstrap(orb_root=orb_root)


def _bar_unix(ts) -> int:
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize(ET)
    else:
        t = t.tz_convert(ET)
    return int(t.timestamp())


def _parse_datetimes(series: pd.Series) -> pd.Series:
    """Parse ISO RTH datetimes from local MNQ_5m_RTH CSV."""
    return pd.to_datetime(series, utc=True).dt.tz_convert(ET)


def _filter_rth_bars(df: pd.DataFrame) -> pd.DataFrame:
    """Keep regular trading hours only: 09:30–16:00 ET."""
    from datetime import time as dt_time

    t = df["datetime"].dt.time
    return df.loc[(t >= dt_time(9, 30)) & (t < dt_time(16, 0))].copy()


def _fill_label(tag: str | None) -> str:
    tag = tag or "exit"
    if tag == "HWM":
        return "HWM trail stop (runner)"
    if "x OR" in tag:
        return f"Scale {tag}"
    if tag == "EOD":
        return "EOD flat"
    if tag in ("ORB", "VWAP"):
        return f"{tag} stop"
    return tag


def _build_fills_and_equity(
    capital: float,
    legs: list[Any],
    *,
    point_value: float,
    stop_price: float | None,
    entry_price: float | None,
    entry_qty: int,
    session_open_time: int | None = None,
    session_end_time: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Fills ledger + equity milestones + end-of-session stats."""
    import math

    equity = capital
    peak = capital
    max_dd_pct = 0.0
    fills: list[dict[str, Any]] = []
    equity_log: list[dict[str, Any]] = []
    leg_returns: list[float] = []

    initial_risk_usd = None
    if entry_price is not None and stop_price is not None and entry_qty > 0:
        risk_pts = max(abs(entry_price - stop_price), 0.25 * 4)
        initial_risk_usd = risk_pts * point_value * entry_qty

    wins = losses = 0
    had_entry = any(getattr(l, "side", None) == "entry" for l in legs)

    if session_open_time:
        equity_log.append({
            "time": session_open_time,
            "side": "start",
            "outcome": "START",
            "leg_pnl": 0.0,
            "cum_pnl": 0.0,
            "cum_pct": 0.0,
            "equity": round(capital, 2),
            "peak_equity": round(capital, 2),
            "drawdown_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "message": f"Session start — equity ${_fmt_num(capital, 0)}",
        })

    for leg in legs:
        if leg.side == "entry":
            t = _bar_unix(leg.dt)
            tag = getattr(leg, "tag", None) or "ENTRY"
            fills.append({
                "time": t,
                "side": "entry",
                "label": tag,
                "qty": leg.qty,
                "price": leg.price,
                "leg_pnl": 0.0,
                "equity": round(equity, 2),
            })
            risk_msg = (
                f" · risk ${_fmt_num(initial_risk_usd, 0)}"
                if initial_risk_usd
                else ""
            )
            equity_log.append({
                "time": t,
                "side": "entry",
                "outcome": "ENTRY",
                "leg_pnl": 0.0,
                "cum_pnl": 0.0,
                "cum_pct": 0.0,
                "equity": round(equity, 2),
                "peak_equity": round(peak, 2),
                "drawdown_pct": 0.0,
                "max_drawdown_pct": 0.0,
                "message": (
                    f"ENTERED {tag} {leg.qty}x @ {_fmt_num(leg.price)} — "
                    f"session $0 (open){risk_msg} · equity ${_fmt_num(equity, 0)}"
                ),
            })
            continue
        if leg.side != "exit":
            continue

        pnl = float(leg.pnl)
        equity += pnl
        peak = max(peak, equity)
        dd_pct = ((peak - equity) / peak * 100.0) if peak > 0 else 0.0
        max_dd_pct = max(max_dd_pct, dd_pct)
        cum_pnl = equity - capital
        cum_pct = (cum_pnl / capital * 100.0) if capital else 0.0
        if pnl > 0:
            wins += 1
        elif pnl < 0:
            losses += 1
        if initial_risk_usd and initial_risk_usd > 0:
            leg_returns.append(pnl / initial_risk_usd)

        tag = getattr(leg, "tag", None) or "exit"
        label = _fill_label(tag)
        t = _bar_unix(leg.dt)
        row = {
            "time": t,
            "side": "exit",
            "label": label,
            "qty": leg.qty,
            "price": leg.price,
            "leg_pnl": round(pnl, 2),
            "equity": round(equity, 2),
            "cum_pnl": round(cum_pnl, 2),
            "cum_pct": round(cum_pct, 4),
            "peak_equity": round(peak, 2),
            "drawdown_pct": round(dd_pct, 4),
            "max_drawdown_pct": round(max_dd_pct, 4),
        }
        fills.append(row)
        outcome = "WIN" if pnl > 0 else "LOSS" if pnl < 0 else "FLAT"
        rr = (cum_pnl / initial_risk_usd) if initial_risk_usd else None
        hwm_hint = (
            " — HWM trails the session high/low on runner contracts after scale fills"
            if tag == "HWM"
            else ""
        )
        equity_log.append({
            **row,
            "outcome": outcome,
            "message": (
                f"{outcome} {_fmt_money(pnl)} on {label}{hwm_hint} — "
                f"session {_fmt_money(cum_pnl)} ({cum_pct:+.2f}%) · "
                f"equity ${_fmt_num(equity, 0)}"
                + (f" · R:R {rr:+.2f}" if rr is not None else "")
            ),
        })

    closed = wins + losses
    win_rate = (wins / closed * 100.0) if closed else None
    sharpe = None
    if len(leg_returns) >= 2:
        mean_r = sum(leg_returns) / len(leg_returns)
        var = sum((r - mean_r) ** 2 for r in leg_returns) / (len(leg_returns) - 1)
        if var > 0:
            sharpe = round(mean_r / math.sqrt(var) * math.sqrt(len(leg_returns)), 2)

    final_pnl = equity - capital
    final_pct = (final_pnl / capital * 100.0) if capital else 0.0

    end_time = session_end_time
    if equity_log and end_time:
        last_t = equity_log[-1]["time"]
        if had_entry:
            rr_final = (final_pnl / initial_risk_usd) if initial_risk_usd else None
            equity_log.append({
                "time": end_time or last_t,
                "side": "summary",
                "outcome": "SESSION_END",
                "leg_pnl": 0.0,
                "cum_pnl": round(final_pnl, 2),
                "cum_pct": round(final_pct, 4),
                "equity": round(equity, 2),
                "peak_equity": round(peak, 2),
                "drawdown_pct": round(max_dd_pct, 4),
                "max_drawdown_pct": round(max_dd_pct, 4),
                "wins": wins,
                "losses": losses,
                "win_rate_pct": round(win_rate, 1) if win_rate is not None else None,
                "sharpe": sharpe,
                "rr": round(rr_final, 2) if rr_final is not None else None,
                "message": (
                    f"SESSION END — {_fmt_money(final_pnl)} ({final_pct:+.2f}%) · "
                    f"equity ${_fmt_num(equity, 0)} · "
                    f"peak ${_fmt_num(peak, 0)} · max DD {max_dd_pct:.2f}%"
                    + (f" · win rate {win_rate:.0f}%" if win_rate is not None else "")
                    + (f" · R:R {rr_final:+.2f}" if rr_final is not None else "")
                    + (f" · Sharpe {sharpe:.2f}" if sharpe is not None else "")
                ),
            })
        elif not had_entry:
            equity_log.append({
                "time": end_time,
                "side": "summary",
                "outcome": "FLAT",
                "leg_pnl": 0.0,
                "cum_pnl": 0.0,
                "cum_pct": 0.0,
                "equity": round(capital, 2),
                "peak_equity": round(capital, 2),
                "drawdown_pct": 0.0,
                "max_drawdown_pct": 0.0,
                "message": f"SESSION END — flat at ${_fmt_num(capital, 0)} (no trade)",
            })

    stats = {
        "initial_risk_usd": round(initial_risk_usd, 2) if initial_risk_usd else None,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round(win_rate, 1) if win_rate is not None else None,
        "sharpe": sharpe,
        "rr": round(final_pnl / initial_risk_usd, 2) if initial_risk_usd else None,
        "max_drawdown_pct": round(max_dd_pct, 4),
        "peak_equity": round(peak, 2),
        "final_equity": round(equity, 2),
        "final_pnl": round(final_pnl, 2),
        "final_pnl_pct": round(final_pnl / capital * 100.0, 4) if capital else 0.0,
    }
    return fills, equity_log, stats


def _list_sessions(csv_path: Path, start: date | None, end: date | None) -> list[str]:
    df = pd.read_csv(csv_path, usecols=["datetime"])
    df["datetime"] = _parse_datetimes(df["datetime"])
    df = _filter_rth_bars(df)
    if start:
        df = df[df["datetime"].dt.date >= start]
    if end:
        df = df[df["datetime"].dt.date <= end]
    dates = sorted(df["datetime"].dt.date.unique())
    return [d.isoformat() for d in dates if d.weekday() < 5]


def build_session_payload(
    session_date: date,
    *,
    capital: float = 100_000.0,
    entry_tf: int = 15,
    slippage_points: float = 1.0,
    spread_ticks: int = 0,
    realistic: bool = True,
) -> dict[str, Any]:
    paths = _load_paths()
    orb_root = Path(paths.get("orb_bot_root", r"C:\Users\Trader\Documents\GitHub\ORB-trading-Bot"))
    csv_path = Path(paths.get("nq_5m_csv", ROOT / "data" / "MNQ_5m_RTH_local.csv"))
    bot_snap = _setup_orb(orb_root)

    from execution_audit import audit_session, config_snapshot
    from issue_bank import IssueBank
    from replay_hud.decision_explainer import build_decision_log, explain_session_decision
    from run_replay import build_engine_cfg

    from orb_backtest_core import instrument_spec, load_bars_csv
    from replay_hud.bot_bridge import (
        build_replay_chart_annotations,
        compute_session_orb,
        orb_complete_bar_time,
        run_session_backtest,
    )

    import orb_config as config

    engine_cfg = build_engine_cfg(
        orb_root,
        realistic=realistic,
        slippage_points=slippage_points,
        entry_slippage_ticks=None,
        stop_slippage_ticks=None,
        spread_ticks=spread_ticks,
    )

    df = load_bars_csv(str(csv_path), engine_cfg)
    day_df = df[df["datetime"].dt.date == session_date].reset_index(drop=True)
    day_df = _filter_rth_bars(day_df)
    if day_df.empty:
        raise ValueError(f"No RTH bars for {session_date}")

    spec = instrument_spec("MNQ")
    tick = spec["tick_size"]
    pv = spec["point_value"]
    cfg_snap = config_snapshot()

    result = run_session_backtest(day_df, entry_tf=entry_tf, capital=capital, engine_cfg=engine_cfg)
    legs = result.get("legs", [])
    issues = audit_session(
        session_date, day_df, legs,
        entry_tf=entry_tf, tick=tick, config_snapshot=cfg_snap,
    )

    bank_dates = IssueBank().open_session_dates()
    open_issues = [i.to_dict() for i in issues if i.severity in ("error", "warning")]

    from datetime import time as dt_time

    def _session_unix(h: int, m: int) -> int:
        dt = datetime.combine(session_date, dt_time(h, m), ET)
        return int(dt.timestamp())

    chart_window = {"from": _session_unix(9, 0), "to": _session_unix(17, 0)}
    orb_window = {
        "from": _session_unix(config.ORB_START[0], config.ORB_START[1]),
        "to": _session_unix(config.ORB_END[0], config.ORB_END[1]),
    }

    bars = []
    for _, row in day_df.iterrows():
        bars.append({
            "time": _bar_unix(row["datetime"]),
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row.get("volume", 0) or 0),
        })

    orb_info = compute_session_orb(bars, session_date)
    orb_high = orb_info.get("high")
    orb_low = orb_info.get("low")
    orb_close = orb_info.get("close")
    orb_range = orb_info.get("range")
    long_bias = orb_info.get("long_bias")

    chart_annotations = build_replay_chart_annotations(legs, bars, session_date)

    equity = capital
    equity_points = [{"time": bars[0]["time"], "equity": equity}]
    entries = [l for l in legs if l.side == "entry"]
    for leg in legs:
        if leg.side != "exit":
            continue
        equity += leg.pnl
        equity_points.append({"time": _bar_unix(leg.dt), "equity": round(equity, 2)})

    stop_price = None
    for pl in chart_annotations.get("price_lines") or []:
        if pl.get("kind") == "stop":
            stop_price = pl.get("price")
            break

    trade_explanation = explain_session_decision(
        session_date,
        day_df,
        legs,
        entry_tf=entry_tf,
        engine_cfg=engine_cfg,
    )
    session_open_time = bars[0]["time"] if bars else chart_window["from"]
    orb_end_time = orb_complete_bar_time(bars, session_date) or orb_window["to"]
    from datetime import time as dt_time

    entry_end_dt = datetime.combine(
        session_date,
        dt_time(config.PRIMARY_ENTRY_END[0], config.PRIMARY_ENTRY_END[1]),
        ET,
    )
    entry_end_time = int(entry_end_dt.timestamp())
    decision_log = build_decision_log(
        session_date,
        day_df,
        legs,
        entry_tf=entry_tf,
        engine_cfg=engine_cfg,
        trade_explanation=trade_explanation,
        orb_high=orb_high,
        orb_low=orb_low,
        orb_range=orb_range,
        long_bias=long_bias,
        session_open_time=session_open_time,
        orb_end_time=orb_end_time,
        entry_end_time=entry_end_time,
    )
    entry_checks = [e for e in decision_log if e.get("kind") == "entry_check"]
    session_notes = [e for e in decision_log if e.get("kind") == "session_skip" and e["time"] <= orb_end_time]
    session_close_notes = [e for e in decision_log if e.get("kind") == "day_summary"]
    first_entry = entries[0] if entries else None
    last_bar_time = bars[-1]["time"] if bars else session_open_time
    fills, equity_log, session_stats = _build_fills_and_equity(
        capital,
        legs,
        point_value=pv,
        stop_price=stop_price,
        entry_price=first_entry.price if first_entry else None,
        entry_qty=int(first_entry.qty) if first_entry else 0,
        session_open_time=session_open_time,
        session_end_time=last_bar_time,
    )

    return {
        "session_date": session_date.isoformat(),
        "data_source": str(csv_path),
        "bar_interval": "5m",
        "session_window": "RTH 09:30-16:00 ET",
        "strategy_config": {**cfg_snap, **bot_snap},
        "bot_config_path": bot_snap.get("orb_config_path"),
        "chart_window": chart_window,
        "orb_window": orb_window,
        "orb_levels": {
            "high": orb_high,
            "low": orb_low,
            "range": orb_range,
            "close": orb_close,
            "long_bias": long_bias,
        },
        "weekday": session_date.strftime("%A"),
        "skipped_wednesday": session_date.weekday() == 2 and config.AVOID_WEDNESDAY,
        "has_trade": len(entries) > 0,
        "trade_explanation": trade_explanation,
        "entry_checks": entry_checks,
        "decision_log": decision_log,
        "session_notes": session_notes,
        "session_close_notes": session_close_notes,
        "entry_window_end": entry_end_time,
        "no_trade_reason": next(
            (e["message"] for e in decision_log if e.get("verdict") in ("no_trade", "no_trade_summary")),
            None,
        ),
        "fills": fills,
        "equity_log": equity_log,
        "session_stats": session_stats,
        "bars": bars,
        "chart_annotations": chart_annotations,
        "legs": [
            {
                "datetime": _ts_iso(l.dt),
                "side": l.side,
                "qty": l.qty,
                "price": l.price,
                "tag": l.tag,
                "pnl": round(l.pnl, 2),
            }
            for l in legs
        ],
        "summary": {k: v for k, v in result.items() if k not in ("legs", "equity_curve")},
        "issues": open_issues,
        "in_issue_bank": session_date.isoformat() in bank_dates,
        "equity_start": capital,
        "equity_end": round(equity, 2),
        "equity_points": equity_points,
        "config": cfg_snap,
        "params": {
            "capital": capital,
            "entry_tf": entry_tf,
            "slippage_points": slippage_points,
            "spread_ticks": spread_ticks,
        },
    }


def _ts_iso(dt) -> str:
    t = pd.Timestamp(dt)
    if t.tzinfo is None:
        t = t.tz_localize(ET)
    return t.isoformat()


def list_sessions(start: str | None = None, end: str | None = None) -> list[str]:
    paths = _load_paths()
    csv_path = Path(paths.get("nq_5m_csv", ROOT / "data" / "MNQ_5m_RTH_local.csv"))
    s = date.fromisoformat(start) if start else None
    e = date.fromisoformat(end) if end else None
    return _list_sessions(csv_path, s, e)


_SESSION_DATES_CACHE: list[date] | None = None


def all_session_dates(*, refresh: bool = False) -> list[date]:
    """All weekday RTH session dates in the CSV (cached)."""
    global _SESSION_DATES_CACHE
    if _SESSION_DATES_CACHE is None or refresh:
        paths = _load_paths()
        csv_path = Path(paths.get("nq_5m_csv", ROOT / "data" / "MNQ_5m_RTH_local.csv"))
        _SESSION_DATES_CACHE = [date.fromisoformat(s) for s in _list_sessions(csv_path, None, None)]
    return _SESSION_DATES_CACHE


def adjacent_session(session_date: date, direction: int) -> str | None:
    """Next (+1) or previous (-1) trading day with data, or None at dataset edge."""
    if direction not in (-1, 1):
        raise ValueError("direction must be -1 or 1")
    dates = all_session_dates()
    if not dates:
        return None

    idx = next((i for i, d in enumerate(dates) if d == session_date), None)
    if idx is None:
        if direction > 0:
            for d in dates:
                if d > session_date:
                    return d.isoformat()
            return None
        for d in reversed(dates):
            if d < session_date:
                return d.isoformat()
        return None

    new_idx = idx + direction
    if 0 <= new_idx < len(dates):
        return dates[new_idx].isoformat()
    return None


def random_session_date() -> str | None:
    import random

    dates = all_session_dates()
    if not dates:
        return None
    return random.choice(dates).isoformat()