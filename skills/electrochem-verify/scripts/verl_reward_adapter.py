#!/usr/bin/env python3
"""verl-compatible verifiable physics reward adapter (RLVR).

Exposes `compute_score(data_source, solution_str, ground_truth, extra_info=None)`
matching the custom reward function interface commonly used in `verl` post-training
pipelines without requiring `verl` to be installed locally for unit testing.
"""

from __future__ import annotations

import json
import re
from typing import Any

from comsol_mcp_interface import audit_comsol_spec
from verify_echem import audit_electrochemistry
from verify_mass_energy import audit_mass_energy
from verify_tea import audit_tea
from verify_comsol_artifacts import audit_artifacts

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def extract_json_payload(solution_str: str) -> dict[str, Any] | None:
    """Extract the last JSON object from fenced code blocks or raw JSON text."""
    matches = _JSON_BLOCK_RE.findall(solution_str)
    candidates = list(reversed(matches)) if matches else [solution_str.strip()]
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return None


def verify_by_domain(
    domain: str, payload: dict[str, Any], required_checks: list[str] | None = None
) -> dict[str, Any]:
    """Dispatch deterministic verification according to task domain."""
    if domain == "electrochemistry":
        return audit_electrochemistry(payload, required_checks).to_dict()
    if domain in {"pem", "ptl_saf", "mass_energy"}:
        if "process_type" not in payload and domain in {"pem", "ptl_saf"}:
            payload = {**payload, "process_type": domain}
        return audit_mass_energy(payload, required_checks).to_dict()
    if domain == "comsol":
        return audit_comsol_spec(payload, required_checks).to_dict()
    if domain == "tea":
        return audit_tea(payload).to_dict()
    if domain == "comsol_artifacts":
        root = payload.get("root")
        manifest = payload.get("manifest")
        if not isinstance(root, str) or not isinstance(manifest, dict):
            return {"passed": False, "verdict": "FAIL", "score": 0.0,
                    "blockers": [{"code": "BLOCKER_COMSOL_INVALID_MANIFEST", "message": "comsol_artifacts requires root and manifest."}],
                    "warnings": [], "computed": {}, "executed_checks": []}
        from pathlib import Path
        return audit_artifacts(manifest, Path(root))
    raise ValueError(f"Unsupported verification domain: {domain}")


def compute_score(
    data_source: str,
    solution_str: str,
    ground_truth: dict[str, Any] | None = None,
    extra_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute scalar verifiable reward in [0.0, 1.0] plus structured diagnostics.

    Reward shaping (anti-reward-hacking):
      - Unparseable JSON output -> 0.0
      - Any hard physical BLOCKER -> 0.0 (non-negotiable physics gate)
      - Physics PASS -> verifier score (0.5..1.0), optionally combined with
        ground-truth target checks (e.g. expected_verdict or target ranges).
    """
    payload = extract_json_payload(solution_str)
    if payload is None:
        return {
            "score": 0.0,
            "passed": False,
            "reason": "FORMAT_ERROR: Could not extract valid JSON payload from solution_str.",
            "diagnostics": {},
        }

    domain = (extra_info or {}).get("domain") or _infer_domain(data_source, payload)
    report = verify_by_domain(domain, payload, (extra_info or {}).get("required_checks"))

    # Mode A: Audit classification task (ground_truth asks whether a claim is valid/invalid)
    if isinstance(ground_truth, dict) and "expected_verdict" in ground_truth:
        predicted_verdict = payload.get("audit_verdict")
        expected_verdict = ground_truth["expected_verdict"]
        exact_match = predicted_verdict == expected_verdict
        return {
            "score": 1.0 if exact_match else 0.0,
            "passed": exact_match,
            "reason": "AUDIT_MATCH" if exact_match else f"Expected {expected_verdict}, got {predicted_verdict}",
            "diagnostics": report,
        }

    # Mode B: Scientific parameter / hypothesis synthesis task (must satisfy physics laws)
    if not report["passed"]:
        blocker_codes = [b["code"] for b in report.get("blockers", [])]
        return {
            "score": 0.0,
            "passed": False,
            "reason": f"PHYSICS_BLOCKER: {', '.join(blocker_codes)}",
            "diagnostics": report,
        }

    score = float(report["score"])
    return {
        "score": round(score, 4),
        "passed": True,
        "reason": report["verdict"],
        "diagnostics": report,
    }


def _infer_domain(data_source: str, payload: dict[str, Any]) -> str:
    ds = (data_source or "").lower()
    if "comsol" in ds or "mesh_elements" in payload:
        if "artifact" in ds or "manifest" in ds:
            return "comsol_artifacts"
        return "comsol"
    if "tea" in ds or "reference_year" in payload:
        return "tea"
    if "saf" in ds or "saf_output_kg_per_h" in payload:
        return "ptl_saf"
    if "pem" in ds or "specific_energy_kwh_per_kg_h2" in payload:
        return "pem"
    return "electrochemistry"
