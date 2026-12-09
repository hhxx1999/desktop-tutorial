#!/usr/bin/env python3
"""L1 mass & energy conservation verifier for PEM electrolysis and CO2-to-SAF (PtL).

Enforces strict thermodynamic lower bounds and atomic C/H mass balances so LLMs
cannot hallucinate sub-thermodynamic electrolysis power or perpetual-motion fuel yields.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

from verify_echem import AuditReport, Issue, add_missing_required_checks

# Physical constants for H2O electrolysis (298.15 K, 1 atm liquid water)
MOLAR_MASS_H2_G_PER_MOL = 2.01588
# Reversible voltage 1.229 V (Delta G = 237.13 kJ/mol) -> 32.68 kWh/kg H2
H2_REVERSIBLE_MIN_KWH_PER_KG = 32.68
# Thermoneutral voltage 1.481 V (HHV = 285.83 kJ/mol) -> 39.39 kWh/kg H2
H2_THERMONEUTRAL_KWH_PER_KG = 39.39
H2_LHV_KWH_PER_KG = 33.33

# Stoichiometric lower bounds for Power-to-Liquid SAF (approximated as C12H26 kerosene)
# C12H26: M = 170.33 g/mol, C mass fraction = 144.13 / 170.33 = 0.8462
# CO2 needed per kg SAF >= 0.8462 * (44.01 / 12.011) = 3.100 kg CO2 / kg SAF
SAF_MIN_CO2_KG_PER_KG = 3.10
# 12 CO2 + 37 H2 -> C12H26 + 24 H2O => 37 * 2.01588 / 170.33 = 0.4379 kg H2 / kg SAF
SAF_MIN_H2_KG_PER_KG = 0.438
# Typical kerosene/SAF Lower Heating Value ~ 43.0 MJ/kg = 11.94 kWh/kg
SAF_LHV_KWH_PER_KG = 11.94

PEM_RECOGNIZED_KEYS = {
    "process_type", "h2_output_kg_per_h", "electrical_power_kw", "specific_energy_kwh_per_kg_h2",
    "external_heat_input", "water_input_kg_per_h",
}
PTL_SAF_RECOGNIZED_KEYS = {
    "process_type", "saf_output_kg_per_h", "co2_input_kg_per_h", "h2_input_kg_per_h",
    "total_electrical_power_kw", "external_thermal_input_kw",
}


def audit_pem_electrolysis(
    payload: dict[str, Any], required_checks: list[str] | None = None
) -> AuditReport:
    """Audit PEM water electrolysis stack/system energy & production claims."""
    blockers: list[Issue] = []
    warnings: list[Issue] = []
    computed: dict[str, Any] = {}
    executed_checks: set[str] = set()
    effective_required = set(required_checks or [])
    effective_required.add("pem_energy")

    h2_kg_h = payload.get("h2_output_kg_per_h")
    power_kw = payload.get("electrical_power_kw")
    specific_kwh_kg = payload.get("specific_energy_kwh_per_kg_h2")
    external_heat = bool(payload.get("external_heat_input", False))

    if specific_kwh_kg is None and h2_kg_h is not None and power_kw is not None:
        if h2_kg_h <= 0 or power_kw <= 0:
            blockers.append(
                Issue(
                    code="BLOCKER_NON_POSITIVE_FLOW_OR_POWER",
                    severity="BLOCKER",
                    message="Both h2_output_kg_per_h and electrical_power_kw must be positive.",
                    evidence={"h2_output_kg_per_h": h2_kg_h, "electrical_power_kw": power_kw},
                )
            )
        else:
            specific_kwh_kg = float(power_kw) / float(h2_kg_h)

    if specific_kwh_kg is not None:
        if (
            not isinstance(specific_kwh_kg, (int, float))
            or isinstance(specific_kwh_kg, bool)
            or not math.isfinite(float(specific_kwh_kg))
            or specific_kwh_kg <= 0
        ):
            blockers.append(
                Issue(
                    code="BLOCKER_INVALID_PEM_SPECIFIC_ENERGY",
                    severity="BLOCKER",
                    message="specific_energy_kwh_per_kg_h2 must be a finite positive number.",
                    evidence={"specific_energy_kwh_per_kg_h2": specific_kwh_kg},
                )
            )
            specific_kwh_kg = None
        else:
            specific_kwh_kg = float(specific_kwh_kg)
            executed_checks.add("pem_energy")

    if specific_kwh_kg is not None:
        computed["specific_energy_kwh_per_kg_h2"] = round(specific_kwh_kg, 2)
        computed["lhv_efficiency_pct"] = round((H2_LHV_KWH_PER_KG / specific_kwh_kg) * 100.0, 2)
        computed["hhv_efficiency_pct"] = round((H2_THERMONEUTRAL_KWH_PER_KG / specific_kwh_kg) * 100.0, 2)

        if specific_kwh_kg < H2_REVERSIBLE_MIN_KWH_PER_KG:
            blockers.append(
                Issue(
                    code="BLOCKER_PEM_BELOW_REVERSIBLE_LIMIT",
                    severity="BLOCKER",
                    message=(
                        f"Claimed PEM specific energy ({specific_kwh_kg:.2f} kWh/kg H2) is below "
                        f"reversible thermodynamic minimum ({H2_REVERSIBLE_MIN_KWH_PER_KG:.2f} kWh/kg H2 at 298 K)."
                    ),
                    evidence={"specific_energy_kwh_per_kg_h2": round(specific_kwh_kg, 2)},
                )
            )
        elif specific_kwh_kg < H2_THERMONEUTRAL_KWH_PER_KG and not external_heat:
            blockers.append(
                Issue(
                    code="BLOCKER_PEM_BELOW_THERMONEUTRAL_NO_HEAT",
                    severity="BLOCKER",
                    message=(
                        f"Claimed PEM specific energy ({specific_kwh_kg:.2f} kWh/kg H2) is below "
                        f"thermoneutral HHV limit ({H2_THERMONEUTRAL_KWH_PER_KG:.2f} kWh/kg H2) without external heat input."
                    ),
                    evidence={"specific_energy_kwh_per_kg_h2": round(specific_kwh_kg, 2)},
                )
            )
        elif specific_kwh_kg < 44.0:
            warnings.append(
                Issue(
                    code="WARN_PEM_OPTIMISTIC_SYSTEM_ENERGY",
                    severity="WARNING",
                    message="Specific energy < 44 kWh/kg H2 is unusually optimistic for full-system PEM (typical BoP + stack is 48-60 kWh/kg); clarify stack vs. system boundary.",
                    evidence={"specific_energy_kwh_per_kg_h2": round(specific_kwh_kg, 2)},
                )
            )
    else:
        warnings.append(
            Issue(
                code="WARN_PEM_INSUFFICIENT_ENERGY_DATA",
                severity="WARNING",
                message="Provide specific_energy_kwh_per_kg_h2 or both electrical_power_kw and h2_output_kg_per_h.",
            )
        )

    # Water stoichiometry check: 2 H2O -> 2 H2 + O2 => 8.936 kg H2O per kg H2 minimum
    water_kg_h = payload.get("water_input_kg_per_h")
    if water_kg_h is not None and h2_kg_h is not None and h2_kg_h > 0:
        executed_checks.add("water_stoichiometry")
        water_ratio = float(water_kg_h) / float(h2_kg_h)
        computed["water_to_h2_mass_ratio"] = round(water_ratio, 2)
        if water_ratio < 8.90:
            blockers.append(
                Issue(
                    code="BLOCKER_WATER_STOICHIOMETRY",
                    severity="BLOCKER",
                    message=f"Water feed ratio ({water_ratio:.2f} kg H2O/kg H2) violates stoichiometry (minimum 8.94 kg H2O/kg H2).",
                    evidence={"water_to_h2_mass_ratio": round(water_ratio, 2)},
                )
            )

    return _finalize(
        "verify_mass_energy:pem", blockers, warnings, computed, executed_checks,
        sorted(effective_required), payload, PEM_RECOGNIZED_KEYS,
    )


def audit_ptl_saf_coupling(
    payload: dict[str, Any], required_checks: list[str] | None = None
) -> AuditReport:
    """Audit coupled PEM-H2 + CO2 capture/conversion -> SAF mass & energy balance."""
    blockers: list[Issue] = []
    warnings: list[Issue] = []
    computed: dict[str, Any] = {}
    executed_checks: set[str] = set()

    saf_kg_h = payload.get("saf_output_kg_per_h")
    co2_kg_h = payload.get("co2_input_kg_per_h")
    h2_kg_h = payload.get("h2_input_kg_per_h")
    total_power_kw = payload.get("total_electrical_power_kw")
    thermal_input_kw = float(payload.get("external_thermal_input_kw", 0.0))

    if saf_kg_h is None or saf_kg_h <= 0:
        blockers.append(
            Issue(
                code="BLOCKER_INVALID_SAF_OUTPUT",
                severity="BLOCKER",
                message="saf_output_kg_per_h must be strictly positive.",
                evidence={"saf_output_kg_per_h": saf_kg_h},
            )
        )
        return _finalize(
            "verify_mass_energy:ptl_saf", blockers, warnings, computed, executed_checks,
            required_checks, payload, PTL_SAF_RECOGNIZED_KEYS, check_kind="conservation",
        )

    saf_kg_h = float(saf_kg_h)

    # Carbon balance check (allow 3% hydrocarbon composition variance around C12H26)
    if co2_kg_h is not None:
        executed_checks.add("carbon_balance")
        co2_ratio = float(co2_kg_h) / saf_kg_h
        computed["co2_per_kg_saf"] = round(co2_ratio, 3)
        if co2_ratio < SAF_MIN_CO2_KG_PER_KG * 0.97:
            blockers.append(
                Issue(
                    code="BLOCKER_CARBON_MASS_BALANCE",
                    severity="BLOCKER",
                    message=(
                        f"CO2 input ({co2_ratio:.2f} kg/kg SAF) is below stoichiometric carbon floor "
                        f"(~{SAF_MIN_CO2_KG_PER_KG:.2f} kg CO2/kg SAF for C12H26)."
                    ),
                    evidence={"co2_per_kg_saf": round(co2_ratio, 3)},
                )
            )

    # Hydrogen balance check (CO2 deoxygenation + hydrogenation)
    if h2_kg_h is not None:
        executed_checks.add("hydrogen_balance")
        h2_ratio = float(h2_kg_h) / saf_kg_h
        computed["h2_per_kg_saf"] = round(h2_ratio, 3)
        if h2_ratio < SAF_MIN_H2_KG_PER_KG * 0.95:
            blockers.append(
                Issue(
                    code="BLOCKER_HYDROGEN_MASS_BALANCE",
                    severity="BLOCKER",
                    message=(
                        f"H2 input ({h2_ratio:.3f} kg/kg SAF) is below stoichiometric floor "
                        f"(~{SAF_MIN_H2_KG_PER_KG:.3f} kg H2/kg SAF for CO2 hydrogenation to C12H26)."
                    ),
                    evidence={"h2_per_kg_saf": round(h2_ratio, 3)},
                )
            )

    # First-law energy conservation check
    if total_power_kw is not None:
        executed_checks.add("energy_balance")
        if total_power_kw < 0 or thermal_input_kw < 0:
            blockers.append(
                Issue(
                    code="BLOCKER_NEGATIVE_ENERGY_INPUT",
                    severity="BLOCKER",
                    message="Energy inputs cannot be negative.",
                )
            )
        else:
            total_in_kw = float(total_power_kw) + thermal_input_kw
            saf_lhv_kw = saf_kg_h * SAF_LHV_KWH_PER_KG
            if total_in_kw <= 0:
                blockers.append(
                    Issue(
                        code="BLOCKER_NON_POSITIVE_ENERGY_INPUT",
                        severity="BLOCKER",
                        message="Total electrical plus thermal energy input must be positive.",
                        evidence={"total_input_kw": total_in_kw},
                    )
                )
            else:
                ptl_eff_pct = (saf_lhv_kw / total_in_kw) * 100.0
                computed["saf_lhv_power_kw"] = round(saf_lhv_kw, 2)
                computed["specific_energy_kwh_per_kg_saf"] = round(total_in_kw / saf_kg_h, 2)
                computed["overall_ptl_lhv_efficiency_pct"] = round(ptl_eff_pct, 2)

            if 0 < total_in_kw <= saf_lhv_kw:
                blockers.append(
                    Issue(
                        code="BLOCKER_FIRST_LAW_ENERGY_VIOLATION",
                        severity="BLOCKER",
                        message=(
                            f"Output SAF chemical energy ({saf_lhv_kw:.2f} kW LHV) >= total energy input "
                            f"({total_in_kw:.2f} kW), violating the First Law of Thermodynamics."
                        ),
                        evidence={"saf_lhv_kw": round(saf_lhv_kw, 2), "total_in_kw": round(total_in_kw, 2)},
                    )
                )
            elif ptl_eff_pct > 65.0:
                warnings.append(
                    Issue(
                        code="WARN_PTL_OPTIMISTIC_EFFICIENCY",
                        severity="WARNING",
                        message=(
                            f"Overall Power-to-SAF LHV efficiency ({ptl_eff_pct:.1f}%) exceeds typical "
                            "electrolysis + CO2 capture + FT/RWGS industrial envelope (35-55%); verify capture & compression energy."
                        ),
                        evidence={"overall_ptl_lhv_efficiency_pct": round(ptl_eff_pct, 2)},
                    )
                )

    return _finalize(
        "verify_mass_energy:ptl_saf", blockers, warnings, computed, executed_checks,
        required_checks, payload, PTL_SAF_RECOGNIZED_KEYS, check_kind="conservation",
    )


def audit_mass_energy(
    payload: dict[str, Any], required_checks: list[str] | None = None
) -> AuditReport:
    """Dispatch mass/energy audit based on process_type ('pem' or 'ptl_saf')."""
    proc = payload.get("process_type", "pem")
    if proc == "pem":
        return audit_pem_electrolysis(payload, required_checks)
    if proc == "ptl_saf":
        return audit_ptl_saf_coupling(payload, required_checks)
    return _finalize(
        "verify_mass_energy",
        [
            Issue(
                code="BLOCKER_UNKNOWN_PROCESS_TYPE",
                severity="BLOCKER",
                message=f"Unsupported process_type '{proc}'. Expected 'pem' or 'ptl_saf'.",
            )
        ],
        [],
        {},
        set(),
        required_checks,
        payload,
        set(),
    )


def _finalize(
    verifier: str,
    blockers: list[Issue],
    warnings: list[Issue],
    computed: dict[str, Any],
    executed_checks: set[str],
    required_checks: list[str] | None,
    payload: dict[str, Any],
    recognized_keys: set[str],
    check_kind: str = "physics",
) -> AuditReport:
    if verifier.endswith(":pem"):
        check_kind = "energy"
    add_missing_required_checks(
        blockers, executed_checks, required_checks, payload, recognized_keys, check_kind
    )
    if blockers:
        return AuditReport(
            verifier, False, "FAIL", 0.0, blockers, warnings, computed, sorted(executed_checks)
        )
    if warnings:
        return AuditReport(
            verifier, True, "PASS_WITH_WARNINGS", max(0.5, 1.0 - 0.1 * len(warnings)),
            blockers, warnings, computed, sorted(executed_checks)
        )
    return AuditReport(
        verifier, True, "PASS", 1.0, blockers, warnings, computed, sorted(executed_checks)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Mass and energy conservation verifier for PEM & PtL-SAF.")
    parser.add_argument("--input", type=str, help="Path to JSON payload.")
    parser.add_argument("--json", type=str, help="Inline JSON string.")
    args = parser.parse_args()

    if args.json:
        payload = json.loads(args.json)
    elif args.input:
        payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    else:
        payload = json.loads(sys.stdin.read())

    report = audit_mass_energy(payload)
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
