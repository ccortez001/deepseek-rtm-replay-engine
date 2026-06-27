#!/usr/bin/env python3
"""
Lightweight replay audit — structural checks only.

Strategy rules are NOT re-implemented here. If run_backtest() produced the legs,
the bot logic already applied. This module only catches data issues and obvious
contradictions with live orb_config policy flags.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pandas as pd

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"
SEVERITY_INFO = "info"


@dataclass
class AuditIssue:
    session_date: str
    code: str
    message: str
    severity: str = SEVERITY_ERROR
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def issue_id(self) -> str:
        raw = f"{self.session_date}|{self.code}|{self.message}"
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        return {
            "issue_id": self.issue_id,
            "session_date": self.session_date,
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "detail": self.detail,
        }


def config_snapshot() -> dict[str, Any]:
    from replay_hud.bot_bridge import policy_snapshot

    return policy_snapshot()


def audit_session(
    session_date: date,
    day_df: pd.DataFrame,
    legs: list[Any],
    *,
    symbol: str = "MNQ",
    entry_tf: int = 15,
    tick: float = 0.25,
    config_snapshot: dict[str, Any] | None = None,
) -> list[AuditIssue]:
    """Structural audit — does not duplicate orb_backtest_core strategy rules."""
    import orb_config as config

    issues: list[AuditIssue] = []
    sd = session_date.isoformat()

    if day_df.empty:
        issues.append(AuditIssue(sd, "NO_BARS", "Session has no RTH bars", SEVERITY_ERROR))
        return issues

    entries = [l for l in legs if getattr(l, "side", None) == "entry"]
    max_trades = int(config.MAX_TRADES_DAY)

    if config.AVOID_WEDNESDAY and session_date.weekday() == 2 and entries:
        issues.append(AuditIssue(
            sd, "WEDNESDAY_TRADE",
            "Trade on Wednesday but AVOID_WEDNESDAY=True in orb_config",
            SEVERITY_ERROR,
            {"entries": len(entries)},
        ))

    if len(entries) > max_trades:
        issues.append(AuditIssue(
            sd, "MAX_TRADES_EXCEEDED",
            f"{len(entries)} entries exceed MAX_TRADES_DAY={max_trades}",
            SEVERITY_ERROR,
            {"entry_count": len(entries)},
        ))

    for ent in entries:
        if int(getattr(ent, "qty", 0)) <= 0:
            issues.append(AuditIssue(
                sd, "INVALID_QTY",
                f"Entry qty={getattr(ent, 'qty', 0)}",
                SEVERITY_ERROR,
                {"tag": getattr(ent, "tag", "")},
            ))

    gaps = day_df["datetime"].diff().dt.total_seconds() / 60.0
    big_gaps = day_df.loc[gaps > 10, "datetime"]
    if len(big_gaps) > 3:
        issues.append(AuditIssue(
            sd, "DATA_GAPS",
            f"{len(big_gaps)} bar gaps >10m may skew execution timing",
            SEVERITY_WARNING,
            {"gap_count": int(len(big_gaps))},
        ))

    return issues