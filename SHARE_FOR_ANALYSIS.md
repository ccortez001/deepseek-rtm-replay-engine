# ORB Replay Shell — analysis bundle

This package is the **replay HUD shell** around the canonical ORB trading bot. The shell does **not** duplicate strategy logic; it delegates trades, chart annotations, and policy to the GitHub bot via `replay_hud/bot_bridge.py`.

## What to analyze

| Layer | Role | Key files |
|-------|------|-----------|
| **Replay HUD (browser)** | Bar-by-bar chart, scrubber, equity panel, decision log | `replay_hud/static/replay.js`, `index.html`, `replay.css` |
| **API server** | Serves sessions as JSON | `replay_hud/server.py` |
| **Session builder** | One trading day payload (bars, fills, equity_log, chart_annotations) | `replay_hud/session_builder.py` |
| **Bot bridge** | Single gateway to live bot code — no forked rules | `replay_hud/bot_bridge.py`, `orb_loader.py` |
| **Presentation** | Human-readable decision log (not execution truth) | `replay_hud/decision_explainer.py` |
| **Batch replay** | Multi-day backtest CLI | `run_replay.py`, `execution_audit.py` |
| **Data** | MNQ 5m RTH bars (2008–2026) | `data/MNQ_5m_RTH_local.csv` |

## External dependency (not in this zip)

Strategy truth lives in **[ORB-trading-Bot](https://github.com/ccortez001/ORB-trading-Bot)** (tested at **v2.8.0**).

The shell imports from the bot repo at runtime:

- `orb_backtest_core.run_backtest()` — trades / legs
- `orb_backtest_chart.trade_chart_annotations()` — chart markers & price lines
- `orb_config` — ORB window, risk %, scale/HWM rules
- `orb_hud_logic.hud_execution_logic()` — policy fingerprint for HUD

Set `orb_bot_root` in `paths.json` to your local clone after `Install-ORB-Bot.bat`.

## Architecture (thin shell)

```
CSV bars → session_builder → bot_bridge.run_session_backtest() → legs
                          → bot_bridge.build_replay_chart_annotations() → chart_annotations
                          → decision_explainer (labels only)
                          → JSON payload → replay.js (TradingView Lightweight Charts)
```

Replay JS paints **only** from `chart_annotations` and `equity_log` — not from duplicated ORB math.

## Quick start (after unpacking)

1. Clone ORB-trading-Bot and install venv (`Install-ORB-Bot.bat`).
2. Edit `paths.json` → set `orb_bot_root` to that folder.
3. Put `MNQ_5m_RTH_local.csv` in `data/` (included in full zip; extract from `data/MNQ_5m_RTH_local.csv.zip` in slim zip).
4. Run `start_replay_hud.bat` → open http://127.0.0.1:8090
5. Smoke test: `python check_setup.py`

## Data file

| File | Rows | Range | Size |
|------|------|-------|------|
| `data/MNQ_5m_RTH_local.csv` | 365,438 | 2008-01-02 → 2026-06-24 RTH | ~23 MB |

Columns: `datetime`, `open`, `high`, `low`, `close`, `volume` (5-minute bars, US/Eastern RTH).

## Sample API payload

`samples/session_2024-06-12_sample.json` — one traded Wednesday (2024-06-12) with trimmed bars so you can inspect JSON shape without loading the server.

## Suggested analysis questions for DeepSeek

1. Is the shell truly thin — any strategy logic that should move into the bot?
2. Equity / MTM updates in `replay.js` — correctness and edge cases.
3. Session payload schema — missing fields, redundancy, API ergonomics.
4. Performance: loading 365k-bar CSV per request vs caching.
5. How to test replay HUD without the full bot repo (mocks / contract tests).

## Package variants

- **`ORB-Replay-Shell-full.zip`** — code + uncompressed CSV (~47 MB). Upload as-is to DeepSeek.
- **`ORB-Replay-Shell-slim.zip`** — code + CSV zipped (~6 MB). Unzip `data/*.csv.zip` before running.

Built by `package_share.ps1`.