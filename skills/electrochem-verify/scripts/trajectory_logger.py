#!/usr/bin/env python3
"""Structured Research Trajectory logger (JSONL) for multi-turn AI4S / RSI loops.

Captures the failure-to-fix scientific process:
  hypothesis -> deterministic verifier diagnostics -> physical revision -> re-verification
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class TrajectoryTurn:
    turn_index: int
    proposed_payload: dict[str, Any]
    verifier_report: dict[str, Any]
    model_rationale: str = ""
    timestamp_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class ResearchTrajectory:
    task_id: str
    domain: str
    prompt: str
    model_name: str
    turns: list[TrajectoryTurn] = field(default_factory=list)

    def add_turn(
        self,
        proposed_payload: dict[str, Any],
        verifier_report: dict[str, Any],
        model_rationale: str = "",
    ) -> TrajectoryTurn:
        turn = TrajectoryTurn(
            turn_index=len(self.turns),
            proposed_payload=proposed_payload,
            verifier_report=verifier_report,
            model_rationale=model_rationale,
        )
        self.turns.append(turn)
        return turn

    @property
    def initial_passed(self) -> bool:
        return bool(self.turns and self.turns[0].verifier_report.get("passed", False))

    @property
    def final_passed(self) -> bool:
        return bool(self.turns and self.turns[-1].verifier_report.get("passed", False))

    @property
    def self_corrected(self) -> bool:
        return (not self.initial_passed) and self.final_passed

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "domain": self.domain,
            "prompt": self.prompt,
            "model_name": self.model_name,
            "num_turns": len(self.turns),
            "initial_passed": self.initial_passed,
            "final_passed": self.final_passed,
            "self_corrected": self.self_corrected,
            "turns": [asdict(t) for t in self.turns],
        }


def append_trajectory_jsonl(path: str | Path, trajectory: ResearchTrajectory) -> Path:
    """Append one ResearchTrajectory as a single JSON line."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(trajectory.to_dict(), ensure_ascii=False) + "\n")
    return target


def summarize_trajectories_jsonl(path: str | Path) -> dict[str, Any]:
    """Compute pass@1, final pass rate, and self-correction gain from a JSONL log."""
    records = [
        json.loads(line)
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    total = len(records)
    if total == 0:
        return {"total": 0, "initial_pass_rate": 0.0, "final_pass_rate": 0.0, "self_corrected_count": 0}
    init_pass = sum(1 for r in records if r.get("initial_passed"))
    final_pass = sum(1 for r in records if r.get("final_passed"))
    corrected = sum(1 for r in records if r.get("self_corrected"))
    return {
        "total": total,
        "initial_pass_rate": round(init_pass / total, 4),
        "final_pass_rate": round(final_pass / total, 4),
        "self_corrected_count": corrected,
        "gain": round((final_pass - init_pass) / total, 4),
    }
