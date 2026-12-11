"""Contract tests for the v0.1 LSV diagnostic layer."""

from __future__ import annotations

import csv
import json
import math
import subprocess
import sys
import unittest
import shutil
import uuid
from pathlib import Path

from diagnose.lsv import HAS_NUMPY, diagnose

ROOT = Path(__file__).resolve().parent.parent


def standard_meta() -> dict:
    one = {
        "reference_electrode": "Ag/AgCl", "reference_fill": "sat_KCl",
        "ph_measured": 7.0, "ph_method": "electrode",
        "temperature_k": 298.15, "electrolyte": "0.5 M H2SO4",
        "scan_rate_mv_s": 5.0, "scan_direction": "anodic", "cycle_index": 3,
        "normalization_basis": "geometric", "loading_mg_cm2": 1.0,
        "area_cm2": 1.0, "ir_corrected": True, "rs_ohm": 100.0,
        "rs_method": "eis", "ecsa_cm2": 1.0, "ecsa_method": "cdl",
        "ecsa_uncertainty_pct": 5.0, "substrate": "GC",
        "counter_electrode": "Pt", "rotation_rpm": 1600,
        "current_convention": "anodic_positive",
    }
    return {"a": dict(one), "b": dict(one)}


class Fixture:
    def __init__(self, folder: Path, count: int = 240, slope_a: float = 0.07,
                 slope_b: float = 0.07, start_log: float = 0.0):
        self.folder = folder
        self.paths = {k: folder / f"{k}.csv" for k in ("a", "b")}
        self.meta_path = folder / "meta.json"
        self.meta = standard_meta()
        self.rows: dict[str, list[tuple[object, object]]] = {}
        for group, slope, factor in (("a", slope_a, 1.0), ("b", slope_b, 0.8)):
            self.rows[group] = [
                (0.10 + slope * (start_log + 2.1*i/(count-1)),
                 factor * 10 ** (start_log + 2.1*i/(count-1)))
                for i in range(count)
            ]
        self.save()

    def save(self) -> None:
        for group in ("a", "b"):
            with self.paths[group].open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("potential_v", "current_density_ma_cm2"))
                writer.writerows(self.rows[group])
        self.meta_path.write_text(json.dumps(self.meta), encoding="utf-8")

    def run(self) -> dict:
        self.save()
        return diagnose(self.paths["a"], self.paths["b"], self.meta_path)[0]


@unittest.skipUnless(HAS_NUMPY, "诊断层需要 numpy；零依赖环境跳过（不把 numpy 变必需）")
class TestLSVDiagnostic(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = ROOT / "tests" / f"_lsv_case_{uuid.uuid4().hex}"
        created = False

        def cleanup() -> None:
            if created:
                shutil.rmtree(self.folder)

        self.addCleanup(cleanup)
        self.folder.mkdir()
        created = True
        self.fx = Fixture(self.folder)

    def codes(self, report: dict) -> set[str]:
        return {f["code"] for f in report["flags"]}

    def test_standard_pair_passes(self) -> None:
        d = self.fx.run()
        self.assertEqual(d["verdict"], "PASS")
        self.assertTrue(d["comparable"])
        self.assertEqual(d["reversal"]["basis"]["geometric"], "A>B")

    def test_tafel_below_r2_threshold_has_no_slope(self) -> None:
        count = len(self.fx.rows["a"])
        self.fx.rows["a"] = [
            (potential + 0.004 * math.sin(2 * math.pi * 5 * i / (count - 1)), current)
            for i, (potential, current) in enumerate(self.fx.rows["a"])
        ]
        d = self.fx.run()
        self.assertGreater(d["tafel"]["candidates"], 0)
        self.assertIsNone(d["tafel"]["a"]["b"])
        self.assertIsNone(d["tafel"]["a"]["r2"])
        self.assertTrue(any(g["field"] == "a.tafel_window" and
                            g["why"] == "无窗口达标（R²<0.99）" for g in d["gaps"]))

    def test_scan_rate_mismatch_blocks_comparison(self) -> None:
        self.fx.meta["b"]["scan_rate_mv_s"] = 10.0
        d = self.fx.run()
        self.assertEqual(d["verdict"], "BLOCK")
        self.assertFalse(d["comparable"])
        self.assertIsNone(d["reversal"]["basis"]["geometric"])

    def test_ph_difference_within_tolerance_compares(self) -> None:
        self.fx.meta["b"]["ph_measured"] = 7.04
        d = self.fx.run()
        self.assertTrue(d["comparable"])
        self.assertFalse(any(r["field"] == "ph_measured" for r in d["reasons"]))

    def test_ph_difference_above_tolerance_blocks(self) -> None:
        for measured in (7.08, 7.2):
            with self.subTest(ph_measured=measured):
                self.fx.meta["b"]["ph_measured"] = measured
                d = self.fx.run()
                self.assertEqual(d["verdict"], "BLOCK")
                self.assertFalse(d["comparable"])
                self.assertTrue(any(r["field"] == "ph_measured" for r in d["reasons"]))

    def test_changed_criteria_file_changes_cli_behavior(self) -> None:
        self.fx.meta["b"]["ph_measured"] = 7.08
        self.assertFalse(self.fx.run()["comparable"])

        package = self.folder / "diagnose"
        package.mkdir()
        for name in ("__init__.py", "lsv.py", "criteria.json"):
            shutil.copy2(ROOT / "diagnose" / name, package / name)
        criteria_path = package / "criteria.json"
        criteria = json.loads(criteria_path.read_text(encoding="utf-8"))
        next(row for row in criteria if row["key"] == "comparability.ph_tol")["value"] = 0.10
        criteria_path.write_text(json.dumps(criteria), encoding="utf-8")
        out = self.folder / "changed.json"
        completed = subprocess.run(
            [sys.executable, "-B", "-m", "diagnose.lsv",
             "--a", str(self.fx.paths["a"]), "--b", str(self.fx.paths["b"]),
             "--meta", str(self.fx.meta_path), "--out", str(self.folder / "changed.md"),
             "--json", str(out)], cwd=self.folder, capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(json.loads(out.read_text(encoding="utf-8"))["comparable"])

    def test_missing_criteria_key_fails_on_import(self) -> None:
        package = self.folder / "diagnose"
        package.mkdir()
        for name in ("__init__.py", "lsv.py", "criteria.json"):
            shutil.copy2(ROOT / "diagnose" / name, package / name)
        criteria_path = package / "criteria.json"
        criteria = json.loads(criteria_path.read_text(encoding="utf-8"))
        criteria = [row for row in criteria if row["key"] != "tafel.min_r2"]
        criteria_path.write_text(json.dumps(criteria), encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, "-B", "-m", "diagnose.lsv"],
            cwd=self.folder, capture_output=True, text=True)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("tafel.min_r2", completed.stderr)

    def test_reference_or_unit_error_is_red(self) -> None:
        self.fx.meta["b"]["reference_fill"] = "unknown"
        d = self.fx.run()
        self.assertEqual(d["verdict"], "BLOCK")
        self.assertTrue(any(r["field"] == "reference_electrode" for r in d["reasons"]))

    def test_meta_contradiction_is_red(self) -> None:
        self.fx.meta["b"]["rs_method"] = "none"
        d = self.fx.run()
        self.assertEqual(d["verdict"], "BLOCK")
        self.assertIn("META_CONTRADICTION", self.codes(d))

    def test_empty_csv_has_nonzero_exit_and_gap(self) -> None:
        self.fx.rows["a"] = []
        self.fx.save()
        cmd = [sys.executable, "-m", "diagnose.lsv", "--a", str(self.fx.paths["a"]),
               "--b", str(self.fx.paths["b"]), "--meta", str(self.fx.meta_path),
               "--out", str(self.fx.folder / "out.md"),
               "--json", str(self.fx.folder / "out.json")]
        completed = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        self.assertNotEqual(completed.returncode, 0)
        d = json.loads((self.fx.folder / "out.json").read_text(encoding="utf-8"))
        self.assertIn("EMPTY_DATA", self.codes(d))
        self.assertTrue(any(g["why"] == "无数据" for g in d["gaps"]))

    def test_nan_break_is_red_and_no_fit(self) -> None:
        self.fx.rows["a"][30] = ("nan", "nan")
        d = self.fx.run()
        self.assertIn("DATA_NONFINITE", self.codes(d))
        self.assertEqual(d["verdict"], "FAIL")
        self.assertIsNone(d["tafel"]["a"]["b"])

    def test_duplicate_potential_is_flagged(self) -> None:
        self.fx.rows["a"][20] = (self.fx.rows["a"][19][0], self.fx.rows["a"][20][1])
        d = self.fx.run()
        self.assertIn("DUPLICATE_POTENTIAL", self.codes(d))
        self.assertIsNone(d["tafel"]["a"]["b"])

    def test_below_fifty_points_has_no_tafel(self) -> None:
        self.fx.rows["a"] = self.fx.rows["a"][:49]
        d = self.fx.run()
        self.assertIn("TOO_FEW_POINTS", self.codes(d))
        self.assertIsNone(d["tafel"]["a"]["b"])

    def test_compensation_low_is_red(self) -> None:
        self.fx.meta["a"]["rs_ohm"] = 0.0001
        d = self.fx.run()
        self.assertIn("COMPENSATION_LOW", self.codes(d))
        self.assertEqual(d["verdict"], "FAIL")

    def test_negative_differential_resistance_is_red(self) -> None:
        potential, current = self.fx.rows["a"][100]
        self.fx.rows["a"][100] = (float(potential)-0.03, current)
        d = self.fx.run()
        self.assertIn("NEGATIVE_DIFF_RESISTANCE", self.codes(d))
        self.assertEqual(d["verdict"], "FAIL")

    def test_ecsa_reversal_is_red_with_range_and_uncertainty(self) -> None:
        self.fx.meta["a"]["ecsa_cm2"] = 3.0
        d = self.fx.run()
        self.assertIn("APPARENT_REVERSAL", self.codes(d))
        self.assertEqual(d["verdict"], "FAIL")
        self.assertEqual(d["reversal"]["basis"]["geometric"], "A>B")
        self.assertEqual(d["reversal"]["basis"]["ecsa"], "B>A")
        self.assertEqual(len(d["reversal"]["range"]), 2)
        self.assertIsNotNone(d["reversal"]["ecsa_uncertainty_pct"])

    def test_ecsa_method_mismatch_suppresses_reversal(self) -> None:
        self.fx.meta["a"]["ecsa_cm2"] = 3.0
        self.fx.meta["b"]["ecsa_method"] = "hupd"
        d = self.fx.run()
        self.assertIn("ECSA_METHOD_MISMATCH", self.codes(d))
        self.assertIsNone(d["reversal"]["code"])

    def test_missing_ecsa_is_null_and_gap(self) -> None:
        for k in ("a", "b"):
            self.fx.meta[k]["ecsa_cm2"] = None
            self.fx.meta[k]["ecsa_method"] = None
        d = self.fx.run()
        self.assertIsNone(d["reversal"]["basis"]["ecsa"])
        self.assertTrue(any(g["field"] == "ecsa" for g in d["gaps"]))

    def test_nominal_ph_does_not_enable_rhe_conversion(self) -> None:
        self.fx.meta["a"]["ph"] = 7.0
        self.fx.meta["a"]["ph_measured"] = None
        d = self.fx.run()
        self.assertEqual(d["verdict"], "BLOCK")
        self.assertIn("ph_unverified", self.codes(d))

    def test_low_current_without_blank_is_marked(self) -> None:
        self.fx = Fixture(self.folder, start_log=-1.0)
        d = self.fx.run()
        self.assertIn("low_current_unverified", self.codes(d))
        self.assertTrue(any(g["answers"] == "补空白扫描" for g in d["gaps"]))

    def test_mechanism_downgrades_without_cross_control(self) -> None:
        self.fx = Fixture(self.folder, slope_a=0.05, slope_b=0.10)
        d = self.fx.run()
        self.assertIn("条件不足", d["mechanism"]["hint"])
        self.assertEqual(d["mechanism"]["hypotheses"], [])

    def test_every_contract_item_has_evidence(self) -> None:
        self.fx.meta["a"]["ecsa_cm2"] = 3.0
        d = self.fx.run()
        ids = {e["id"] for e in d["evidence"]}
        items = d["flags"] + d["gaps"] + [d["reversal"], d["tafel"]["a"], d["tafel"]["b"]]
        self.assertTrue(all(item["evidence_id"] in ids for item in items))
        self.assertEqual(d["errors"], [])

    def test_repeat_json_is_byte_identical(self) -> None:
        first = json.dumps(self.fx.run(), ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        second = json.dumps(self.fx.run(), ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        self.assertEqual(first, second)

    def test_cli_writes_both_reports_exit_zero(self) -> None:
        out, js = self.fx.folder / "report.md", self.fx.folder / "report.json"
        completed = subprocess.run(
            [sys.executable, "-m", "diagnose.lsv", "--a", str(self.fx.paths["a"]),
             "--b", str(self.fx.paths["b"]), "--meta", str(self.fx.meta_path),
             "--out", str(out), "--json", str(js)], cwd=ROOT,
            capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(out.is_file())
        self.assertEqual(json.loads(js.read_text(encoding="utf-8"))["schema_version"], "diagnose-lsv/0.1")


if __name__ == "__main__":
    unittest.main()
