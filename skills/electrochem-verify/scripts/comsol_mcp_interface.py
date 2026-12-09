#!/usr/bin/env python3
"""L2 COMSOL Multiphysics static parameter linter and decoupled MCP client contract.

Provides:
1. License-free L2-A static linting of multiphysics electrochemical cell parameters
   (geometry bounds, kinetics, transport properties, Peclet stability, mesh/solver settings).
2. A standardized ComsolMCPClient protocol and deterministic MockComsolMCPClient so
   CI tests and open-source users can exercise multi-turn agent loops without a local
   commercial COMSOL license.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

from verify_echem import AuditReport, FARADAY_C_PER_MOL, GAS_CONSTANT_J_PER_MOL_K, Issue


@dataclass
class ComsolSimulationSpec:
    model_type: str  # "pem_cell" | "co2rr_gde" | "flow_channel"
    temperature_k: float
    membrane_thickness_m: float
    channel_length_m: float
    exchange_current_density_a_m2: float
    transfer_coefficient: float
    electrolyte_conductivity_s_m: float
    diffusion_coeff_m2_s: float
    inlet_velocity_m_s: float
    applied_current_density_a_m2: float
    mesh_elements: int
    relative_tolerance: float
    mesh_independence_checked: bool = False
    units_verified_si: bool = True
    pressurized: bool = False

    REQUIRED_FIELDS = (
        "model_type", "temperature_k", "membrane_thickness_m", "channel_length_m",
        "exchange_current_density_a_m2", "transfer_coefficient", "electrolyte_conductivity_s_m",
        "diffusion_coeff_m2_s", "inlet_velocity_m_s", "applied_current_density_a_m2",
        "mesh_elements", "relative_tolerance", "mesh_independence_checked",
    )

    @classmethod
    def missing_or_invalid_fields(cls, data: Any) -> tuple[list[str], dict[str, str]]:
        if not isinstance(data, dict):
            return list(cls.REQUIRED_FIELDS), {"<payload>": "expected object"}
        missing = [name for name in cls.REQUIRED_FIELDS if name not in data]
        invalid: dict[str, str] = {}
        numeric_fields = set(cls.REQUIRED_FIELDS) - {"model_type", "mesh_elements", "mesh_independence_checked"}
        for name in numeric_fields:
            value = data.get(name)
            if name in data and (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not math.isfinite(float(value))
            ):
                invalid[name] = "expected finite number"
        if "mesh_elements" in data and (
            not isinstance(data["mesh_elements"], int) or isinstance(data["mesh_elements"], bool)
        ):
            invalid["mesh_elements"] = "expected integer"
        if "mesh_independence_checked" in data and not isinstance(data["mesh_independence_checked"], bool):
            invalid["mesh_independence_checked"] = "expected boolean"
        if "model_type" in data and (
            not isinstance(data["model_type"], str)
            or data["model_type"] not in {"pem_cell", "co2rr_gde", "flow_channel"}
        ):
            invalid["model_type"] = "expected one of pem_cell, co2rr_gde, flow_channel"
        for name in ("units_verified_si", "pressurized"):
            if name in data and not isinstance(data[name], bool):
                invalid[name] = "expected boolean"
        return missing, invalid

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ComsolSimulationSpec":
        missing, invalid = cls.missing_or_invalid_fields(data)
        if missing or invalid:
            raise ComsolSpecValidationError(missing, invalid, data if isinstance(data, dict) else {})
        return cls(
            model_type=data["model_type"],
            temperature_k=float(data["temperature_k"]),
            membrane_thickness_m=float(data["membrane_thickness_m"]),
            channel_length_m=float(data["channel_length_m"]),
            exchange_current_density_a_m2=float(data["exchange_current_density_a_m2"]),
            transfer_coefficient=float(data["transfer_coefficient"]),
            electrolyte_conductivity_s_m=float(data["electrolyte_conductivity_s_m"]),
            diffusion_coeff_m2_s=float(data["diffusion_coeff_m2_s"]),
            inlet_velocity_m_s=float(data["inlet_velocity_m_s"]),
            applied_current_density_a_m2=float(data["applied_current_density_a_m2"]),
            mesh_elements=data["mesh_elements"],
            relative_tolerance=float(data["relative_tolerance"]),
            mesh_independence_checked=bool(data.get("mesh_independence_checked", False)),
            units_verified_si=bool(data.get("units_verified_si", True)),
            pressurized=bool(data.get("pressurized", False)),
        )


class ComsolSpecValidationError(ValueError):
    def __init__(self, missing_fields: list[str], invalid_fields: dict[str, str], data: dict[str, Any]):
        self.missing_fields = missing_fields
        self.invalid_fields = invalid_fields
        self.provided_keys = sorted(str(key) for key in data)
        super().__init__("COMSOL simulation spec has missing or invalid required fields")


def audit_comsol_spec(payload: dict[str, Any], required_checks: list[str] | None = None) -> AuditReport:
    try:
        spec = ComsolSimulationSpec.from_dict(payload)
    except ComsolSpecValidationError as exc:
        issue = Issue(
            code="BLOCKER_MISSING_REQUIRED_SIM_FIELDS",
            severity="BLOCKER",
            message="COMSOL specification is missing required fields or contains fields with invalid types.",
            evidence={
                "missing_fields": exc.missing_fields,
                "invalid_fields": exc.invalid_fields,
                "recognized_top_level_keys": sorted(key for key in exc.provided_keys if key in ComsolSimulationSpec.REQUIRED_FIELDS),
                "provided_top_level_keys": exc.provided_keys,
            },
        )
        return AuditReport(
            "comsol_lint", False, "FAIL", 0.0, [issue], [], {}, []
        )
    report = lint_simulation_spec(spec)
    required = set(required_checks or [])
    missing_checks = sorted(required - set(report.executed_checks))
    if missing_checks:
        report.blockers.append(
            Issue(
                code="BLOCKER_MISSING_REQUIRED_CHECKS",
                severity="BLOCKER",
                message="Required COMSOL checks were not executed.",
                evidence={
                    "missing_checks": missing_checks,
                    "required_checks": sorted(required),
                    "executed_checks": report.executed_checks,
                    "recognized_top_level_keys": sorted(key for key in payload if key in ComsolSimulationSpec.REQUIRED_FIELDS),
                    "provided_top_level_keys": sorted(str(key) for key in payload),
                },
            )
        )
        report.passed = False
        report.verdict = "FAIL"
        report.score = 0.0
    return report


def lint_simulation_spec(spec: ComsolSimulationSpec) -> AuditReport:
    """L2-A static pre-check before invoking an expensive COMSOL MCP solve."""
    blockers: list[Issue] = []
    warnings: list[Issue] = []
    computed: dict[str, Any] = {}
    executed_checks = {"comsol_spec"}

    if not spec.units_verified_si:
        warnings.append(
            Issue(
                code="WARN_UNVERIFIED_SI_UNITS",
                severity="WARNING",
                message="units_verified_si is False; verify COMSOL parameters use consistent SI units (m, K, A/m^2, S/m).",
            )
        )

    if spec.temperature_k <= 0:
        blockers.append(
            Issue("BLOCKER_SIM_TEMPERATURE", "BLOCKER", "Temperature must be > 0 K.", {"temperature_k": spec.temperature_k})
        )
    elif spec.temperature_k > 373.15 and not spec.pressurized:
        blockers.append(
            Issue(
                code="BLOCKER_AQUEOUS_BOILING_UNPRESSURIZED",
                severity="BLOCKER",
                message="Temperature > 373.15 K in aqueous cell model without pressurized=True.",
                evidence={"temperature_k": spec.temperature_k},
            )
        )

    if spec.membrane_thickness_m <= 0 or spec.channel_length_m <= 0:
        blockers.append(
            Issue(
                code="BLOCKER_NON_POSITIVE_GEOMETRY",
                severity="BLOCKER",
                message="Geometry dimensions must be strictly positive.",
                evidence={
                    "membrane_thickness_m": spec.membrane_thickness_m,
                    "channel_length_m": spec.channel_length_m,
                },
            )
        )
    elif not (1e-6 <= spec.membrane_thickness_m <= 1e-2):
        warnings.append(
            Issue(
                code="WARN_UNUSUAL_MEMBRANE_THICKNESS",
                severity="WARNING",
                message="Membrane thickness outside typical [1 um, 10 mm] range; check mm vs m unit error.",
                evidence={"membrane_thickness_m": spec.membrane_thickness_m},
            )
        )

    if spec.exchange_current_density_a_m2 <= 0:
        blockers.append(
            Issue(
                code="BLOCKER_INVALID_J0",
                severity="BLOCKER",
                message="Exchange current density j0 must be strictly positive.",
                evidence={"exchange_current_density_a_m2": spec.exchange_current_density_a_m2},
            )
        )

    if not (0.0 < spec.transfer_coefficient < 1.0):
        blockers.append(
            Issue(
                code="BLOCKER_INVALID_TRANSFER_COEFF",
                severity="BLOCKER",
                message="Butler-Volmer transfer coefficient alpha must lie strictly in (0, 1).",
                evidence={"transfer_coefficient": spec.transfer_coefficient},
            )
        )

    if spec.electrolyte_conductivity_s_m <= 0 or spec.diffusion_coeff_m2_s <= 0:
        blockers.append(
            Issue(
                code="BLOCKER_NON_POSITIVE_TRANSPORT",
                severity="BLOCKER",
                message="Electrolyte conductivity and diffusion coefficient must be strictly positive.",
                evidence={
                    "electrolyte_conductivity_s_m": spec.electrolyte_conductivity_s_m,
                    "diffusion_coeff_m2_s": spec.diffusion_coeff_m2_s,
                },
            )
        )

    if spec.inlet_velocity_m_s < 0:
        blockers.append(
            Issue(
                code="BLOCKER_NEGATIVE_VELOCITY",
                severity="BLOCKER",
                message="Inlet velocity cannot be negative.",
                evidence={"inlet_velocity_m_s": spec.inlet_velocity_m_s},
            )
        )

    if spec.mesh_elements <= 0:
        blockers.append(
            Issue(
                code="BLOCKER_INVALID_MESH_COUNT",
                severity="BLOCKER",
                message="mesh_elements must be a positive integer.",
                evidence={"mesh_elements": spec.mesh_elements},
            )
        )
    elif not spec.mesh_independence_checked:
        warnings.append(
            Issue(
                code="WARN_MESH_INDEPENDENCE_UNCHECKED",
                severity="WARNING",
                message="Mesh-independence check is False; run at least 3 refinement levels (GCI) before publishing simulation metrics.",
            )
        )

    if spec.relative_tolerance <= 0 or spec.relative_tolerance > 1e-2:
        blockers.append(
            Issue(
                code="BLOCKER_INVALID_SOLVER_TOLERANCE",
                severity="BLOCKER",
                message="Relative solver tolerance must be in (0, 1e-2].",
                evidence={"relative_tolerance": spec.relative_tolerance},
            )
        )
    elif spec.relative_tolerance > 1e-4:
        warnings.append(
            Issue(
                code="WARN_LOOSE_SOLVER_TOLERANCE",
                severity="WARNING",
                message="Relative tolerance > 1e-4 may cause mass-conservation drift in coupled reactive transport.",
                evidence={"relative_tolerance": spec.relative_tolerance},
            )
        )

    # Diagnostic dimensionless estimate: characteristic cell Peclet number
    if spec.diffusion_coeff_m2_s > 0 and spec.mesh_elements > 0 and spec.channel_length_m > 0:
        executed_checks.add("peclet")
        char_h = spec.channel_length_m / max(1.0, spec.mesh_elements ** (1.0 / 3.0))
        pe_cell = (spec.inlet_velocity_m_s * char_h) / spec.diffusion_coeff_m2_s
        computed["estimated_cell_peclet"] = round(pe_cell, 2)
        if pe_cell > 1e5:
            warnings.append(
                Issue(
                    code="WARN_HIGH_CELL_PECLET",
                    severity="WARNING",
                    message="Very high estimated cell Peclet number; ensure streamline/crosswind stabilization (SUPG) is enabled in COMSOL.",
                    evidence={"estimated_cell_peclet": round(pe_cell, 2)},
                )
            )

    if blockers:
        return AuditReport("comsol_lint", False, "FAIL", 0.0, blockers, warnings, computed, sorted(executed_checks))
    if warnings:
        return AuditReport(
            "comsol_lint", True, "PASS_WITH_WARNINGS", max(0.5, 1.0 - 0.1 * len(warnings)),
            blockers, warnings, computed, sorted(executed_checks)
        )
    return AuditReport("comsol_lint", True, "PASS", 1.0, blockers, warnings, computed, sorted(executed_checks))


class ComsolMCPClient(Protocol):
    """Protocol implemented by a real COMSOL MCP Server adapter or offline mock."""

    def run_simulation(self, spec: ComsolSimulationSpec) -> dict[str, Any]:
        ...


class MockComsolMCPClient:
    """Deterministic zero-license surrogate client for CI and offline RLVR testing.

    Uses simplified Butler-Volmer + ohmic polarization equations so callers can test
    end-to-end tool-calling and trajectory logging without a commercial COMSOL license.
    Explicitly tagged `is_mock: true` to prevent confusion with real multiphysics solves.
    """

    def run_simulation(self, spec: ComsolSimulationSpec) -> dict[str, Any]:
        lint = lint_simulation_spec(spec)
        if not lint.passed:
            return {
                "is_mock": True,
                "converged": False,
                "stage": "L2-A_LINT_REJECTED",
                "lint_report": lint.to_dict(),
            }

        e_rev = 1.229 if spec.model_type == "pem_cell" else 1.335
        j = max(abs(spec.applied_current_density_a_m2), 1e-6)
        rt_over_af = (GAS_CONSTANT_J_PER_MOL_K * spec.temperature_k) / (
            spec.transfer_coefficient * FARADAY_C_PER_MOL
        )
        eta_act = rt_over_af * math.asinh(j / (2.0 * spec.exchange_current_density_a_m2))
        eta_ohm = j * (spec.membrane_thickness_m / spec.electrolyte_conductivity_s_m)
        v_cell = e_rev + eta_act + eta_ohm

        return {
            "is_mock": True,
            "converged": True,
            "stage": "L2-B_MOCK_SURROGATE",
            "lint_report": lint.to_dict(),
            "metrics": {
                "predicted_cell_voltage_v": round(v_cell, 4),
                "activation_overpotential_v": round(eta_act, 4),
                "ohmic_drop_v": round(eta_ohm, 4),
                "mass_balance_residual": round(spec.relative_tolerance * 0.5, 8),
            },
            "note": "Mock surrogate output for protocol testing only; not a real COMSOL FEM solve.",
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="COMSOL multiphysics L2 static linter & mock MCP client.")
    parser.add_argument("--input", type=str, help="Path to JSON simulation spec.")
    parser.add_argument("--json", type=str, help="Inline JSON string.")
    parser.add_argument("--mock-solve", action="store_true", help="Also run deterministic offline mock solver.")
    args = parser.parse_args()

    if args.json:
        raw = json.loads(args.json)
    elif args.input:
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
    else:
        raw = json.loads(sys.stdin.read())

    report = audit_comsol_spec(raw, ["comsol_spec"])
    if not report.passed:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        return 1
    spec = ComsolSimulationSpec.from_dict(raw)
    if args.mock_solve:
        out = MockComsolMCPClient().run_simulation(spec)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("converged") else 1

    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
