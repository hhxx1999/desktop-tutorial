"""Unit tests covering L0/L1/L2 verifiers, Research Trajectory logging, verl adapter, and offline eval.

Uses Python standard library `unittest` so tests run with zero external installs
(`python -m unittest discover -s tests -v`) and are also auto-discovered by `pytest`.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "electrochem-verify" / "scripts"
EVAL_DIR = REPO_ROOT / "eval"
for _p in (str(SCRIPTS_DIR), str(EVAL_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from comsol_mcp_interface import ComsolSimulationSpec, MockComsolMCPClient, audit_comsol_spec, lint_simulation_spec  # noqa: E402
from run_mini_eval import call_openai_compatible, run_eval  # noqa: E402
from trajectory_logger import ResearchTrajectory, append_trajectory_jsonl, summarize_trajectories_jsonl  # noqa: E402
from verify_echem import audit_electrochemistry, convert_to_rhe  # noqa: E402
from verify_mass_energy import audit_mass_energy  # noqa: E402
from verify_tea import audit_tea  # noqa: E402
from verify_comsol_artifacts import audit_artifacts, sha16  # noqa: E402
from verl_reward_adapter import compute_score, verify_by_domain  # noqa: E402


def valid_comsol_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "model_type": "pem_cell",
        "temperature_k": 333.15,
        "membrane_thickness_m": 1.27e-4,
        "channel_length_m": 0.05,
        "exchange_current_density_a_m2": 10.0,
        "transfer_coefficient": 0.5,
        "electrolyte_conductivity_s_m": 10.0,
        "diffusion_coeff_m2_s": 2.0e-9,
        "inlet_velocity_m_s": 0.05,
        "applied_current_density_a_m2": 10000.0,
        "mesh_elements": 20000,
        "relative_tolerance": 1e-5,
        "mesh_independence_checked": True,
        "units_verified_si": True,
    }
    payload.update(overrides)
    return payload


class TestElectrochemVerify(unittest.TestCase):
    # --- 1. Electrochemistry L0/L1 tests ---

    def test_rhe_conversion_exact_298k(self) -> None:
        # -1.30 V vs Ag/AgCl (sat, 0.197 V) at pH 7.0, 298.15 K -> -0.6889 V
        e_rhe = convert_to_rhe(-1.30, "Ag/AgCl_sat", 7.0, 298.15)
        self.assertAlmostEqual(e_rhe, -0.6889, places=3)

    def test_valid_co2rr_co_passes(self) -> None:
        report = audit_electrochemistry(
            {
                "reaction": "CO",
                "temperature_k": 298.15,
                "ph": 7.0,
                "reference_electrode": "Ag/AgCl_sat",
                "measured_potential_v": -1.30,
                "reported_rhe_v": -0.6889,
                "current_ma": -50.0,
                "current_density_ma_cm2": -50.0,
                "area_basis": "geometric",
                "rs_ohm": 4.0,
                "ir_compensation_fraction": 0.85,
                "faradaic_efficiencies_pct": {"CO": 84.0, "H2": 14.0},
            }
        )
        self.assertTrue(report.passed)
        self.assertEqual(report.verdict, "PASS")
        self.assertEqual(report.score, 1.0)

    def test_fe_sum_exceeds_105_triggers_blocker(self) -> None:
        report = audit_electrochemistry(
            {
                "reaction": "C2H4",
                "faradaic_efficiencies_pct": {"C2H4": 70.0, "CO": 25.0, "H2": 20.0},
            }
        )
        self.assertFalse(report.passed)
        self.assertEqual(report.score, 0.0)
        self.assertTrue(any(b.code == "BLOCKER_FE_CLOSURE_EXCEEDS_100" for b in report.blockers))

    def test_echem_nested_or_unknown_inputs_fail_closed(self) -> None:
        attacks = [
            {"temperature_K": 353.15, "electrodes": {"reference_electrode": "RHE"}},
            {},
            {"unrecognized_claim": 123},
        ]
        for payload in attacks:
            with self.subTest(payload=payload):
                report = audit_electrochemistry(
                    payload, required_checks=["rhe_conversion", "fe_closure"]
                )
                self.assertFalse(report.passed)
                self.assertEqual(report.verdict, "FAIL")
                self.assertEqual(report.score, 0.0)
                blocker = next(b for b in report.blockers if b.code == "BLOCKER_MISSING_REQUIRED_CHECKS")
                self.assertIn("missing_checks", blocker.evidence)
                self.assertIn("recognized_top_level_keys", blocker.evidence)

    def test_echem_requires_at_least_one_check_without_required_list(self) -> None:
        report = audit_electrochemistry({"temperature_k": 298.15, "ph": 7.0})
        self.assertFalse(report.passed)
        self.assertEqual(report.score, 0.0)
        self.assertEqual(report.executed_checks, [])
        self.assertTrue(any(b.code == "BLOCKER_MISSING_REQUIRED_CHECKS" for b in report.blockers))

    def test_rhe_conversion_mismatch_triggers_blocker(self) -> None:
        report = audit_electrochemistry(
            {
                "reaction": "CO",
                "ph": 7.0,
                "reference_electrode": "Ag/AgCl_sat",
                "measured_potential_v": -1.30,
                "reported_rhe_v": -1.10,  # Forgot pH term
            }
        )
        self.assertFalse(report.passed)
        self.assertTrue(any(b.code == "BLOCKER_RHE_CONVERSION_MISMATCH" for b in report.blockers))

    def test_ir_overcompensation_triggers_blocker(self) -> None:
        report = audit_electrochemistry(
            {
                "reaction": "HER",
                "reference_electrode": "RHE",
                "measured_potential_v": -0.20,
                "rs_ohm": 3.0,
                "ir_compensation_fraction": 1.15,
            }
        )
        self.assertFalse(report.passed)
        self.assertTrue(any(b.code == "BLOCKER_IR_OVERCOMPENSATION" for b in report.blockers))

    def test_ir_sign_error_on_anodic_oer_triggers_blocker(self) -> None:
        report = audit_electrochemistry(
            {
                "reaction": "OER",
                "ph": 14.0,
                "reference_electrode": "Hg/HgO_1M_KOH",
                "measured_potential_v": 0.65,
                "current_ma": 100.0,
                "rs_ohm": 2.0,
                "ir_compensation_fraction": 0.85,
                "ir_corrected_potential_v": 1.7462,  # wrong sign (+)
            }
        )
        self.assertFalse(report.passed)
        self.assertTrue(any(b.code == "BLOCKER_IR_CORRECTION_SIGN_OR_VALUE" for b in report.blockers))

    def test_sub_thermodynamic_full_cell_voltage_and_ee_triggers_blocker(self) -> None:
        report = audit_electrochemistry(
            {
                "reaction": "C2H4",
                "cell_voltage_v": 1.00,
                "faradaic_efficiencies_pct": {"C2H4": 95.0, "H2": 5.0},
            }
        )
        self.assertFalse(report.passed)
        codes = {b.code for b in report.blockers}
        self.assertIn("BLOCKER_SUB_THERMODYNAMIC_CELL_VOLTAGE", codes)
        self.assertIn("BLOCKER_EE_EXCEEDS_100", codes)

    def test_negative_overpotential_triggers_blocker(self) -> None:
        report = audit_electrochemistry(
            {
                "reaction": "HCOOH",
                "reference_electrode": "RHE",
                "measured_potential_v": 0.10,
                "current_density_ma_cm2": -25.0,
                "area_basis": "geometric",
            }
        )
        self.assertFalse(report.passed)
        self.assertTrue(any(b.code == "BLOCKER_NEGATIVE_OVERPOTENTIAL" for b in report.blockers))

    def test_reporting_warnings_still_pass_with_penalty(self) -> None:
        report = audit_electrochemistry(
            {
                "reaction": "CO",
                "reference_electrode": "RHE",
                "measured_potential_v": -0.80,
                "current_density_ma_cm2": -120.0,
                "faradaic_efficiencies_pct": {"CO": 65.0, "H2": 10.0},
            }
        )
        self.assertTrue(report.passed)
        self.assertEqual(report.verdict, "PASS_WITH_WARNINGS")
        self.assertGreaterEqual(report.score, 0.5)
        self.assertLess(report.score, 1.0)
        warn_codes = {w.code for w in report.warnings}
        self.assertIn("WARN_LOW_FE_CLOSURE", warn_codes)
        self.assertIn("WARN_MISSING_AREA_BASIS", warn_codes)
        self.assertIn("WARN_HIGH_CURRENT_NO_IR_META", warn_codes)

    # --- 2. Mass & Energy Conservation tests (PEM & PtL-SAF) ---

    def test_pem_below_thermoneutral_without_heat_blocked(self) -> None:
        report = audit_mass_energy(
            {
                "process_type": "pem",
                "h2_output_kg_per_h": 10.0,
                "electrical_power_kw": 350.0,
                "external_heat_input": False,
            }
        )
        self.assertFalse(report.passed)
        self.assertTrue(any(b.code == "BLOCKER_PEM_BELOW_THERMONEUTRAL_NO_HEAT" for b in report.blockers))

    def test_pem_valid_system_passes(self) -> None:
        report = audit_mass_energy(
            {
                "process_type": "pem",
                "h2_output_kg_per_h": 20.0,
                "electrical_power_kw": 1040.0,
                "water_input_kg_per_h": 200.0,
            }
        )
        self.assertTrue(report.passed)
        self.assertEqual(report.verdict, "PASS")
        self.assertIn("pem_energy", report.executed_checks)
        self.assertIn("water_stoichiometry", report.executed_checks)

    def test_pem_energy_warning_alone_cannot_pass_and_required_water_is_enforced(self) -> None:
        report = audit_mass_energy(
            {"process_type": "pem", "h2_output_kg_per_h": 10.0, "water_input_kg_per_h": 100.0},
            required_checks=["water_stoichiometry"],
        )
        self.assertFalse(report.passed)
        self.assertEqual(report.score, 0.0)
        blocker = next(b for b in report.blockers if b.code == "BLOCKER_MISSING_REQUIRED_CHECKS")
        self.assertIn("pem_energy", blocker.evidence["missing_checks"])

    def test_ptl_saf_perpetual_motion_and_carbon_imbalance_blocked(self) -> None:
        report = audit_mass_energy(
            {
                "process_type": "ptl_saf",
                "saf_output_kg_per_h": 100.0,
                "co2_input_kg_per_h": 200.0,
                "h2_input_kg_per_h": 30.0,
                "total_electrical_power_kw": 1000.0,
            }
        )
        self.assertFalse(report.passed)
        codes = {b.code for b in report.blockers}
        self.assertIn("BLOCKER_CARBON_MASS_BALANCE", codes)
        self.assertIn("BLOCKER_HYDROGEN_MASS_BALANCE", codes)
        self.assertIn("BLOCKER_FIRST_LAW_ENERGY_VIOLATION", codes)

    def test_ptl_saf_realistic_plant_passes(self) -> None:
        report = audit_mass_energy(
            {
                "process_type": "ptl_saf",
                "saf_output_kg_per_h": 100.0,
                "co2_input_kg_per_h": 330.0,
                "h2_input_kg_per_h": 46.0,
                "total_electrical_power_kw": 2800.0,
            }
        )
        self.assertTrue(report.passed)
        self.assertEqual(report.verdict, "PASS")
        self.assertEqual(
            set(report.executed_checks), {"carbon_balance", "hydrogen_balance", "energy_balance"}
        )

    def test_ptl_saf_output_only_cannot_pass_with_empty_computed(self) -> None:
        report = audit_mass_energy({"process_type": "ptl_saf", "saf_output_kg_per_h": 250.0})
        self.assertFalse(report.passed)
        self.assertEqual(report.score, 0.0)
        self.assertEqual(report.computed, {})
        self.assertTrue(any(b.code == "BLOCKER_MISSING_REQUIRED_CHECKS" for b in report.blockers))

    def test_ptl_saf_required_balances_are_enforced(self) -> None:
        report = audit_mass_energy(
            {"process_type": "ptl_saf", "saf_output_kg_per_h": 250.0, "co2_input_kg_per_h": 900.0},
            required_checks=["carbon_balance", "hydrogen_balance", "energy_balance"],
        )
        self.assertFalse(report.passed)
        blocker = next(b for b in report.blockers if b.code == "BLOCKER_MISSING_REQUIRED_CHECKS")
        self.assertEqual(blocker.evidence["missing_checks"], ["energy_balance", "hydrogen_balance"])

    # --- 3. COMSOL L2 lint & Mock MCP Client tests ---

    def test_comsol_lint_blocks_invalid_alpha_and_boiling(self) -> None:
        spec = ComsolSimulationSpec.from_dict(
            valid_comsol_payload(temperature_k=395.0, pressurized=False, transfer_coefficient=1.2, mesh_elements=10000)
        )
        report = lint_simulation_spec(spec)
        self.assertFalse(report.passed)
        codes = {b.code for b in report.blockers}
        self.assertIn("BLOCKER_AQUEOUS_BOILING_UNPRESSURIZED", codes)
        self.assertIn("BLOCKER_INVALID_TRANSFER_COEFF", codes)

    def test_comsol_mock_mcp_client_runs_valid_spec(self) -> None:
        spec = ComsolSimulationSpec.from_dict(valid_comsol_payload())
        res = MockComsolMCPClient().run_simulation(spec)
        self.assertTrue(res["is_mock"])
        self.assertTrue(res["converged"])
        self.assertGreater(res["metrics"]["predicted_cell_voltage_v"], 1.229)

    def test_comsol_nested_missing_and_invalid_fields_fail_closed_without_peclet(self) -> None:
        nested = {"model": {"temperature_k": 333.15}, "transport": {"diffusion_coeff_m2_s": 1e-9}}
        for payload in (nested, {}, {**valid_comsol_payload(), "mesh_elements": "20000"}):
            with self.subTest(payload=payload):
                report = audit_comsol_spec(payload, ["comsol_spec"])
                self.assertFalse(report.passed)
                self.assertEqual(report.verdict, "FAIL")
                self.assertEqual(report.score, 0.0)
                self.assertEqual(report.computed, {})
                blocker = next(b for b in report.blockers if b.code == "BLOCKER_MISSING_REQUIRED_SIM_FIELDS")
                self.assertIn("missing_fields", blocker.evidence)
                self.assertIn("invalid_fields", blocker.evidence)

    def test_verifier_dispatch_and_reward_adapter_forward_required_checks(self) -> None:
        nested = '{"experiment":{"reaction":"CO","faradaic_efficiencies_pct":{"CO":90,"H2":10}}}'
        direct = verify_by_domain("electrochemistry", json.loads(nested), ["fe_closure", "overpotential"])
        reward = compute_score(
            "electrochemistry",
            nested,
            extra_info={"domain": "electrochemistry", "required_checks": ["fe_closure", "overpotential"]},
        )
        self.assertFalse(direct["passed"])
        self.assertFalse(reward["passed"])
        self.assertIn(
            "BLOCKER_MISSING_REQUIRED_CHECKS",
            {b["code"] for b in reward["diagnostics"]["blockers"]},
        )

    # --- 4. verl RLVR Reward Adapter & Trajectory Logger tests ---

    def test_verl_reward_adapter_strict_physics_gate(self) -> None:
        bad_sol = '```json\n{"reaction": "CO", "faradaic_efficiencies_pct": {"CO": 90, "H2": 30}}\n```'
        good_sol = '```json\n{"reaction": "CO", "faradaic_efficiencies_pct": {"CO": 82, "H2": 16}}\n```'
        r_bad = compute_score("electrochem_co2rr", bad_sol, extra_info={"domain": "electrochemistry"})
        r_good = compute_score("electrochem_co2rr", good_sol, extra_info={"domain": "electrochemistry"})
        self.assertEqual(r_bad["score"], 0.0)
        self.assertFalse(r_bad["passed"])
        self.assertEqual(r_good["score"], 1.0)
        self.assertTrue(r_good["passed"])

    def test_tea_basis_and_recalculation_point_pass(self) -> None:
        report = audit_tea({
            "reference_year": 2025, "electricity_price_usd_per_kwh": 0.05,
            "plant_scale": "1000 kg SAF/h", "system_boundary": "cradle-to-gate process blocks A-C",
            "capex_basis": "installed cost, USD 2025", "lifetime_years": 20,
            "discount_rate": 0.08, "reported_value": 2.01, "recalculated_value": 2.0,
        })
        self.assertTrue(report.passed)
        self.assertEqual(report.computed["delivery_mode"], "point")
        self.assertEqual(report.executed_checks, ["tea_recalculation_agreement"])

    def test_tea_missing_basis_fails_closed(self) -> None:
        report = audit_tea({"reported_value": 1.0, "recalculated_value": 1.0})
        self.assertFalse(report.passed)
        self.assertEqual(report.score, 0.0)
        self.assertIn("BLOCKER_TEA_MISSING_BASIS", {b["code"] for b in report.blockers})

    def test_tea_invalid_basis_type_fails_closed(self) -> None:
        report = audit_tea({"reference_year": "2025", "electricity_price_usd_per_kwh": -0.1,
                            "plant_scale": "1 kt/y", "system_boundary": "gate-to-gate", "capex_basis": "USD 2025",
                            "lifetime_years": 20, "reported_value": 1.0, "recalculated_value": 1.0})
        self.assertFalse(report.passed)
        blocker = next(b for b in report.blockers if b["code"] == "BLOCKER_TEA_MISSING_BASIS")
        self.assertEqual(set(blocker["evidence"]["invalid_fields"]), {"reference_year", "electricity_price_usd_per_kwh"})

    def test_tea_three_percent_requires_interval_and_warns(self) -> None:
        common = {"reference_year": 2025, "electricity_price_usd_per_kwh": 0.05,
                  "plant_scale": "1000 kg/h", "system_boundary": "gate-to-gate", "capex_basis": "USD 2025",
                  "lifetime_years": 20, "reported_value": 103.0, "recalculated_value": 100.0}
        blocked = audit_tea(common)
        self.assertFalse(blocked.passed)
        self.assertIn("BLOCKER_TEA_RANGE_REQUIRED", {b["code"] for b in blocked.blockers})
        allowed = audit_tea({**common, "reported_interval": {"lower": 99.0, "upper": 104.0}})
        self.assertTrue(allowed.passed)
        self.assertEqual(allowed.verdict, "PASS_WITH_WARNINGS")
        self.assertEqual(allowed.computed["delivery_mode"], "interval_only")

    def test_tea_twenty_five_percent_difference_blocked(self) -> None:
        payload = {"reference_year": 2025, "electricity_price_usd_per_kwh": 0.05,
                   "plant_scale": "1000 kg/h", "system_boundary": "gate-to-gate", "capex_basis": "USD 2025",
                   "discount_rate": 0.08, "reported_value": 125.0, "recalculated_value": 100.0}
        report = audit_tea(payload)
        self.assertFalse(report.passed)
        self.assertEqual(report.score, 0.0)
        self.assertIn("BLOCKER_TEA_RECALCULATION_DIVERGENCE", {b["code"] for b in report.blockers})

    def test_tea_reward_adapter_dispatch(self) -> None:
        payload = {"reference_year": 2025, "electricity_price_usd_per_kwh": 0.05,
                   "plant_scale": "1000 kg/h", "system_boundary": "gate-to-gate", "capex_basis": "USD 2025",
                   "lifetime_years": 20, "reported_value": 100.0, "recalculated_value": 100.0}
        result = compute_score("tea_cost_audit", json.dumps(payload), extra_info={"domain": "tea"})
        self.assertTrue(result["passed"])
        self.assertEqual(result["diagnostics"]["executed_checks"], ["tea_recalculation_agreement"])

    def test_comsol_artifact_manifest_reconciles_and_catches_postprocess_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = []
            for mult in (1, 10, 100):
                artifact = root / f"result-{mult}.txt"
                artifact.write_text(f"synthetic sanitized output multiplier={mult}\n", encoding="utf-8")
                log = root / f"run-{mult}.log"
                fixture_log = REPO_ROOT / "examples" / "comsol_artifact_demo" / f"run-scale-{mult}.log"
                log.write_bytes(fixture_log.read_bytes())
                cases.append({"case_id": f"scale-{mult}", "exit_code": 0,
                              "files": [{"path": artifact.name, "bytes": artifact.stat().st_size, "sha16": sha16(artifact)}],
                              "logs": [log.name]})
            report = audit_artifacts({"cases": cases}, root)
            self.assertFalse(report["passed"])
            self.assertEqual(report["computed"]["case_count"], 3)
            fatal = next(b for b in report["blockers"] if b["code"] == "BLOCKER_COMSOL_FATAL_LOG")
            self.assertEqual(fatal["evidence"]["case_id"], "scale-10")

    def test_comsol_artifact_checksum_drift_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / "out.txt"
            artifact.write_text("original", encoding="utf-8")
            expected = {"path": "out.txt", "bytes": artifact.stat().st_size, "sha16": sha16(artifact)}
            artifact.write_text("changed", encoding="utf-8")
            report = audit_artifacts({"cases": [{"case_id": "x", "exit_code": 0, "files": [expected], "logs": []}]}, root)
            self.assertFalse(report["passed"])
            self.assertIn("BLOCKER_COMSOL_ARTIFACT_DRIFT", {b["code"] for b in report["blockers"]})

    def test_trajectory_logger_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "traj.jsonl"
            traj = ResearchTrajectory("t1", "electrochemistry", "test prompt", "test-model")
            traj.add_turn({"fe": 120}, {"passed": False, "score": 0.0})
            traj.add_turn({"fe": 98}, {"passed": True, "score": 1.0})
            append_trajectory_jsonl(log_file, traj)

            summary = summarize_trajectories_jsonl(log_file)
            self.assertEqual(summary["total"], 1)
            self.assertEqual(summary["initial_pass_rate"], 0.0)
            self.assertEqual(summary["final_pass_rate"], 1.0)
            self.assertEqual(summary["self_corrected_count"], 1)

    def test_mini_eval_mock_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_report = Path(tmp) / "report.json"
            out_traj = Path(tmp) / "trajs.jsonl"
            summary = run_eval(
                bench_path=REPO_ROOT / "eval" / "mini_bench_12.jsonl",
                mode="mock",
                max_turns=3,
                trajectory_path=out_traj,
                output_path=out_report,
            )
            self.assertEqual(summary["total_tasks"], 12)
            self.assertEqual(summary["pass_at_1_count"], 0)
            self.assertEqual(summary["final_pass_count"], 12)
            self.assertEqual(summary["self_corrected_count"], 12)
            loaded = json.loads(out_report.read_text(encoding="utf-8"))
            self.assertEqual(loaded["final_pass_rate"], 1.0)

    def test_openai_sdk_adapter_returns_chat_content_and_closes_client_without_sdk_installed(self) -> None:
        fake_openai = ModuleType("openai")
        fake_openai.APIStatusError = type("APIStatusError", (Exception,), {})
        openai_client = MagicMock()
        fake_openai.OpenAI = openai_client
        client = openai_client.return_value
        client.chat.completions.create.return_value.choices = [
            MagicMock(message=MagicMock(content="hello"))
        ]

        with patch.dict(sys.modules, {"openai": fake_openai}):
            result = call_openai_compatible(
                messages=[{"role": "user", "content": "hello"}],
                model="test-model-id",
                base_url="https://example.invalid/v1",
                api_key="test-key",
            )

        self.assertEqual(result, "hello")
        openai_client.assert_called_once_with(
            base_url="https://example.invalid/v1",
            api_key="test-key",
            timeout=90,
        )
        client.chat.completions.create.assert_called_once_with(
            model="test-model-id",
            messages=[{"role": "user", "content": "hello"}],
            temperature=0.2,
        )
        client.close.assert_called_once_with()

    # --- 5. Real CLI subprocess integration tests ---

    def test_echem_cli_stdin_valid_payload_emits_json_and_exit_zero(self) -> None:
        payload = {
            "reaction": "CO",
            "temperature_k": 298.15,
            "ph": 7.0,
            "reference_electrode": "Ag/AgCl_sat",
            "measured_potential_v": -1.30,
            "reported_rhe_v": -0.6889,
            "current_ma": -50.0,
            "current_density_ma_cm2": -50.0,
            "area_basis": "geometric",
            "rs_ohm": 4.0,
            "ir_compensation_fraction": 0.85,
            "faradaic_efficiencies_pct": {"CO": 84.0, "H2": 14.0},
        }
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "verify_echem.py")],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            cwd=REPO_ROOT,
            check=False,
        )

        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report["passed"])
        self.assertEqual(report["verdict"], "PASS")

    def test_echem_cli_stdin_invalid_payload_emits_blocker_and_exit_one(self) -> None:
        payload = {
            "reaction": "CO",
            "faradaic_efficiencies_pct": {"CO": 90.0, "H2": 30.0},
        }
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "verify_echem.py")],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            cwd=REPO_ROOT,
            check=False,
        )

        self.assertEqual(proc.returncode, 1, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertFalse(report["passed"])
        self.assertIn(
            "BLOCKER_FE_CLOSURE_EXCEEDS_100",
            {item["code"] for item in report["blockers"]},
        )


if __name__ == "__main__":
    unittest.main()
