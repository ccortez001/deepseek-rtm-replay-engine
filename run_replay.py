#!/usr/bin/env python3
"""
Local ORB replay runner — execution-focused audit + persistent issue bank.

Feeds NQ CSV into ORB-trading-Bot's bar-replay engine and logs mechanical issues.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from execution_audit import SEVERITY_ERROR, SEVERITY_WARNING, audit_session, config_snapshot
from issue_bank import IssueBank

ROOT = Path(__file__).resolve().parent
PATHS_FILE = ROOT / "paths.json"


def _load_paths() -> dict:
    if PATHS_FILE.exists():
        return json.loads(PATHS_FILE.read_text(encoding="utf-8"))
    return {}


def _orb_root(paths: dict) -> Path:
    return Path(paths.get("orb_bot_root", r"C:\Users\Trader\Documents\GitHub\ORB-trading-Bot"))


def _setup_orb_import(orb_root: Path) -> None:
    from replay_hud.bot_bridge import bootstrap

    bootstrap(orb_root=orb_root)


def _filter_dates(df: pd.DataFrame, start: date | None, end: date | None) -> pd.DataFrame:
    if start:
        df = df[df["datetime"].dt.date >= start]
    if end:
        df = df[df["datetime"].dt.date <= end]
    return df.reset_index(drop=True)


def _legs_to_df(legs) -> pd.DataFrame:
    rows = []
    for leg in legs:
        rows.append({
            "datetime": leg.dt.isoformat() if hasattr(leg.dt, "isoformat") else str(leg.dt),
            "side": leg.side,
            "qty": leg.qty,
            "price": leg.price,
            "tag": leg.tag,
            "pnl_usd": round(leg.pnl, 2),
        })
    return pd.DataFrame(rows)


def build_engine_cfg(
    orb_root: Path,
    *,
    realistic: bool,
    slippage_points: float,
    entry_slippage_ticks: int | None,
    stop_slippage_ticks: int | None,
    spread_ticks: int,
):
    from orb_backtest_config import (
        BacktestEngineConfig,
        DataLayerConfig,
        ExecutionModelConfig,
        realistic_engine_cfg,
    )

    tick = 0.25  # MNQ
    pts_to_ticks = max(0, int(round(slippage_points / tick)))
    entry_ticks = entry_slippage_ticks if entry_slippage_ticks is not None else pts_to_ticks
    stop_ticks = stop_slippage_ticks if stop_slippage_ticks is not None else pts_to_ticks

    if not realistic:
        return BacktestEngineConfig()

    base = realistic_engine_cfg(orb_root)
    base.execution = ExecutionModelConfig(
        enabled=True,
        entry_slippage_ticks=entry_ticks,
        stop_slippage_ticks=stop_ticks,
        limit_slippage_ticks=0,
        spread_ticks=spread_ticks,
        same_bar_rule="stop_first",
        commission_per_contract=0.70,
    )
    base.data = DataLayerConfig(
        respect_market_holidays=True,
        respect_early_closes=True,
        repo_root=str(orb_root),
    )
    return base


def _replay_cmd(args: argparse.Namespace) -> str:
    parts = [
        "run_replay.py",
        f"--capital {args.capital:g}",
        f"--entry-tf {args.entry_tf}",
        f"--slippage-points {args.slippage_points:g}",
    ]
    if args.spread_ticks:
        parts.append(f"--spread-ticks {args.spread_ticks}")
    if args.start:
        parts.append(f"--start {args.start}")
    if args.end:
        parts.append(f"--end {args.end}")
    if args.day:
        parts.append(f"--day {args.day}")
    return " ".join(parts)


def run_audited_replay(
    data_csv: Path,
    *,
    orb_root: Path,
    symbol: str = "MNQ",
    entry_tf: int = 15,
    capital: float = 100_000.0,
    start: date | None = None,
    end: date | None = None,
    session_dates: list[date] | None = None,
    engine_cfg=None,
    out_dir: Path | None = None,
    run_id: str | None = None,
    replay_cmd: str = "",
    verbose: bool = True,
) -> dict:
    _setup_orb_import(orb_root)

    from orb_backtest_core import instrument_spec, load_bars_csv, run_backtest

    df = load_bars_csv(str(data_csv), engine_cfg)
    df = _filter_dates(df, start, end)
    if df.empty:
        raise RuntimeError("No bars in selected date range")

    tick = instrument_spec(symbol)["tick_size"]
    cfg_snap = config_snapshot()
    bank = IssueBank()
    run_id = run_id or f"run_{date.today().isoformat()}_{uuid.uuid4().hex[:8]}"

    if session_dates:
        dates_to_run = sorted(session_dates)
        df = df[df["datetime"].dt.date.isin(dates_to_run)]
    else:
        dates_to_run = sorted(df["datetime"].dt.date.unique())

    print(f"Audit replay {symbol} {entry_tf}m | capital ${capital:,.0f}")
    print(f"  bars: {len(df):,} | sessions: {len(dates_to_run)}")
    if len(df):
        print(f"  span: {df['datetime'].min()} → {df['datetime'].max()}")

    all_legs = []
    session_issues: dict[str, list] = {}
    sessions_with_issues = 0
    error_count = 0
    warning_count = 0

    for session_date in dates_to_run:
        day_df = df[df["datetime"].dt.date == session_date].reset_index(drop=True)
        if day_df.empty:
            continue

        result = run_backtest(day_df, symbol, entry_tf, capital, engine_cfg=engine_cfg)
        day_legs = result.get("legs", [])
        all_legs.extend(day_legs)

        issues = audit_session(
            session_date, day_df, day_legs,
            symbol=symbol, entry_tf=entry_tf, tick=tick, config_snapshot=cfg_snap,
        )
        session_issues[str(session_date)] = [i.to_dict() for i in issues]

        day_errors = [i for i in issues if i.severity == SEVERITY_ERROR]
        day_warnings = [i for i in issues if i.severity == SEVERITY_WARNING]
        error_count += len(day_errors)
        warning_count += len(day_warnings)

        if issues:
            sessions_with_issues += 1
            if verbose:
                print(f"\n  [{session_date}] {len(day_errors)} error(s), {len(day_warnings)} warning(s)")
                for iss in issues:
                    mark = "!!" if iss.severity == SEVERITY_ERROR else "??"
                    print(f"    {mark} [{iss.code}] {iss.message}")

            leg_rows = _legs_to_df(day_legs).to_dict(orient="records") if day_legs else []
            bank.record_issues(
                issues,
                run_id=run_id,
                replay_cmd=replay_cmd or f"run_replay.py --day {session_date} --capital {capital:g}",
                session_payload={
                    "legs": leg_rows,
                    "summary": {k: v for k, v in result.items() if k not in ("legs", "equity_curve")},
                    "config": cfg_snap,
                },
            )

    full_result = run_backtest(df, symbol, entry_tf, capital, engine_cfg=engine_cfg)
    summary = {k: v for k, v in full_result.items() if k not in ("legs", "equity_curve")}
    summary.update({
        "bars_from": str(df["datetime"].min().date()),
        "bars_to": str(df["datetime"].max().date()),
        "bar_count": int(len(df)),
        "data_csv": str(data_csv),
        "orb_bot_root": str(orb_root),
        "capital": capital,
        "audit": {
            "run_id": run_id,
            "sessions_audited": len(dates_to_run),
            "sessions_with_issues": sessions_with_issues,
            "error_count": error_count,
            "warning_count": warning_count,
            "issue_bank": bank.summary(),
        },
    })

    audit_report = {
        "run_id": run_id,
        "replay_cmd": replay_cmd,
        "summary": summary["audit"],
        "session_issues": session_issues,
        "config": cfg_snap,
        "execution": {
            "slippage_points": getattr(engine_cfg.execution, "entry_slippage_ticks", 0) * tick
            if engine_cfg and engine_cfg.execution.enabled else 0,
            "entry_slippage_ticks": engine_cfg.execution.entry_slippage_ticks if engine_cfg else 0,
            "stop_slippage_ticks": engine_cfg.execution.stop_slippage_ticks if engine_cfg else 0,
            "spread_ticks": engine_cfg.execution.spread_ticks if engine_cfg else 0,
        },
    }

    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        tag = f"{symbol}_{entry_tf}m"
        run_sub = out_dir / tag
        run_sub.mkdir(parents=True, exist_ok=True)
        _legs_to_df(full_result["legs"]).to_csv(run_sub / "trades.csv", index=False)
        (run_sub / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        pd.DataFrame(full_result["equity_curve"]).to_csv(run_sub / "equity_curve.csv", index=False)
        (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        (out_dir / "audit_report.json").write_text(json.dumps(audit_report, indent=2, default=str), encoding="utf-8")

        log_lines = [
            f"ORB Replay Audit — {run_id}",
            f"Capital: ${capital:,.0f} | Sessions: {len(dates_to_run)}",
            f"Issues: {error_count} errors, {warning_count} warnings across {sessions_with_issues} sessions",
            "",
        ]
        for sd, issues in session_issues.items():
            if not issues:
                continue
            log_lines.append(f"=== {sd} ===")
            for iss in issues:
                log_lines.append(f"  [{iss['severity'].upper()}] {iss['code']}: {iss['message']}")
                if iss.get("detail"):
                    log_lines.append(f"    detail: {json.dumps(iss['detail'], default=str)}")
            log_lines.append("")
        (out_dir / "audit_log.txt").write_text("\n".join(log_lines), encoding="utf-8")
        bank.write_manifest(run_id, audit_report)
        print(f"\nWrote results → {out_dir}")
        print(f"Issue bank → {bank.bank_dir} ({bank.summary()['open_count']} open)")

    return summary


def verify_issue_bank(
    data_csv: Path,
    *,
    orb_root: Path,
    capital: float,
    entry_tf: int,
    engine_cfg,
    mark_fixed: bool = True,
    verbose: bool = True,
) -> dict:
    _setup_orb_import(orb_root)
    from orb_backtest_core import instrument_spec, load_bars_csv, run_backtest

    bank = IssueBank()
    dates = [date.fromisoformat(d) for d in bank.open_session_dates()]
    if not dates:
        print("No open issues in bank.")
        return {"verified": 0, "still_open": 0, "fixed": 0}

    print(f"Verifying {len(dates)} session(s) with open issues …")
    df = load_bars_csv(str(data_csv), engine_cfg)
    tick = instrument_spec("MNQ")["tick_size"]
    cfg_snap = config_snapshot()
    fixed_sessions = 0
    still_broken = 0

    for session_date in dates:
        day_df = df[df["datetime"].dt.date == session_date].reset_index(drop=True)
        if day_df.empty:
            print(f"  [{session_date}] SKIP — no bars")
            continue
        result = run_backtest(day_df, "MNQ", entry_tf, capital, engine_cfg=engine_cfg)
        issues = audit_session(
            session_date, day_df, result.get("legs", []),
            entry_tf=entry_tf, tick=tick, config_snapshot=cfg_snap,
        )
        errors = [i for i in issues if i.severity == SEVERITY_ERROR]
        if not errors:
            if mark_fixed:
                n = bank.mark_session_fixed(session_date.isoformat(), note="verify-bank: clean")
                fixed_sessions += 1
                if verbose:
                    print(f"  [{session_date}] FIXED ({n} issue(s) cleared)")
        else:
            still_broken += 1
            bank.record_issues(
                issues,
                run_id=f"verify_{date.today().isoformat()}",
                replay_cmd=f"run_replay.py --day {session_date} --capital {capital:g}",
            )
            if verbose:
                print(f"  [{session_date}] STILL BROKEN — {len(errors)} error(s)")
                for iss in errors:
                    print(f"    !! [{iss.code}] {iss.message}")

    still = len(bank.open_issues())
    return {
        "verified": len(dates),
        "fixed_sessions": fixed_sessions,
        "still_broken_sessions": still_broken,
        "still_open": still,
    }


def list_bank() -> int:
    bank = IssueBank()
    s = bank.summary()
    print(f"Issue bank: {s['bank_dir']}")
    print(f"  Open: {s['open_count']} across {s['session_count']} session(s)")
    if s["by_code"]:
        print("  By code:")
        for code, n in sorted(s["by_code"].items(), key=lambda x: -x[1]):
            print(f"    {code}: {n}")
    for rec in bank.open_issues()[:50]:
        print(f"  [{rec['session_date']}] {rec['code']}: {rec['message']}")
        print(f"    replay: {rec.get('replay_cmd', '')}")
    if s["open_count"] > 50:
        print(f"  … and {s['open_count'] - 50} more")
    return 0


def main() -> int:
    paths = _load_paths()
    orb_root = _orb_root(paths)
    default_csv = Path(paths.get("nq_5m_csv", ROOT / "data" / "MNQ_5m_RTH_local.csv"))
    default_out = Path(paths.get("results_dir", ROOT / "results"))
    default_bank = ROOT / "issue_bank"

    parser = argparse.ArgumentParser(
        description="ORB replay with execution audit + issue databank",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  run_replay.py                              # full audit, $100k, 1pt slippage
  run_replay.py --capital 50000              # adjust starting capital
  run_replay.py --slippage-points 0.5        # half-point slippage
  run_replay.py --day 2024-06-12             # single session deep dive
  run_replay.py --verify-bank                # re-run all open issue days
  run_replay.py --list-bank                  # show stored issues
        """,
    )
    parser.add_argument("--data", type=Path, default=default_csv)
    parser.add_argument("--orb-root", type=Path, default=orb_root)
    parser.add_argument("--symbol", default="MNQ")
    parser.add_argument("--entry-tf", type=int, default=15)
    parser.add_argument("--capital", type=float, default=100_000.0,
                        help="Starting account equity (default: 100000)")
    parser.add_argument("--slippage-points", type=float, default=1.0,
                        help="Slippage in index points for entry+stop (default: 1.0 = 4 ticks MNQ)")
    parser.add_argument("--entry-slippage-ticks", type=int, default=None,
                        help="Override entry slippage in ticks (overrides --slippage-points)")
    parser.add_argument("--stop-slippage-ticks", type=int, default=None,
                        help="Override stop slippage in ticks")
    parser.add_argument("--spread-ticks", type=int, default=0,
                        help="Half-spread in ticks (default: 0)")
    parser.add_argument("--start", default="")
    parser.add_argument("--end", default="")
    parser.add_argument("--day", default="", help="Audit one session (YYYY-MM-DD)")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--no-friction", action="store_true")
    parser.add_argument("--no-audit", action="store_true", help="Skip per-session audit (not recommended)")
    parser.add_argument("--verify-bank", action="store_true", help="Replay all open issue-bank sessions")
    parser.add_argument("--mark-fixed", action="store_true", help="With --verify-bank, mark clean sessions fixed")
    parser.add_argument("--list-bank", action="store_true", help="List open issues in databank")
    parser.add_argument("-q", "--quiet", action="store_true", help="Less console output")
    args = parser.parse_args()

    if args.list_bank:
        return list_bank()

    if not args.data.exists():
        print(f"Data file missing: {args.data}")
        print("Run: python convert_nq_data.py")
        return 1

    if not args.orb_root.exists():
        print(f"ORB bot repo missing: {args.orb_root}")
        return 1

    _setup_orb_import(args.orb_root)
    engine_cfg = build_engine_cfg(
        args.orb_root,
        realistic=not args.no_friction,
        slippage_points=args.slippage_points,
        entry_slippage_ticks=args.entry_slippage_ticks,
        stop_slippage_ticks=args.stop_slippage_ticks,
        spread_ticks=args.spread_ticks,
    )

    tick = 0.25
    if not args.no_friction:
        print(
            f"Execution: entry {engine_cfg.execution.entry_slippage_ticks}t "
            f"({engine_cfg.execution.entry_slippage_ticks * tick:.2f} pts), "
            f"stop {engine_cfg.execution.stop_slippage_ticks}t, "
            f"spread {engine_cfg.execution.spread_ticks}t"
        )

    start = date.fromisoformat(args.start) if args.start else None
    end = date.fromisoformat(args.end) if args.end else None
    out_dir = args.out or default_out / f"replay_{date.today().isoformat()}"
    cmd = _replay_cmd(args)

    if args.verify_bank:
        result = verify_issue_bank(
            args.data,
            orb_root=args.orb_root,
            capital=args.capital,
            entry_tf=args.entry_tf,
            engine_cfg=engine_cfg,
            mark_fixed=args.mark_fixed,
            verbose=not args.quiet,
        )
        print(
            f"\nVerify: {result['verified']} sessions | "
            f"fixed {result.get('fixed_sessions', 0)} | "
            f"still broken {result.get('still_broken_sessions', 0)} | "
            f"open issues {result['still_open']}"
        )
        return 0 if result["still_open"] == 0 else 1

    session_dates = [date.fromisoformat(args.day)] if args.day else None
    if args.day:
        start = end = None

    if args.no_audit:
        _setup_orb_import(args.orb_root)
        from orb_backtest_core import load_bars_csv, run_backtest
        df = load_bars_csv(str(args.data), engine_cfg)
        df = _filter_dates(df, start, end)
        if session_dates:
            df = df[df["datetime"].dt.date.isin(session_dates)]
        result = run_backtest(df, args.symbol.upper(), args.entry_tf, args.capital, engine_cfg=engine_cfg)
        print(json.dumps({k: v for k, v in result.items() if k not in ("legs", "equity_curve")}, indent=2, default=str))
        return 0

    summary = run_audited_replay(
        args.data,
        orb_root=args.orb_root,
        symbol=args.symbol.upper(),
        entry_tf=args.entry_tf,
        capital=args.capital,
        start=start,
        end=end,
        session_dates=session_dates,
        engine_cfg=engine_cfg,
        out_dir=out_dir,
        replay_cmd=cmd,
        verbose=not args.quiet,
    )

    audit = summary.get("audit", {})
    print("\n--- Replay summary ---")
    for k in ("net_return_pct", "win_rate_pct", "max_drawdown_pct", "profit_factor", "total_entries"):
        if k in summary:
            print(f"  {k}: {summary[k]}")
    print(f"\n--- Audit ---")
    print(f"  errors: {audit.get('error_count', 0)} | warnings: {audit.get('warning_count', 0)}")
    print(f"  sessions with issues: {audit.get('sessions_with_issues', 0)}")
    print(f"  issue bank: {default_bank}")
    return 0 if audit.get("error_count", 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())