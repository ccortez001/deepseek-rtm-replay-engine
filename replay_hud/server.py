#!/usr/bin/env python3
"""Local Replay HUD — day-by-day visual replay with speed controls."""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from issue_bank import IssueBank
from replay_hud.bot_bridge import bootstrap, orb_root_from_paths
from replay_hud.session_builder import (
    adjacent_session,
    build_session_payload,
    list_sessions,
    random_session_date,
)

STATIC = Path(__file__).resolve().parent / "static"
PATHS_FILE = ROOT / "paths.json"

app = FastAPI(title="ORB Replay HUD", version="1.0")


def _defaults() -> dict:
    if PATHS_FILE.exists():
        return json.loads(PATHS_FILE.read_text(encoding="utf-8")).get("defaults", {})
    return {}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/bot-config")
def api_bot_config():
    """Verified live bot policy — same source as orb_backtest_core."""
    paths = json.loads(PATHS_FILE.read_text(encoding="utf-8")) if PATHS_FILE.exists() else {}
    try:
        snap = bootstrap(paths)
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc
    return {
        "bot_version": snap.get("bot_version"),
        "orb_bot_root": snap.get("orb_bot_root"),
        "orb_config_path": snap.get("orb_config_path"),
        "orb_preset": snap.get("orb_preset"),
        "orb_window_label": snap.get("orb_window_label"),
        "risk_pct": snap.get("risk_pct"),
        "avoid_wednesday": snap.get("avoid_wednesday"),
        "min_orb_range": snap.get("min_orb_range"),
        "dir_filter": snap.get("dir_filter"),
        "runner_trail_after_scale": snap.get("runner_trail_after_scale"),
        "runner_trail_hwm_ticks": snap.get("runner_trail_hwm_ticks"),
        "scale_exit_label": snap.get("scale_exit_label"),
        "execution_logic_fingerprint": snap.get("execution_logic_fingerprint"),
        "label": snap.get("label"),
    }


@app.get("/api/defaults")
def api_defaults():
    d = _defaults()
    paths = json.loads(PATHS_FILE.read_text(encoding="utf-8")) if PATHS_FILE.exists() else {}
    return {
        "capital": d.get("capital", 100_000),
        "slippage_points": d.get("slippage_points", 1.0),
        "entry_tf": d.get("entry_tf", 15),
        "spread_ticks": d.get("spread_ticks", 0),
        "data_csv": paths.get("nq_5m_csv"),
    }


@app.get("/api/sessions")
def api_sessions(
    start: str | None = None,
    end: str | None = None,
):
    # Default: last ~2 years of sessions (avoids scanning full 18yr file on every page load)
    if not start and not end:
        from datetime import date, timedelta
        end_d = date.today()
        start = (end_d - timedelta(days=730)).isoformat()
        end = end_d.isoformat()
    try:
        sessions = list_sessions(start, end)
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc
    bank = IssueBank()
    issue_dates = set(bank.open_session_dates())
    return {
        "count": len(sessions),
        "sessions": sessions,
        "issue_dates": sorted(issue_dates),
    }


@app.get("/api/sessions/adjacent")
def api_adjacent_session(
    session_date: str = Query(..., alias="date", description="Current session YYYY-MM-DD"),
    direction: int = Query(..., ge=-1, le=1, description="-1 prev, +1 next"),
):
    try:
        sd = date.fromisoformat(session_date[:10])
        nxt = adjacent_session(sd, direction)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc
    return {"date": nxt, "direction": direction}


@app.get("/api/sessions/random")
def api_random_session():
    try:
        picked = random_session_date()
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc
    if not picked:
        raise HTTPException(404, "No sessions in dataset")
    return {"date": picked}


@app.get("/api/issue-bank")
def api_issue_bank():
    bank = IssueBank()
    return {
        "summary": bank.summary(),
        "open_issues": bank.open_issues(),
        "session_dates": bank.open_session_dates(),
    }


@app.get("/api/session/{session_date}")
def api_session(
    session_date: str,
    capital: float = Query(default=100_000.0, gt=0),
    entry_tf: int = Query(default=15),
    slippage_points: float = Query(default=1.0, ge=0),
    spread_ticks: int = Query(default=0, ge=0),
):
    try:
        sd = date.fromisoformat(session_date[:10])
        payload = build_session_payload(
            sd,
            capital=capital,
            entry_tf=entry_tf,
            slippage_points=slippage_points,
            spread_ticks=spread_ticks,
        )
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc
    return JSONResponse(payload)


app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


def main() -> int:
    import argparse
    import uvicorn

    parser = argparse.ArgumentParser(description="ORB Replay HUD")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args()

    print("=" * 50)
    print("  ORB Replay HUD")
    print(f"  http://{args.host}:{args.port}")
    print("  Day-by-day replay · speed controls · issue bank")
    print("=" * 50)

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())