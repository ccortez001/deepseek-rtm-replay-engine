#!/usr/bin/env python3
"""
Convert FirstRate NQ 1m or 5m continuous data → bot-ready 5m RTH CSV.

Local-only pipeline — does not touch the GitHub repo until you confirm results.
Output format matches ORB-trading-Bot data/MNQ_5m_RTH_firstrate.csv.
"""

from __future__ import annotations

import argparse
import io
import json
import zipfile
from datetime import time as dt_time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

ET = ZoneInfo("America/New_York")
RTH_START = dt_time(9, 30)
RTH_END = dt_time(16, 0)
COLUMNS = ["datetime", "open", "high", "low", "close", "volume"]
CHUNK_ROWS = 500_000
ROOT = Path(__file__).resolve().parent
PATHS_FILE = ROOT / "paths.json"


def load_paths() -> dict:
    if PATHS_FILE.exists():
        return json.loads(PATHS_FILE.read_text(encoding="utf-8"))
    return {}


def open_firstrate_txt(path: Path):
    if path.suffix.lower() == ".zip":
        zf = zipfile.ZipFile(path)
        names = sorted([n for n in zf.namelist() if n.lower().endswith(".txt")], key=len)
        if not names:
            raise ValueError(f"No .txt member in zip: {path}")
        inner = names[0]
        print(f"Reading zip member: {inner}")
        with zf.open(inner) as raw:
            yield io.TextIOWrapper(raw, encoding="utf-8", errors="replace")
        zf.close()
        return
    with path.open(encoding="utf-8", errors="replace") as fh:
        yield fh


def _localize_naive_et(series: pd.Series) -> pd.Series:
    ts = pd.to_datetime(series, format="%Y-%m-%d %H:%M:%S", errors="coerce")
    bad = ts.isna()
    if bad.any():
        ts2 = pd.to_datetime(series[bad], errors="coerce")
        ts = ts.astype("datetime64[ns]")
        ts.loc[bad] = ts2
    return ts.dt.tz_localize(ET, ambiguous="infer", nonexistent="shift_forward")


def _format_et_iso(series: pd.Series) -> pd.Series:
    return series.dt.tz_convert(ET).map(lambda t: t.isoformat())


def _filter_rth(df: pd.DataFrame) -> pd.DataFrame:
    t = df["datetime"].dt.time
    return df.loc[(t >= RTH_START) & (t < RTH_END)].copy()


def _resample_to_5m(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    df = df.sort_values("datetime").set_index("datetime")
    out = df.resample("5min", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )
    out = out.dropna(subset=["open", "high", "low", "close"]).reset_index()
    return out


def _infer_bar_minutes(path: Path) -> int:
    sample = []
    for fh in open_firstrate_txt(path):
        for line in fh:
            if not line.strip():
                continue
            sample.append(line.strip())
            if len(sample) >= 3:
                break
        break
    if len(sample) < 2:
        return 5
    t0 = pd.to_datetime(sample[0].split(",")[0])
    t1 = pd.to_datetime(sample[1].split(",")[0])
    delta = int((t1 - t0).total_seconds() / 60)
    return delta if delta in (1, 5, 15) else 5


def convert_to_rth_csv(
    input_path: Path,
    output_path: Path,
    *,
    source_bar_minutes: int | None = None,
) -> pd.DataFrame:
    src = input_path
    if not src.exists():
        raise FileNotFoundError(f"Input not found: {src}")

    bar_min = source_bar_minutes or _infer_bar_minutes(src)
    print(f"Source bar size: {bar_min}m")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_1m = output_path.with_suffix(".rth_1m.tmp.csv") if bar_min == 1 else None
    tmp = output_path.with_suffix(".csv.tmp")
    for p in (tmp, tmp_1m):
        if p and p.exists():
            p.unlink()

    total_in = 0
    total_rth = 0
    header_written = False

    if bar_min == 1:
        for fh in open_firstrate_txt(src):
            reader = pd.read_csv(
                fh,
                names=COLUMNS,
                header=None,
                chunksize=CHUNK_ROWS,
                dtype={"open": float, "high": float, "low": float, "close": float, "volume": float},
            )
            for chunk in reader:
                total_in += len(chunk)
                chunk["datetime"] = _localize_naive_et(chunk["datetime"])
                chunk = chunk.dropna(subset=["datetime", "open", "high", "low", "close"])
                chunk = _filter_rth(chunk)
                if chunk.empty:
                    continue
                total_rth += len(chunk)
                chunk["datetime"] = _format_et_iso(chunk["datetime"])
                chunk.to_csv(tmp_1m, mode="a", header=not header_written, index=False)
                header_written = True
                if total_in % (CHUNK_ROWS * 2) == 0:
                    print(f"  … {total_in:,} rows read, {total_rth:,} RTH 1m bars written")

        if not header_written:
            raise RuntimeError("No RTH bars produced — check input format")

        print(f"Resampling {total_rth:,} RTH 1m bars → 5m …")
        header_written = False
        total_out = 0
        reader = pd.read_csv(tmp_1m, chunksize=CHUNK_ROWS)
        day_buf: list[pd.DataFrame] = []
        last_day = None

        def flush_day(buf: list[pd.DataFrame]) -> int:
            nonlocal header_written, total_out
            if not buf:
                return 0
            day_df = pd.concat(buf, ignore_index=True)
            day_df["datetime"] = pd.to_datetime(day_df["datetime"], utc=True).dt.tz_convert(ET)
            bars_5m = _resample_to_5m(day_df)
            if bars_5m.empty:
                return 0
            bars_5m["datetime"] = _format_et_iso(bars_5m["datetime"])
            bars_5m.to_csv(tmp, mode="a", header=not header_written, index=False)
            header_written = True
            n = len(bars_5m)
            total_out += n
            return n

        for chunk in reader:
            chunk["datetime"] = pd.to_datetime(chunk["datetime"], utc=True).dt.tz_convert(ET)
            chunk["session_date"] = chunk["datetime"].dt.date
            for session_date, day_df in chunk.groupby("session_date", sort=True):
                if last_day is not None and session_date != last_day:
                    flush_day(day_buf)
                    day_buf = []
                day_buf.append(day_df.drop(columns=["session_date"]))
                last_day = session_date
        flush_day(day_buf)
        tmp_1m.unlink(missing_ok=True)
    else:
        total_out = 0
        for fh in open_firstrate_txt(src):
            reader = pd.read_csv(
                fh,
                names=COLUMNS,
                header=None,
                chunksize=CHUNK_ROWS,
                dtype={"open": float, "high": float, "low": float, "close": float, "volume": float},
            )
            for chunk in reader:
                total_in += len(chunk)
                chunk["datetime"] = _localize_naive_et(chunk["datetime"])
                chunk = chunk.dropna(subset=["datetime", "open", "high", "low", "close"])
                chunk = _filter_rth(chunk)
                if chunk.empty:
                    continue
                chunk["datetime"] = _format_et_iso(chunk["datetime"])
                total_out += len(chunk)
                chunk.to_csv(tmp, mode="a", header=not header_written, index=False)
                header_written = True
                if total_in % (CHUNK_ROWS * 2) == 0:
                    print(f"  … {total_in:,} rows read, {total_out:,} RTH 5m bars written")

        if not header_written:
            raise RuntimeError("No RTH bars produced — check input format")

    out_df = pd.read_csv(tmp)
    out_df = out_df.drop_duplicates(subset=["datetime"]).sort_values("datetime")
    out_df.to_csv(output_path, index=False)
    tmp.unlink(missing_ok=True)

    print(
        f"Wrote {len(out_df):,} RTH 5m bars → {output_path}\n"
        f"  source rows: {total_in:,} | span: {out_df['datetime'].iloc[0]} … {out_df['datetime'].iloc[-1]}"
    )
    return out_df


def main() -> int:
    paths = load_paths()
    parser = argparse.ArgumentParser(description="FirstRate NQ → local MNQ 5m RTH CSV")
    parser.add_argument("--input", type=Path, default=Path(paths.get("nq_source", "")))
    parser.add_argument("--output", type=Path, default=Path(paths.get("nq_5m_csv", ROOT / "data" / "MNQ_5m_RTH_local.csv")))
    parser.add_argument("--bar-minutes", type=int, default=0, help="Force source bar size (0=auto)")
    args = parser.parse_args()

    if not args.input or not args.input.exists():
        print(f"Missing NQ source file: {args.input}")
        print("Update paths.json or pass --input")
        return 1

    convert_to_rth_csv(
        args.input,
        args.output,
        source_bar_minutes=args.bar_minutes or None,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())