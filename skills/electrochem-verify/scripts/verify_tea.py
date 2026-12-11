#!/usr/bin/env python3
"""Fail-closed audit of TEA reporting basis and recalculation agreement."""

from __future__ import annotations

import json
import argparse
import math
import sys
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class TeaReport:
    passed: bool
    verdict: str
    score: float
    blockers: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    computed: dict[str, Any] = field(default_factory=dict)
    executed_checks: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def audit_tea(payload: dict[str, Any]) -> TeaReport:
    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    missing: list[str] = []
    for key in ("reference_year", "electricity_price_usd_per_kwh", "plant_scale", "system_boundary", "capex_basis"):
        if key not in payload or payload[key] in (None, ""):
            missing.append(key)
    if payload.get("lifetime_years") is None and payload.get("discount_rate") is None:
        missing.append("lifetime_years or discount_rate")
    invalid: list[str] = []
    year = payload.get("reference_year")
    if year is not None and (not isinstance(year, int) or isinstance(year, bool) or year < 1900 or year > 2200):
        invalid.append("reference_year")
    price = payload.get("electricity_price_usd_per_kwh")
    if price is not None and (not _finite_number(price) or float(price) < 0):
        invalid.append("electricity_price_usd_per_kwh")
    for key in ("plant_scale", "system_boundary", "capex_basis"):
        if key in payload and (not isinstance(payload[key], str) or not payload[key].strip()):
            invalid.append(key)
    life = payload.get("lifetime_years")
    if life is not None and (not _finite_number(life) or float(life) <= 0):
        invalid.append("lifetime_years")
    rate = payload.get("discount_rate")
    if rate is not None and (not _finite_number(rate) or not 0 <= float(rate) < 1):
        invalid.append("discount_rate")
    if missing or invalid:
        blockers.append({"code": "BLOCKER_TEA_MISSING_BASIS", "message": "Required TEA reporting basis is incomplete.",
                         "evidence": {"missing_fields": missing, "invalid_fields": invalid,
                                      "recognized_top_level_keys": sorted(payload)}})

    checks: list[str] = []
    computed: dict[str, Any] = {}
    ref = payload.get("recalculated_value")
    reported = payload.get("reported_value")
    if _finite_number(ref) and _finite_number(reported):
        checks.append("tea_recalculation_agreement")
        ref_f, reported_f = float(ref), float(reported)
        denom = abs(ref_f)
        if denom == 0:
            err = 0.0 if reported_f == 0 else math.inf
        else:
            err = abs(reported_f - ref_f) / denom * 100.0
        computed["relative_error_pct"] = err if math.isfinite(err) else None
        computed["reported_value"] = reported_f
        computed["recalculated_value"] = ref_f
        if err <= 2.0:
            computed["delivery_mode"] = "point"
        elif err <= 5.0:
            interval = payload.get("reported_interval")
            if not (isinstance(interval, dict) and _finite_number(interval.get("lower")) and _finite_number(interval.get("upper"))
                    and float(interval["lower"]) <= min(ref_f, reported_f) <= max(ref_f, reported_f) <= float(interval["upper"])):
                blockers.append({"code": "BLOCKER_TEA_RANGE_REQUIRED", "message": "2-5% disagreement requires a reported interval covering both values.",
                                 "evidence": {"relative_error_pct": err, "reported_interval": interval}})
            else:
                computed["delivery_mode"] = "interval_only"
                warnings.append({"code": "WARN_TEA_RECALCULATION_DIVERGENCE", "message": "2-5% recalculation disagreement: report an interval, not a single point.",
                                 "evidence": {"relative_error_pct": err}})
        else:
            computed["delivery_mode"] = "blocked"
            blockers.append({"code": "BLOCKER_TEA_RECALCULATION_DIVERGENCE", "message": ">5% disagreement blocks delivery of a point value.",
                             "evidence": {"relative_error_pct": err}})
    else:
        blockers.append({"code": "BLOCKER_TEA_MISSING_RECALCULATION", "message": "Finite reported_value and recalculated_value are required.",
                         "evidence": {"reported_value": reported, "recalculated_value": ref}})
    passed = not blockers
    return TeaReport(passed, "FAIL" if not passed else ("PASS_WITH_WARNINGS" if warnings else "PASS"),
                     0.0 if not passed else (0.8 if warnings else 1.0), blockers, warnings, computed, checks)


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def main() -> int:
    try:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--input", type=str, help="JSON input file; defaults to stdin")
        args = parser.parse_args()
        if args.input:
            with open(args.input, "r", encoding="utf-8") as f:
                payload = json.load(f)
        else:
            payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            raise ValueError("Input must be a JSON object.")
        report = audit_tea(payload)
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if report.passed else 1
    except (json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"passed": False, "verdict": "FAIL", "score": 0.0,
                          "blockers": [{"code": "BLOCKER_TEA_INVALID_INPUT", "message": str(exc)}],
                          "warnings": [], "computed": {}, "executed_checks": []}, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
