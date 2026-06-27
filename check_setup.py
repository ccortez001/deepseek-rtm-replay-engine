#!/usr/bin/env python3
"""Verify local replay engine prerequisites."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PATHS = json.loads((ROOT / "paths.json").read_text(encoding="utf-8"))


def ok(msg: str) -> None:
    print(f"  OK  {msg}")


def fail(msg: str) -> None:
    print(f"  FAIL {msg}")


def main() -> int:
    print("ORB Replay — setup check\n")
    errors = 0

    orb_root = Path(PATHS["orb_bot_root"])
    py = orb_root / ".venv" / "Scripts" / "python.exe"
    nq_src = Path(PATHS["nq_source"])
    nq_csv = Path(PATHS["nq_5m_csv"])

    if orb_root.exists():
        ok(f"ORB bot repo: {orb_root}")
    else:
        fail(f"ORB bot repo missing: {orb_root}")
        errors += 1

    if py.exists():
        ok(f"Python venv: {py}")
    else:
        fail(f"Python venv missing — run Install-ORB-Bot.bat in the repo")
        errors += 1

    core = orb_root / "orb_backtest_core.py"
    if core.exists():
        ok(f"Replay engine: {core.name}")
    else:
        fail(f"Replay engine missing: {core}")
        errors += 1

    try:
        import sys
        sys.path.insert(0, str(ROOT))
        from replay_hud.bot_bridge import bootstrap

        snap = bootstrap(orb_root=orb_root)
        ok(f"Bot config: {snap.get('orb_config_path')}")
        wed = snap.get("avoid_wednesday")
        preset = snap.get("orb_preset")
        risk = snap.get("risk_pct")
        print(f"  --  Policy: ORB {preset} · risk {risk}% · avoid_wednesday={wed}")
        ver = snap.get("bot_version")
        trail_after = snap.get("runner_trail_after_scale")
        hwm = snap.get("runner_trail_hwm_ticks")
        if ver:
            ok(f"Bot version: {ver}")
        print(f"  --  Trail: HWM {hwm}t after scale {trail_after}")
        if float(risk) != 4.0:
            fail(f"Expected RISK_PCT=4.0 (v2.8.0), got {risk}")
            errors += 1
        if trail_after != 1 or hwm != 4:
            fail(f"Expected HWM 4t@scale1 (v2.8.0), got {hwm}t@{trail_after}")
            errors += 1
        if wed:
            print("  --  WARNING: AVOID_WEDNESDAY=True — bot will skip Wednesdays")
    except Exception as exc:
        fail(f"Bot config verify: {exc}")
        errors += 1

    if nq_src.exists():
        size_mb = nq_src.stat().st_size / (1024 * 1024)
        ok(f"NQ source ({size_mb:.0f} MB): {nq_src.name}")
    else:
        fail(f"NQ source missing: {nq_src}")
        errors += 1

    if nq_csv.exists():
        lines = sum(1 for _ in nq_csv.open(encoding="utf-8")) - 1
        ok(f"5m RTH CSV ({lines:,} bars): {nq_csv}")
    else:
        print(f"  --  5m CSV not built yet — run: python convert_nq_data.py")

    link = orb_root / "data" / "MNQ_5m_RTH_local.csv"
    if link.exists():
        ok(f"Linked in bot repo: data/MNQ_5m_RTH_local.csv")
    else:
        print(f"  --  Not linked to bot repo — run: link_data.bat")


    try:
        import sys
        from datetime import date
        sys.path.insert(0, str(ROOT))
        from replay_hud.session_builder import build_session_payload

        sample = build_session_payload(date(2024, 6, 12), capital=100_000.0)
        ann = sample.get("chart_annotations") or {}
        markers = ann.get("markers") or []
        oct = ann.get("orb_complete_time")
        ok(f"chart_annotations: {len(markers)} markers, orb_complete_time={oct}")
        if not oct:
            fail("orb_complete_time missing on sample session")
            errors += 1
    except Exception as exc:
        fail(f"chart_annotations smoke: {exc}")
        errors += 1

    print()
    if errors:
        print(f"{errors} issue(s) — fix before replay.")
        return 1
    print("Ready. Run: run_replay.bat")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())