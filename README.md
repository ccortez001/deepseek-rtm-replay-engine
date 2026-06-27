# DeepSeek RTM Replay Engine

**Thin ORB bar-replay HUD** for RTM (ready-to-market) review and external analysis (e.g. DeepSeek).  
This repo is the **shell only** — strategy, fills, and chart annotations delegate to the canonical [ORB-trading-Bot](https://github.com/ccortez001/ORB-trading-Bot) via `replay_hud/bot_bridge.py`.

> **Not a fork of bot logic.** Replay code must not re-implement ORB rules; all trading truth comes from the bot repo at runtime.

## What's included

| Component | Purpose |
|-----------|---------|
| `replay_hud/` | FastAPI server + TradingView-style browser HUD |
| `data/MNQ_5m_RTH_local.csv` | MNQ 5m RTH bars (2008–2026, ~365k rows) |
| `samples/` | Example session JSON payload |
| `run_replay.py` | Batch multi-day backtest CLI |
| `check_setup.py` | Smoke test (bot link + data + v2.8.0 policy) |

## Quick start

1. **Clone this repo**
2. **Clone [ORB-trading-Bot](https://github.com/ccortez001/ORB-trading-Bot)** and run `Install-ORB-Bot.bat`
3. Copy `paths.json.example` → `paths.json` and set `orb_bot_root` to your bot clone
4. Run `start_replay_hud.bat` → open http://127.0.0.1:8090
5. Verify: `python check_setup.py` (use the bot venv Python)

## Architecture

```
CSV bars → session_builder → bot_bridge.run_session_backtest() → legs
                          → bot_bridge.build_replay_chart_annotations()
                          → JSON payload → replay.js (Lightweight Charts)
```

Browser UI reads **`chart_annotations`** and **`equity_log`** only — no duplicated ORB math in JS.

## Data

| File | Rows | Range |
|------|------|-------|
| `data/MNQ_5m_RTH_local.csv` | 365,438 | 2008-01-02 → 2026-06-24 ET RTH |

Columns: `datetime`, `open`, `high`, `low`, `close`, `volume`

## For DeepSeek / reviewers

- Read `DEEPSEEK_PROMPT.txt` for review focus areas
- See `samples/session_2024-06-12_sample.json` for API payload shape
- Bot dependency: **ORB-trading-Bot v2.8.0** (4% risk, HWM 4t@scale1, 15m ORB)

## Related repos

- **Strategy / execution truth:** [ORB-trading-Bot](https://github.com/ccortez001/ORB-trading-Bot)

## License

Private research tooling — contact repo owner for use outside personal RTM workflow.