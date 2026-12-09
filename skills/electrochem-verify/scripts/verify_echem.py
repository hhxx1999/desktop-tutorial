#!/usr/bin/env python3
"""L0/L1 deterministic electrochemistry benchmark and physics auditor.

Checks reference electrode conversions (to RHE), iR compensation direction and
bounds, Faradaic efficiency (FE) charge closure, equilibrium potentials,
overpotential sign, and full-cell energy efficiency (EE) thermodynamic bounds.

Zero third-party dependencies (Python 3.10+ standard library only).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# CODATA 2018 physical constants
FARADAY_C_PER_MOL = 96485.33212
GAS_CONSTANT_J_PER_MOL_K = 8.314462618
STANDARD_TEMP_K = 298.15

# Standard reference potentials at 298.15 K (V vs. SHE)
# Source: A. J. Bard & L. R. Faulkner, Electrochemical Methods.
REFERENCE_POTENTIALS_V_VS_SHE: dict[str, float] = {
    "SHE": 0.000,
    "NHE": 0.000,
    "RHE": 0.000,
    "Ag/AgCl_sat": 0.197,
    "Ag/AgCl_3.5M": 0.205,
    "Ag/AgCl_3M": 0.210,
    "SCE": 0.241,
    "Hg/HgO_1M_KOH": 0.098,
    "Hg/Hg2SO4_sat": 0.640,
}

# Standard equilibrium potentials at 298.15 K (V vs. RHE) and electron counts
# CO2RR values follow S. Nitopi et al., Chem. Rev. 2019, 119, 7610-7672.
REACTION_BENCHMARKS: dict[str, dict[str, Any]] = {
    "HER": {"e0_rhe_v": 0.000, "e0_cell_v": 1.229, "n_electrons": 2, "polarity": "cathodic"},
    "OER": {"e0_rhe_v": 1.229, "e0_cell_v": 1.229, "n_electrons": 4, "polarity": "anodic"},
    "CO": {"e0_rhe_v": -0.106, "e0_cell_v": 1.335, "n_electrons": 2, "polarity": "cathodic"},
    "HCOOH": {"e0_rhe_v": -0.199, "e0_cell_v": 1.428, "n_electrons": 2, "polarity": "cathodic"},
    "CH4": {"e0_rhe_v": 0.169, "e0_cell_v": 1.060, "n_electrons": 8, "polarity": "cathodic"},
    "C2H4": {"e0_rhe_v": 0.064, "e0_cell_v": 1.165, "n_electrons": 12, "polarity": "cathodic"},
    "C2H5OH": {"e0_rhe_v": 0.084, "e0_cell_v": 1.145, "n_electrons": 12, "polarity": "cathodic"},
    "n-C3H7OH": {"e0_rhe_v": 0.095, "e0_cell_v": 1.134, "n_electrons": 18, "polarity": "cathodic"},
}


@dataclass
class Issue:
    code: str
    severity: str  # "BLOCKER" or "WARNING"
    message: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class AuditReport:
    verifier: str
    passed: bool
    verdict: str  # "PASS", "PASS_WITH_WARNINGS", "FAIL"
    score: float
    blockers: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)
    computed: dict[str, Any] = field(default_factory=dict)
    executed_checks: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "verifier": self.verifier,
            "passed": self.passed,
            "verdict": self.verdict,
            "score": round(self.score, 4),
            "blockers": [asdict(b) for b in self.blockers],
            "warnings": [asdict(w) for w in self.warnings],
            "computed": self.computed,
            "executed_checks": self.executed_checks,
        }


def nernst_ph_slope_v(temperature_k: float = STANDARD_TEMP_K) -> float:
    """Return 2.302585 * R * T / F in volts per pH unit."""
    return math.log(10.0) * GAS_CONSTANT_J_PER_MOL_K * temperature_k / FARADAY_C_PER_MOL


def convert_to_rhe(
    potential_v: float,
    reference_electrode: str,
    ph: float,
    temperature_k: float = STANDARD_TEMP_K,
) -> float:
    """Convert measured potential against a reference electrode to V vs. RHE."""
    if reference_electrode == "RHE":
        return potential_v
    if reference_electrode not in REFERENCE_POTENTIALS_V_VS_SHE:
        raise ValueError(f"Unsupported reference electrode: {reference_electrode}")
    e_ref = REFERENCE_POTENTIALS_V_VS_SHE[reference_electrode]
    return potential_v + e_ref + nernst_ph_slope_v(temperature_k) * ph


ECHEM_CHECKS = {"rhe_conversion", "ir_compensation", "overpotential", "fe_closure", "full_cell_ee"}
ECHEM_RECOGNIZED_KEYS = {
    "reaction", "polarity", "temperature_k", "ph", "pressurized", "reference_electrode",
    "measured_potential_v", "reported_rhe_v", "current_ma", "current_density_ma_cm2",
    "area_basis", "rs_ohm", "ir_compensation_fraction", "ir_corrected_potential_v",
    "faradaic_efficiencies_pct", "cell_voltage_v", "reported_ee_pct", "external_heat_input",
    "counter_electrode", "has_membrane_separator",
}


def add_missing_required_checks(
    blockers: list[Issue],
    executed_checks: set[str],
    required_checks: list[str] | None,
    payload: dict[str, Any],
    recognized_keys: set[str],
    check_kind: str = "physics",
) -> None:
    required = set(required_checks or [])
    missing = sorted(required - executed_checks)
    if not executed_checks and not missing:
        missing = [f"at_least_one_{check_kind}_check"]
    if missing:
        recognized = sorted(key for key in payload if key in recognized_keys)
        blockers.append(
            Issue(
                code="BLOCKER_MISSING_REQUIRED_CHECKS",
                severity="BLOCKER",
                message="Required physical checks were not executed; input may be incomplete or use an unsupported shape.",
                evidence={
                    "missing_checks": missing,
                    "required_checks": sorted(required),
                    "executed_checks": sorted(executed_checks),
                    "recognized_top_level_keys": recognized,
                    "provided_top_level_keys": sorted(str(key) for key in payload),
                },
            )
        )


def audit_electrochemistry(
    payload: dict[str, Any], required_checks: list[str] | None = None
) -> AuditReport:
    """Run deterministic L0/L1 electrochemistry physics and benchmark checks.

    Supported payload keys (all optional unless required for a specific check):
      - reaction: str (e.g. "HER", "OER", "CO", "C2H4", "HCOOH", "CH4", "C2H5OH")
      - polarity: "cathodic" | "anodic" (auto-inferred from reaction if omitted)
      - temperature_k: float (default 298.15)
      - ph: float (0..14)
      - reference_electrode: str (key in REFERENCE_POTENTIALS_V_VS_SHE)
      - measured_potential_v: float
      - reported_rhe_v: float (if author already converted to RHE, verifier checks math)
      - current_ma: float (magnitude or signed current in mA)
      - current_density_ma_cm2: float
      - area_basis: "geometric" | "ECSA" | "mass" | None
      - rs_ohm: float (uncompensated solution resistance)
      - ir_compensation_fraction: float (0.0 .. 1.0)
      - ir_corrected_potential_v: float (if author reports iR-corrected potential)
      - faradaic_efficiencies_pct: dict[str, float] (e.g. {"C2H4": 55.0, "CO": 15.0, "H2": 22.0})
      - cell_voltage_v: float (full-cell voltage)
      - reported_ee_pct: float (reported full-cell energy efficiency, %)
      - external_heat_input: bool (default False; allows sub-thermoneutral electrolysis if True)
      - counter_electrode: str (e.g. "Pt", "IrO2", "Graphite")
      - has_membrane_separator: bool
    """
    blockers: list[Issue] = []
    warnings: list[Issue] = []
    computed: dict[str, Any] = {}
    executed_checks: set[str] = set()

    reaction = payload.get("reaction")
    bench = REACTION_BENCHMARKS.get(reaction) if isinstance(reaction, str) else None
    polarity = payload.get("polarity") or (bench["polarity"] if bench else None)

    # 1. Temperature & pH sanity (L0)
    temp_k = payload.get("temperature_k", STANDARD_TEMP_K)
    if not isinstance(temp_k, (int, float)) or temp_k <= 0:
        blockers.append(
            Issue(
                code="BLOCKER_INVALID_TEMPERATURE",
                severity="BLOCKER",
                message="Temperature must be strictly positive in Kelvin.",
                evidence={"temperature_k": temp_k},
            )
        )
        temp_k = STANDARD_TEMP_K
    elif temp_k > 373.15 and not payload.get("pressurized", False):
        warnings.append(
            Issue(
                code="WARN_HIGH_TEMP_UNPRESSURIZED",
                severity="WARNING",
                message="Temperature exceeds 373.15 K without pressurized flag; check aqueous phase stability and reference electrode temperature coefficient.",
                evidence={"temperature_k": temp_k},
            )
        )
    computed["temperature_k"] = float(temp_k)
    computed["nernst_slope_v_per_ph"] = round(nernst_ph_slope_v(float(temp_k)), 5)

    ph = payload.get("ph")
    if ph is not None:
        if not isinstance(ph, (int, float)) or ph < -1.0 or ph > 15.5:
            blockers.append(
                Issue(
                    code="BLOCKER_INVALID_PH",
                    severity="BLOCKER",
                    message="pH value is outside realistic aqueous electrolyte range [-1, 15.5].",
                    evidence={"ph": ph},
                )
            )

    # 2. Reference electrode & RHE conversion check
    ref = payload.get("reference_electrode")
    v_meas = payload.get("measured_potential_v")
    v_rhe_reported = payload.get("reported_rhe_v")
    v_rhe_effective: float | None = None

    if ref is not None and ref not in REFERENCE_POTENTIALS_V_VS_SHE:
        blockers.append(
            Issue(
                code="BLOCKER_UNKNOWN_REFERENCE",
                severity="BLOCKER",
                message=f"Unknown reference electrode '{ref}'.",
                evidence={"supported": sorted(REFERENCE_POTENTIALS_V_VS_SHE.keys())},
            )
        )
    elif v_meas is not None:
        if ref is None:
            warnings.append(
                Issue(
                    code="WARN_MISSING_REFERENCE_ELECTRODE",
                    severity="WARNING",
                    message="Measured potential provided without reference_electrode; RHE conversion is unverifiable.",
                )
            )
        elif ref == "RHE":
            v_rhe_effective = float(v_meas)
            computed["e_rhe_v"] = round(v_rhe_effective, 4)
        else:
            if ph is None:
                warnings.append(
                    Issue(
                        code="WARN_MISSING_PH_FOR_RHE",
                        severity="WARNING",
                        message=f"Cannot convert {ref} potential to RHE without pH.",
                    )
                )
            else:
                v_rhe_effective = convert_to_rhe(float(v_meas), ref, float(ph), float(temp_k))
                computed["e_rhe_v"] = round(v_rhe_effective, 4)
                if abs(float(temp_k) - STANDARD_TEMP_K) > 5.0:
                    warnings.append(
                        Issue(
                            code="WARN_REF_TEMP_DRIFT",
                            severity="WARNING",
                            message="Non-ambient temperature detected; reference electrode standard potential E0_ref also drifts with temperature.",
                            evidence={"temperature_k": temp_k, "reference_electrode": ref},
                        )
                    )
                if ref.startswith("Ag/AgCl") and float(ph) >= 12.0:
                    warnings.append(
                        Issue(
                            code="WARN_AGCL_IN_ALKALINE",
                            severity="WARNING",
                            message="Ag/AgCl in strong alkaline electrolyte (pH >= 12) risks liquid junction drift and Ag+ leaching; Hg/HgO or double junction is recommended.",
                            evidence={"reference_electrode": ref, "ph": ph},
                        )
                    )
                if v_rhe_reported is not None:
                    diff = abs(float(v_rhe_reported) - v_rhe_effective)
                    computed["rhe_conversion_error_v"] = round(diff, 4)
                    if diff > 0.020:
                        blockers.append(
                            Issue(
                                code="BLOCKER_RHE_CONVERSION_MISMATCH",
                                severity="BLOCKER",
                                message="Reported RHE potential deviates > 20 mV from Nernst conversion.",
                                evidence={
                                    "reported_rhe_v": v_rhe_reported,
                                    "expected_rhe_v": round(v_rhe_effective, 4),
                                    "delta_v": round(diff, 4),
                                },
                            )
                        )
    elif v_rhe_reported is not None:
        v_rhe_effective = float(v_rhe_reported)
        computed["e_rhe_v"] = round(v_rhe_effective, 4)

    if (
        v_meas is not None
        and isinstance(ref, str)
        and ref in REFERENCE_POTENTIALS_V_VS_SHE
        and (ref == "RHE" or ph is not None)
        and "e_rhe_v" in computed
    ):
        executed_checks.add("rhe_conversion")

    # 3. iR compensation bounds & direction check
    rs_ohm = payload.get("rs_ohm")
    ir_frac = payload.get("ir_compensation_fraction")
    current_ma = payload.get("current_ma")
    j_ma_cm2 = payload.get("current_density_ma_cm2")

    if rs_ohm is not None and rs_ohm < 0:
        blockers.append(
            Issue(
                code="BLOCKER_NEGATIVE_RS",
                severity="BLOCKER",
                message="Uncompensated resistance R_s cannot be negative.",
                evidence={"rs_ohm": rs_ohm},
            )
        )
    if ir_frac is not None:
        if ir_frac < 0.0 or ir_frac > 1.0:
            blockers.append(
                Issue(
                    code="BLOCKER_IR_OVERCOMPENSATION",
                    severity="BLOCKER",
                    message="iR compensation fraction must be in [0.0, 1.0]; >100% creates artificial over-compensation.",
                    evidence={"ir_compensation_fraction": ir_frac},
                )
            )
        elif ir_frac >= 0.99:
            warnings.append(
                Issue(
                    code="WARN_FULL_IR_COMPENSATION",
                    severity="WARNING",
                    message="100% iR compensation reported; reviewers typically require uncompensated data or 80-85% compensation to avoid oscillation artifacts.",
                    evidence={"ir_compensation_fraction": ir_frac},
                )
            )

    if j_ma_cm2 is not None and abs(float(j_ma_cm2)) >= 50.0 and (rs_ohm is None or ir_frac is None):
        warnings.append(
            Issue(
                code="WARN_HIGH_CURRENT_NO_IR_META",
                severity="WARNING",
                message="High current density (|j| >= 50 mA/cm^2) reported without both R_s and iR compensation fraction.",
                evidence={"current_density_ma_cm2": j_ma_cm2},
            )
        )

    if (
        v_rhe_effective is not None
        and rs_ohm is not None
        and rs_ohm >= 0
        and ir_frac is not None
        and 0.0 <= ir_frac <= 1.0
        and current_ma is not None
        and polarity in {"cathodic", "anodic"}
    ):
        executed_checks.add("ir_compensation")
        ir_drop_v = (abs(float(current_ma)) / 1000.0) * float(rs_ohm) * float(ir_frac)
        expected_corr = v_rhe_effective + ir_drop_v if polarity == "cathodic" else v_rhe_effective - ir_drop_v
        computed["ir_drop_v"] = round(ir_drop_v, 4)
        computed["expected_ir_corrected_rhe_v"] = round(expected_corr, 4)
        v_corr_reported = payload.get("ir_corrected_potential_v")
        if v_corr_reported is not None:
            delta_corr = abs(float(v_corr_reported) - expected_corr)
            if delta_corr > 0.020:
                blockers.append(
                    Issue(
                        code="BLOCKER_IR_CORRECTION_SIGN_OR_VALUE",
                        severity="BLOCKER",
                        message="Reported iR-corrected potential disagrees > 20 mV with expected ohmic shift (check sign convention for cathodic vs anodic).",
                        evidence={
                            "polarity": polarity,
                            "reported_ir_corrected_v": v_corr_reported,
                            "expected_ir_corrected_v": round(expected_corr, 4),
                        },
                    )
                )
        v_rhe_effective = expected_corr

    # 4. Overpotential thermodynamic sign check (half-cell)
    if bench is not None and v_rhe_effective is not None:
        executed_checks.add("overpotential")
        e0_rhe = float(bench["e0_rhe_v"])
        overpotential_v = (e0_rhe - v_rhe_effective) if polarity == "cathodic" else (v_rhe_effective - e0_rhe)
        computed["e0_rhe_v"] = e0_rhe
        computed["overpotential_v"] = round(overpotential_v, 4)
        # Allow minor 20 mV Nernst/activity tolerance before flagging hard violation
        if overpotential_v < -0.020 and (j_ma_cm2 is None or abs(float(j_ma_cm2)) > 0.1):
            blockers.append(
                Issue(
                    code="BLOCKER_NEGATIVE_OVERPOTENTIAL",
                    severity="BLOCKER",
                    message=(
                        f"Computed overpotential for {reaction} is negative ({overpotential_v:.3f} V), "
                        "which violates standard thermodynamic onset under ambient non-photo/non-coupled conditions."
                    ),
                    evidence={
                        "reaction": reaction,
                        "e_rhe_v": round(v_rhe_effective, 4),
                        "e0_rhe_v": e0_rhe,
                        "overpotential_v": round(overpotential_v, 4),
                    },
                )
            )

    # 5. Faradaic efficiency (FE) closure check
    fe_map = payload.get("faradaic_efficiencies_pct")
    fe_sum: float | None = None
    if isinstance(fe_map, dict) and fe_map:
        executed_checks.add("fe_closure")
        for prod, val in fe_map.items():
            if not isinstance(val, (int, float)) or val < 0 or val > 105.0:
                blockers.append(
                    Issue(
                        code="BLOCKER_INVALID_PRODUCT_FE",
                        severity="BLOCKER",
                        message=f"Product '{prod}' has physically invalid Faradaic efficiency ({val}%).",
                        evidence={"product": prod, "fe_pct": val},
                    )
                )
        fe_sum = sum(float(v) for v in fe_map.values() if isinstance(v, (int, float)))
        computed["fe_sum_pct"] = round(fe_sum, 2)
        if fe_sum > 105.0:
            blockers.append(
                Issue(
                    code="BLOCKER_FE_CLOSURE_EXCEEDS_100",
                    severity="BLOCKER",
                    message=f"Total Faradaic efficiency is {fe_sum:.2f}% (> 105% tolerance), violating charge conservation.",
                    evidence={"fe_sum_pct": round(fe_sum, 2), "products": fe_map},
                )
            )
        elif fe_sum < 85.0:
            warnings.append(
                Issue(
                    code="WARN_LOW_FE_CLOSURE",
                    severity="WARNING",
                    message=f"Total Faradaic efficiency is {fe_sum:.2f}% (< 85%); check unquantified liquid/gas products, carbonate crossover, or catalyst self-reduction.",
                    evidence={"fe_sum_pct": round(fe_sum, 2)},
                )
            )

    # 6. Full-cell voltage & energy efficiency (EE) thermodynamic upper bound
    v_cell = payload.get("cell_voltage_v")
    external_heat = bool(payload.get("external_heat_input", False))
    if v_cell is not None:
        if not isinstance(v_cell, (int, float)) or v_cell <= 0:
            blockers.append(
                Issue(
                    code="BLOCKER_INVALID_CELL_VOLTAGE",
                    severity="BLOCKER",
                    message="Full-cell voltage must be strictly positive.",
                    evidence={"cell_voltage_v": v_cell},
                )
            )
        else:
            computed["cell_voltage_v"] = float(v_cell)
            if bench is not None:
                e0_cell = float(bench["e0_cell_v"])
                computed["e0_cell_v"] = e0_cell
                if float(v_cell) < e0_cell - 0.02 and not external_heat:
                    blockers.append(
                        Issue(
                            code="BLOCKER_SUB_THERMODYNAMIC_CELL_VOLTAGE",
                            severity="BLOCKER",
                            message=(
                                f"Full-cell voltage ({v_cell} V) is below standard reversible voltage "
                                f"({e0_cell} V for {reaction} coupled with OER) without external heat/chemical bias."
                            ),
                            evidence={"cell_voltage_v": v_cell, "e0_cell_v": e0_cell},
                        )
                    )

            # Calculate weighted energy efficiency across reported products if available
            ee_total_pct: float | None = None
            if isinstance(fe_map, dict) and fe_map:
                ee_parts: dict[str, float] = {}
                for prod, fe_val in fe_map.items():
                    prod_key = "HER" if prod in {"H2", "HER"} else prod
                    if prod_key in REACTION_BENCHMARKS and isinstance(fe_val, (int, float)):
                        e_c = float(REACTION_BENCHMARKS[prod_key]["e0_cell_v"])
                        ee_parts[prod] = round((e_c / float(v_cell)) * float(fe_val), 2)
                if ee_parts:
                    ee_total_pct = round(sum(ee_parts.values()), 2)
                    computed["ee_by_product_pct"] = ee_parts
                    computed["ee_total_pct"] = ee_total_pct
            elif bench is not None:
                # Single-product assumption if FE map not given (assume 100% upper bound)
                ee_total_pct = round((float(bench["e0_cell_v"]) / float(v_cell)) * 100.0, 2)
                computed["ee_max_theoretical_pct"] = ee_total_pct

            if ee_total_pct is not None and ee_total_pct > 100.0 and not external_heat:
                blockers.append(
                    Issue(
                        code="BLOCKER_EE_EXCEEDS_100",
                        severity="BLOCKER",
                        message=f"Calculated full-cell energy efficiency is {ee_total_pct:.2f}% (> 100%), violating thermodynamics.",
                        evidence={"ee_total_pct": ee_total_pct, "cell_voltage_v": v_cell},
                    )
                )

            if ee_total_pct is not None:
                executed_checks.add("full_cell_ee")

            reported_ee = payload.get("reported_ee_pct")
            if reported_ee is not None:
                if float(reported_ee) > 100.0 and not external_heat:
                    blockers.append(
                        Issue(
                            code="BLOCKER_REPORTED_EE_EXCEEDS_100",
                            severity="BLOCKER",
                            message=f"Reported energy efficiency ({reported_ee}%) exceeds 100% without external heat input.",
                            evidence={"reported_ee_pct": reported_ee},
                        )
                    )
                elif ee_total_pct is not None and abs(float(reported_ee) - ee_total_pct) > 5.0:
                    warnings.append(
                        Issue(
                            code="WARN_REPORTED_EE_MISMATCH",
                            severity="WARNING",
                            message="Reported EE differs > 5 percentage points from E0_cell / V_cell * FE; verify thermoneutral vs reversible voltage basis.",
                            evidence={"reported_ee_pct": reported_ee, "computed_ee_pct": ee_total_pct},
                        )
                    )

    # 7. Normalization & experimental setup warnings
    if j_ma_cm2 is not None and not payload.get("area_basis"):
        warnings.append(
            Issue(
                code="WARN_MISSING_AREA_BASIS",
                severity="WARNING",
                message="Current density provided without area_basis ('geometric', 'ECSA', or 'mass').",
            )
        )
    if (
        payload.get("counter_electrode") == "Pt"
        and polarity == "cathodic"
        and payload.get("has_membrane_separator") is False
    ):
        warnings.append(
            Issue(
                code="WARN_PT_COUNTER_UNSEPARATED",
                severity="WARNING",
                message="Pt counter electrode used in an undivided cathodic cell risks Pt dissolution and redeposition onto the working electrode.",
            )
        )

    add_missing_required_checks(
        blockers,
        executed_checks,
        required_checks,
        payload,
        ECHEM_RECOGNIZED_KEYS,
    )

    # Score calculation: any blocker drops score to 0.0 (hard physics gate)
    if blockers:
        verdict = "FAIL"
        passed = False
        score = 0.0
    elif warnings:
        verdict = "PASS_WITH_WARNINGS"
        passed = True
        score = max(0.5, 1.0 - 0.1 * len(warnings))
    else:
        verdict = "PASS"
        passed = True
        score = 1.0

    return AuditReport(
        verifier="verify_echem",
        passed=passed,
        verdict=verdict,
        score=score,
        blockers=blockers,
        warnings=warnings,
        computed=computed,
        executed_checks=sorted(executed_checks),
    )


def _load_payload(args: argparse.Namespace) -> dict[str, Any]:
    if args.json:
        return json.loads(args.json)
    if args.input:
        return json.loads(Path(args.input).read_text(encoding="utf-8"))
    return json.loads(sys.stdin.read())


def main() -> int:
    parser = argparse.ArgumentParser(description="Deterministic electrochemistry physics auditor.")
    parser.add_argument("--input", type=str, help="Path to JSON input payload.")
    parser.add_argument("--json", type=str, help="Inline JSON string payload.")
    args = parser.parse_args()

    payload = _load_payload(args)
    report = audit_electrochemistry(payload)
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
