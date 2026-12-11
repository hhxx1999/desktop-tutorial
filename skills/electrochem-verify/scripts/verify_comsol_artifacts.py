#!/usr/bin/env python3
"""Deterministically reconcile sanitized COMSOL run manifests, files, and logs."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

FATAL_PATTERNS = (
    re.compile(r"RuntimeError:\s*no voltage expression worked", re.I),
    re.compile(r"Failed to find a solution", re.I),
    re.compile(r"\bNaN\b", re.I),
)


def sha16(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()[:16].upper()


def audit_artifacts(manifest: dict[str, Any], root: Path) -> dict[str, Any]:
    blockers: list[dict[str, Any]] = []
    checked_files = 0
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        blockers.append({"code": "BLOCKER_COMSOL_MANIFEST_CASES", "message": "manifest.cases must be a non-empty list."})
        cases = []
    base = root.resolve()
    for case in cases:
        if not isinstance(case, dict):
            blockers.append({"code": "BLOCKER_COMSOL_INVALID_CASE", "message": "Each case must be an object."})
            continue
        cid = str(case.get("case_id", "<unknown>"))
        if case.get("exit_code") != 0:
            blockers.append({"code": "BLOCKER_COMSOL_SOLVER_EXIT", "message": "Solver exit code is not zero.", "evidence": {"case_id": cid, "exit_code": case.get("exit_code")}})
        files = case.get("files")
        logs = case.get("logs")
        if not isinstance(files, list) or not files or not isinstance(logs, list) or not logs:
            blockers.append({"code": "BLOCKER_COMSOL_CASE_EVIDENCE_MISSING", "message": "Each case needs artifact file entries and solver/post-processing logs.",
                             "evidence": {"case_id": cid, "files_present": bool(files), "logs_present": bool(logs)}})
        for entry in files if isinstance(files, list) else []:
            rel = entry.get("path") if isinstance(entry, dict) else None
            if not isinstance(rel, str):
                blockers.append({"code": "BLOCKER_COMSOL_FILE_ENTRY", "message": "File entry needs a relative path.", "evidence": {"case_id": cid}})
                continue
            path = (base / rel).resolve()
            if path != base and base not in path.parents:
                blockers.append({"code": "BLOCKER_COMSOL_PATH_ESCAPE", "message": "Artifact path escapes the supplied root.", "evidence": {"case_id": cid, "path": rel}})
                continue
            if not path.is_file():
                blockers.append({"code": "BLOCKER_COMSOL_ARTIFACT_MISSING", "message": "Manifest artifact does not exist.", "evidence": {"case_id": cid, "path": rel}})
                continue
            checked_files += 1
            size, digest = path.stat().st_size, sha16(path)
            if entry.get("bytes") != size or str(entry.get("sha16", "")).upper() != digest:
                blockers.append({"code": "BLOCKER_COMSOL_ARTIFACT_DRIFT", "message": "Artifact size or sha16 differs from manifest.",
                                 "evidence": {"case_id": cid, "path": rel, "expected_bytes": entry.get("bytes"), "actual_bytes": size,
                                              "expected_sha16": entry.get("sha16"), "actual_sha16": digest}})
        for log_rel in logs if isinstance(logs, list) else []:
            path = (base / str(log_rel)).resolve()
            if path != base and base not in path.parents:
                blockers.append({"code": "BLOCKER_COMSOL_PATH_ESCAPE", "message": "Log path escapes the supplied root.", "evidence": {"case_id": cid, "path": str(log_rel)}})
                continue
            if not path.is_file():
                blockers.append({"code": "BLOCKER_COMSOL_LOG_MISSING", "message": "Log file does not exist.", "evidence": {"case_id": cid, "path": str(log_rel)}})
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for pattern in FATAL_PATTERNS:
                match = pattern.search(text)
                if match:
                    blockers.append({"code": "BLOCKER_COMSOL_FATAL_LOG", "message": "Fatal solver/post-processing text found.",
                                     "evidence": {"case_id": cid, "path": str(log_rel), "matched_text": match.group(0)}})
    passed = not blockers
    return {"passed": passed, "verdict": "PASS" if passed else "FAIL", "score": 1.0 if passed else 0.0,
            "blockers": blockers, "warnings": [], "computed": {"checked_files": checked_files, "case_count": len(cases)},
            "executed_checks": ["solver_exit_codes", "artifact_bytes_sha16", "fatal_log_scan"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--root", required=True, type=Path, help="Root directory for sanitized artifacts and logs")
    args = parser.parse_args()
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("Manifest must be a JSON object.")
        report = audit_artifacts(manifest, args.root)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 1
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"passed": False, "verdict": "FAIL", "score": 0.0,
                          "blockers": [{"code": "BLOCKER_COMSOL_INVALID_MANIFEST", "message": str(exc)}],
                          "warnings": [], "computed": {}, "executed_checks": []}, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
