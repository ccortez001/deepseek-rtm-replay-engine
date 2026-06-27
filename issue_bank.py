#!/usr/bin/env python3
"""Persistent issue databank — store, index, and verify mechanical replay issues."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from execution_audit import AuditIssue, SEVERITY_ERROR, SEVERITY_WARNING

ROOT = Path(__file__).resolve().parent
BANK_DIR = ROOT / "issue_bank"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class IssueBank:
    def __init__(self, bank_dir: Path | None = None) -> None:
        self.bank_dir = bank_dir or BANK_DIR
        self.bank_dir.mkdir(parents=True, exist_ok=True)
        self.issues_file = self.bank_dir / "issues.jsonl"
        self.index_file = self.bank_dir / "index.json"
        self.sessions_dir = self.bank_dir / "sessions"
        self.sessions_dir.mkdir(exist_ok=True)
        self._index = self._load_index()

    def _load_index(self) -> dict[str, Any]:
        if self.index_file.exists():
            return json.loads(self.index_file.read_text(encoding="utf-8"))
        return {"issues": {}, "by_date": {}, "by_code": {}, "open_count": 0}

    def _save_index(self) -> None:
        self._index["open_count"] = sum(
            1 for v in self._index["issues"].values() if v.get("status") == "open"
        )
        self.index_file.write_text(json.dumps(self._index, indent=2), encoding="utf-8")

    def record_issues(
        self,
        issues: list[AuditIssue],
        *,
        run_id: str,
        replay_cmd: str,
        session_payload: dict[str, Any] | None = None,
    ) -> list[str]:
        """Append issues; return new/updated issue_ids."""
        touched: list[str] = []
        for issue in issues:
            if issue.severity not in (SEVERITY_ERROR, SEVERITY_WARNING):
                continue
            iid = issue.issue_id
            record = {
                **issue.to_dict(),
                "status": "open",
                "first_seen": _now(),
                "last_seen": _now(),
                "run_id": run_id,
                "replay_cmd": replay_cmd,
            }
            existing = self._index["issues"].get(iid)
            if existing:
                record["first_seen"] = existing.get("first_seen", record["first_seen"])
                record["status"] = existing.get("status", "open")
                if record["status"] == "fixed":
                    record["status"] = "open"
                    record["reopened_at"] = _now()
            else:
                with self.issues_file.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record) + "\n")

            self._index["issues"][iid] = record
            self._index["by_date"].setdefault(issue.session_date, [])
            if iid not in self._index["by_date"][issue.session_date]:
                self._index["by_date"][issue.session_date].append(iid)
            self._index["by_code"].setdefault(issue.code, [])
            if iid not in self._index["by_code"][issue.code]:
                self._index["by_code"][issue.code].append(iid)
            touched.append(iid)

            if session_payload:
                sp = self.sessions_dir / f"{issue.session_date}.json"
                payload = {
                    "session_date": issue.session_date,
                    "updated_at": _now(),
                    "run_id": run_id,
                    "issues": [
                        self._index["issues"][x]
                        for x in self._index["by_date"].get(issue.session_date, [])
                        if self._index["issues"][x].get("status") == "open"
                    ],
                    **session_payload,
                }
                sp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

        self._save_index()
        return touched

    def mark_session_fixed(self, session_date: str, *, note: str = "") -> int:
        ids = self._index["by_date"].get(session_date, [])
        return self.mark_fixed(ids, note=note)

    def mark_fixed(self, issue_ids: list[str], *, note: str = "") -> int:
        n = 0
        for iid in issue_ids:
            rec = self._index["issues"].get(iid)
            if not rec or rec.get("status") == "fixed":
                continue
            rec["status"] = "fixed"
            rec["fixed_at"] = _now()
            if note:
                rec["fix_note"] = note
            with self.issues_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({**rec, "event": "fixed"}) + "\n")
            n += 1
        self._save_index()
        return n

    def open_session_dates(self) -> list[str]:
        dates = set()
        for iid, rec in self._index["issues"].items():
            if rec.get("status") == "open":
                dates.add(rec["session_date"])
        return sorted(dates)

    def open_issues(self) -> list[dict[str, Any]]:
        return [v for v in self._index["issues"].values() if v.get("status") == "open"]

    def summary(self) -> dict[str, Any]:
        open_issues = self.open_issues()
        by_code: dict[str, int] = {}
        for rec in open_issues:
            by_code[rec["code"]] = by_code.get(rec["code"], 0) + 1
        return {
            "open_count": len(open_issues),
            "session_count": len(self.open_session_dates()),
            "by_code": by_code,
            "bank_dir": str(self.bank_dir),
        }

    def write_manifest(self, run_id: str, manifest: dict[str, Any]) -> Path:
        runs = self.bank_dir / "runs"
        runs.mkdir(exist_ok=True)
        path = runs / f"{run_id}.json"
        path.write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
        return path