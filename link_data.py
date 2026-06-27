#!/usr/bin/env python3
"""Hard-link local 5m CSV into ORB-trading-Bot/data for dashboard + sandbox."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PATHS = json.loads((ROOT / "paths.json").read_text(encoding="utf-8"))


def main() -> int:
    src = Path(PATHS["nq_5m_csv"]).resolve()
    orb_root = Path(PATHS["orb_bot_root"])
    dest = orb_root / "data" / "MNQ_5m_RTH_local.csv"

    if not src.exists():
        print(f"Missing converted CSV. Run convert_nq_data.py first.\n  {src}")
        return 1

    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if dest.samefile(src):
            print(f"Already linked: {dest}")
            return 0
        dest.unlink()

    try:
        os.link(src, dest)
        print(f"Hard-linked:\n  {dest}\n  -> {src}")
    except OSError as exc:
        print(f"Hard link failed ({exc}). Copying instead …")
        import shutil
        shutil.copy2(src, dest)
        print(f"Copied to: {dest}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())