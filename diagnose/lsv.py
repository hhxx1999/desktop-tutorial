"""Deterministic, fail-closed comparison of two LSV scans.

The numerical conventions selected where the v0.1 specification is silent are
listed in diagnose/README.md. This module never silently drops CSV rows.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any

try:
    import numpy as np
except ImportError:  # 零依赖环境：诊断层不把 numpy 变成必需
    np = None
HAS_NUMPY = np is not None

SCHEMA = "diagnose-lsv/0.1"


def _load_criteria(path: Path) -> dict[str, float]:
    entries = json.loads(path.read_text(encoding="utf-8"))
    criteria = {entry["key"]: entry["value"] for entry in entries}
    required = (
        "tafel.min_decades", "tafel.min_r2", "tafel.stability_delta_b",
        "tafel.multi_slope_drift", "comparability.ph_tol",
        "comparability.temp_tol_k", "comparability.scan_rate_pct",
        "comparability.rhe_mv", "mechanism.min_slope_diff",
    )
    for key in required:
        if key not in criteria:
            raise KeyError(f"{path} 缺少判据 key: {key}")
    return criteria


_C = _load_criteria(Path(__file__).with_name("criteria.json"))
TAFEL_MIN_DECADES = _C["tafel.min_decades"]
TAFEL_MIN_R2 = _C["tafel.min_r2"]
TAFEL_STABILITY_DELTA_B_MV = _C["tafel.stability_delta_b"]
TAFEL_MULTI_SLOPE_DRIFT_MV = _C["tafel.multi_slope_drift"]
PH_TOL = _C["comparability.ph_tol"]
TEMP_TOL_K = _C["comparability.temp_tol_k"]
SCAN_RATE_TOL = _C["comparability.scan_rate_pct"]
RHE_TOL_MV = _C["comparability.rhe_mv"]
MECH_MIN_SLOPE_DIFF_MV = _C["mechanism.min_slope_diff"]
R = 8.314462618
F = 96485.33212
REF_SHE = {
    ("RHE", "none"): 0.0,
    ("Ag/AgCl", "sat_KCl"): 0.197,
    ("Ag/AgCl", "3.5M_KCl"): 0.205,
    ("Ag/AgCl", "3M_KCl"): 0.210,
}
REQUIRED = (
    "reference_electrode", "reference_fill", "ph_measured", "ph_method",
    "temperature_k", "electrolyte", "scan_rate_mv_s", "scan_direction",
    "cycle_index", "ir_corrected", "rs_ohm", "rs_method",
    "current_convention",
)
ECHO_FIELDS = REQUIRED + (
    "normalization_basis", "loading_mg_cm2", "area_cm2", "ecsa_cm2",
    "cdl_mf", "c_dl_ref_uf_cm2", "ecsa_method", "ecsa_uncertainty_pct",
    "substrate", "counter_electrode", "rotation_rpm",
    "cross_condition_control_reproduced", "blank_csv", "ph",
)
GAP_ORDER = {name: i for i, name in enumerate(
    ("block", "incomparable", "data_bad", "missing_field", "better_control")
)}


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fit(x: np.ndarray, y: np.ndarray) -> tuple[float, float, float] | None:
    if len(x) < 2 or float(np.ptp(x)) == 0:
        return None
    slope, intercept = np.polyfit(x, y, 1)
    predicted = slope * x + intercept
    total = float(np.sum((y - np.mean(y)) ** 2))
    r2 = 1 - float(np.sum((y - predicted) ** 2)) / total if total > 0 else 0.0
    return float(slope), float(intercept), r2


class Report:
    def __init__(self, a: Path, b: Path, meta: Path):
        self.data: dict[str, Any] = {
            "schema_version": SCHEMA,
            "input_hash": {"a": _sha(a), "b": _sha(b), "meta": _sha(meta)},
            "meta_echo": {"a": None, "b": None},
            "verdict": "BLOCK", "comparable": False, "reasons": [],
            "flags": [],
            "tafel": {"a": self.empty_tafel(), "b": self.empty_tafel(), "candidates": 0},
            "reversal": {"basis": {"geometric": None, "loading": None, "ecsa": None},
                         "range": None, "range_unit": "mA/cm2", "code": None, "ecsa_uncertainty_pct": None,
                         "recommended_basis": None, "evidence_id": None},
            "gaps": [], "evidence": [], "errors": [],
            "ir": {"a": {"r_est_ohm": None, "r2": None, "points": None},
                   "b": {"r_est_ohm": None, "r2": None, "points": None}},
            "mechanism": {"slope_difference_mv_dec": None, "hint": None,
                          "hypotheses": [], "evidence_id": None},
        }

    @staticmethod
    def empty_tafel() -> dict[str, Any]:
        return {"b": None, "r2": None, "window": None, "points": None,
                "stable": None, "segments": None, "evidence_id": None}

    def evidence(self, kind: str, ref: str | None, note: str) -> str:
        eid = f"E-{len(self.data['evidence']) + 1}"
        self.data["evidence"].append({"id": eid, "type": kind, "ref": ref, "note": note})
        return eid

    def flag(self, code: str, severity: str, eid: str, group: str | None = None) -> None:
        flags = self.data["flags"]
        flags.append({"id": f"F-{len(flags) + 1:02d}", "code": code,
                      "severity": severity, "group": group, "evidence_id": eid})

    def gap(self, code: str, field: str, why: str, answers: str, eid: str) -> None:
        self.data["gaps"].append({"code": code, "field": field, "why": why,
                                  "answers": answers, "evidence_id": eid})

    def reason(self, field: str, a: Any, b: Any, rule: str, eid: str) -> None:
        self.data["reasons"].append({"field": field, "a": a, "b": b,
                                     "rule": rule, "evidence_id": eid})
        self.gap("incomparable", field, f"{field} 不满足 {rule}",
                 "统一条件后才能比较两组曲线", eid)

    def finish(self, empty: bool = False) -> dict[str, Any]:
        d = self.data
        for group in ("a", "b"):
            if d["tafel"][group]["evidence_id"] is None:
                d["tafel"][group]["evidence_id"] = self.evidence(
                    "window", group, "Tafel 未能给出单值；详见数据及缺口记录")
        if d["reversal"]["evidence_id"] is None:
            d["reversal"]["evidence_id"] = self.evidence(
                "normalization", "a.csv,b.csv", "未报告基准反转；详见三基准排序及缺口")
        d["gaps"].sort(key=lambda g: (GAP_ORDER[g["code"]], g["field"], g["why"]))
        d["verdict"] = "BLOCK" if empty or not d["comparable"] else (
            "FAIL" if any(f["severity"] == "error" for f in d["flags"]) else "PASS")
        ids = {e["id"] for e in d["evidence"]}
        items = d["flags"] + d["gaps"] + [d["tafel"][k] for k in ("a", "b")]
        items.append(d["reversal"])
        if any(item["evidence_id"] not in ids for item in items):
            d["errors"].append("missing_evidence_id")
            d["verdict"] = "FAIL"
        return d


def _load_csv(path: Path, group: str, report: Report) -> dict[str, Any]:
    result: dict[str, Any] = {"e": np.array([]), "current": np.array([]),
                              "mode": None, "rows": 0, "valid": 0, "bad": False}
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            fields = reader.fieldnames or []
            if "potential_v" not in fields or not ({"current_a", "current_density_ma_cm2"} & set(fields)):
                eid = report.evidence("csv", path.name, "缺少电位列或明确单位的电流列")
                report.flag("UNIT_OR_COLUMN_ERROR", "error", eid, group)
                report.gap("data_bad", f"{group}.csv_columns", "列名或电流单位无效", "提供指定 CSV 列名", eid)
                return result
            if "current_a" in fields and "current_density_ma_cm2" in fields:
                eid = report.evidence("csv", path.name, "同时给出两种电流列，无法确定使用哪列")
                report.flag("UNIT_OR_COLUMN_ERROR", "error", eid, group)
                report.gap("data_bad", f"{group}.current_unit", "电流单位有歧义", "只保留一种电流列", eid)
                return result
            mode = "current_a" if "current_a" in fields else "current_density_ma_cm2"
            result["mode"] = mode
            es, currents, bad = [], [], []
            for line, row in enumerate(reader, start=2):
                result["rows"] += 1
                e, current = _number(row.get("potential_v")), _number(row.get(mode))
                time_value = _number(row.get("time_s")) if "time_s" in fields else 0.0
                if e is None or current is None or time_value is None:
                    bad.append(line)
                else:
                    es.append(e)
                    currents.append(current)
            if bad:
                result["bad"] = True
                eid = report.evidence("rows", f"{path.name}:{bad[0]}-{bad[-1]}",
                                      f"{len(bad)} 行非有限数或断点，全部保留在审计记录")
                report.flag("DATA_NONFINITE", "error", eid, group)
                report.gap("data_bad", f"{group}.nonfinite", "NaN 或断点", "补测或更正原始行", eid)
            result["e"] = np.asarray(es, dtype=float)
            result["current"] = np.asarray(currents, dtype=float)
            result["valid"] = len(es)
    except (OSError, UnicodeError, csv.Error) as exc:
        eid = report.evidence("csv", path.name, str(exc))
        report.flag("DATA_READ_ERROR", "error", eid, group)
        report.gap("data_bad", f"{group}.csv", "无法读取数据", "提供有效 UTF-8 CSV", eid)
        return result
    if result["rows"] == 0:
        eid = report.evidence("csv", path.name, "无数据")
        report.flag("EMPTY_DATA", "error", eid, group)
        report.gap("block", f"{group}.csv", "无数据", "提供含观测点的扫描", eid)
    elif result["valid"]:
        e = result["e"]
        if len(np.unique(e)) < len(e):
            result["bad"] = True
            eid = report.evidence("rows", path.name, "重复电位")
            report.flag("DUPLICATE_POTENTIAL", "error", eid, group)
            report.gap("data_bad", f"{group}.potential_v", "重复电位", "核对扫描原始顺序", eid)
        if len(e) > 1:
            direction = np.diff(e)
            if np.any(direction > 0) and np.any(direction < 0):
                result["bad"] = True
                eid = report.evidence("rows", path.name, "电位扫描方向在同一 CSV 中回折")
                report.flag("POTENTIAL_DIRECTION_BREAK", "error", eid, group)
                report.gap("data_bad", f"{group}.potential_direction", "扫描方向断点",
                           "核对是否混入多个扫描段", eid)
        if result["valid"] < 50:
            eid = report.evidence("count", path.name, f"有效点数 {result['valid']} < 50")
            report.flag("TOO_FEW_POINTS", "error", eid, group)
            report.gap("data_bad", f"{group}.points", "少于 50 点", "增加采样点后再做 Tafel", eid)
    return result


def _meta(meta: dict[str, Any], report: Report) -> dict[str, dict[str, Any]]:
    out = {}
    for group in ("a", "b"):
        raw = meta.get(group)
        if not isinstance(raw, dict):
            raw = {}
        m = {key: raw.get(key) for key in ECHO_FIELDS}
        if m["normalization_basis"] is None:
            m["normalization_basis"] = "geometric"
            eid = report.evidence("meta", f"meta.{group}.normalization_basis", "按缺省几何基准")
            report.flag("defaulted", "warn", eid, group)
        for field in REQUIRED:
            val = m[field]
            if val is None or val == "":
                eid = report.evidence("meta", f"meta.{group}.{field}", "必填字段缺失")
                if field == "ph_measured" and m["ph"] is not None:
                    report.flag("ph_unverified", "error", eid, group)
                elif field in ("ir_corrected", "rs_ohm", "rs_method"):
                    report.flag("ir_unknown", "warn", eid, group)
                else:
                    report.flag("MISSING_FIELD", "error", eid, group)
                report.gap("missing_field", f"{group}.{field}", "必填字段缺失",
                           "补齐后可复核可比性和对应计算", eid)
        enums = {
            "scan_direction": {"anodic", "cathodic"},
            "normalization_basis": {"geometric", "loading", "ecsa"},
            "rs_method": {"eis", "intercept", "none"},
            "current_convention": {"anodic_positive", "cathodic_positive"},
            "ecsa_method": {"cdl", "hupd", "co_strip", "n2o"},
        }
        for field, accepted in enums.items():
            if m[field] is not None and (not isinstance(m[field], str) or m[field] not in accepted):
                eid = report.evidence("meta", f"meta.{group}.{field}", "不在规格枚举中")
                report.flag("META_INVALID", "error", eid, group)
                report.gap("block", f"{group}.{field}", "枚举值无效", "使用规格允许的值", eid)
        if m["ir_corrected"] is not None and type(m["ir_corrected"]) is not bool:
            eid = report.evidence("meta", f"meta.{group}.ir_corrected", "必须是 JSON 布尔值")
            report.flag("META_INVALID", "error", eid, group)
            report.gap("block", f"{group}.ir_corrected", "布尔字段无效", "改为 true 或 false", eid)
        for field in ("temperature_k", "scan_rate_mv_s", "area_cm2", "loading_mg_cm2",
                      "ecsa_cm2", "cdl_mf", "c_dl_ref_uf_cm2"):
            if m[field] is not None and (_number(m[field]) is None or _number(m[field]) <= 0):
                eid = report.evidence("meta", f"meta.{group}.{field}", "应为有限正数")
                report.flag("META_INVALID", "error", eid, group)
                report.gap("block", f"{group}.{field}", "数值字段无效", "提供有限正数", eid)
        if m["rs_ohm"] is not None and (_number(m["rs_ohm"]) is None or _number(m["rs_ohm"]) < 0):
            eid = report.evidence("meta", f"meta.{group}.rs_ohm", "应为有限非负数")
            report.flag("META_INVALID", "error", eid, group)
            report.gap("block", f"{group}.rs_ohm", "Rs 数值无效", "提供有限非负数", eid)
        cycle = _number(m["cycle_index"])
        if m["cycle_index"] is not None and (cycle is None or cycle < 1 or not cycle.is_integer()):
            eid = report.evidence("meta", f"meta.{group}.cycle_index", "应为正整数")
            report.flag("META_INVALID", "error", eid, group)
            report.gap("block", f"{group}.cycle_index", "圈数无效", "提供正整数", eid)
        for field in ("substrate", "counter_electrode", "rotation_rpm"):
            if m[field] is None:
                eid = report.evidence("meta", f"meta.{group}.{field}", "建议字段缺失")
                report.flag("unverified", "warn", eid, group)
                report.gap("better_control", f"{group}.{field}", "未记录控制条件",
                           "补齐后可检查条件差异", eid)
        if m["ph_measured"] is None and m["ph"] is None:
            eid = report.evidence("meta", f"meta.{group}.ph_measured", "不能换算 RHE")
            report.flag("ph_unverified", "error", eid, group)
        if m["ir_corrected"] is True and m["rs_method"] == "none":
            eid = report.evidence("meta", f"meta.{group}.ir_corrected", "已补偿与无 Rs 方法矛盾")
            report.flag("META_CONTRADICTION", "error", eid, group)
            report.gap("block", f"{group}.ir_corrected", "元数据自相矛盾", "核对补偿记录", eid)
        if m["ecsa_method"] is not None and m["ecsa_cm2"] is None and (
            m["cdl_mf"] is None or m["c_dl_ref_uf_cm2"] is None):
            eid = report.evidence("meta", f"meta.{group}.ecsa_method", "方法有值但无 ECSA 或完整 Cdl 数据")
            report.flag("META_CONTRADICTION", "error", eid, group)
            report.gap("block", f"{group}.ecsa_method", "元数据自相矛盾", "提供 ECSA 测量值", eid)
        if (m["ecsa_cm2"] is not None or m["cdl_mf"] is not None) and m["ecsa_method"] is None:
            eid = report.evidence("meta", f"meta.{group}.ecsa_method", "有 ECSA 数据但未记录方法")
            report.flag("ECSA_METHOD_UNKNOWN", "warn", eid, group)
            report.gap("missing_field", f"{group}.ecsa_method", "ECSA 方法未知",
                       "补齐后才能判断 ECSA 排序与反转", eid)
        out[group] = m
    report.data["meta_echo"] = out
    return out


def _ref_offset(m: dict[str, Any]) -> float | None:
    if not isinstance(m["reference_electrode"], str) or not isinstance(m["reference_fill"], str):
        return None
    ref = (m["reference_electrode"], m["reference_fill"])
    pH, temp = _number(m["ph_measured"]), _number(m["temperature_k"])
    if ref not in REF_SHE or pH is None or temp is None:
        return None
    if ref[0] == "RHE":
        return 0.0
    return REF_SHE[ref] + 2.303 * R * temp / F * pH


def _compare_meta(m: dict[str, dict[str, Any]], report: Report) -> None:
    a, b = m["a"], m["b"]
    blocking = False
    for field in REQUIRED:
        if a[field] is None or b[field] is None:
            eid = report.evidence("meta", f"meta.*.{field}", "C1 必填字段不完整")
            report.reason(field, a[field], b[field], "required", eid)
            blocking = True
    numeric_fields = {"ph_measured": (PH_TOL, f"ph_difference_gt_{PH_TOL}"),
                      "temperature_k": (TEMP_TOL_K, f"temperature_tol_{TEMP_TOL_K}K")}
    for field in ("electrolyte", "ph_measured", "temperature_k", "scan_rate_mv_s",
                  "scan_direction", "cycle_index", "normalization_basis", "ir_corrected"):
        av, bv = a[field], b[field]
        if av is None or bv is None:
            continue
        if field in numeric_fields:
            x, y = _number(av), _number(bv)
            tol, rule = numeric_fields[field]
            different = x is None or y is None or abs(x - y) > tol
        elif field == "scan_rate_mv_s":
            x, y = _number(av), _number(bv)
            rule = "scan_rate_tol_5pct"
            different = x is None or y is None or x <= 0 or y <= 0 or abs(x-y) / min(x, y) > SCAN_RATE_TOL
        else:
            rule = "same_value"
            different = av != bv
        if different:
            eid = report.evidence("meta", f"meta.*.{field}", f"A={av}; B={bv}; {rule}")
            report.reason(field, av, bv, rule, eid)
            blocking = True
    off_a, off_b = _ref_offset(a), _ref_offset(b)
    if off_a is None or off_b is None:
        eid = report.evidence("conversion", "meta.*.reference_electrode", "参比或填充液不受支持；或缺实测 pH")
        report.reason("reference_electrode", a["reference_electrode"], b["reference_electrode"],
                      "rhe_conversion_unavailable", eid)
        blocking = True
    else:
        delta_mv = abs(off_a - off_b) * 1000
        if delta_mv >= RHE_TOL_MV and delta_mv <= 20:
            eid = report.evidence("conversion", "meta.*.reference_electrode", f"RHE 偏移差 {delta_mv:.3f} mV")
            report.flag("ref_offset", "warn", eid)
            report.gap("better_control", "reference_offset", f"{RHE_TOL_MV}–20 mV 参比偏移",
                       "校准后才可比绝对过电位或起始电位", eid)
        elif delta_mv > 20:
            eid = report.evidence("conversion", "meta.*.reference_electrode", f"RHE 偏移差 {delta_mv:.3f} mV")
            report.reason("reference_electrode", off_a, off_b, "rhe_offset_gt_20mV", eid)
            blocking = True
    for field in ("substrate", "counter_electrode", "rotation_rpm", "loading_mg_cm2"):
        if a[field] is not None and b[field] is not None and a[field] != b[field]:
            eid = report.evidence("meta", f"meta.*.{field}", f"A={a[field]}; B={b[field]}")
            report.reason(field, a[field], b[field], "record_only", eid)
            # Record-only differences do not create an incomparable gap.
            report.data["gaps"].pop()
    if any(f["code"] in ("META_CONTRADICTION", "META_INVALID") for f in report.data["flags"]):
        blocking = True
    report.data["comparable"] = not blocking


def _current(scan: dict[str, Any], m: dict[str, Any]) -> tuple[np.ndarray | None, np.ndarray | None]:
    area = _number(m["area_cm2"])
    if scan["mode"] == "current_a":
        current = scan["current"]
        j = current * 1000 / area if area is not None and area > 0 else None
    elif scan["mode"] == "current_density_ma_cm2":
        j = scan["current"]
        current = j * area / 1000 if area is not None and area > 0 else None
    else:
        return None, None
    return current, j


def _ecsa(m: dict[str, Any]) -> float | None:
    direct = _number(m["ecsa_cm2"])
    cdl, ref = _number(m["cdl_mf"]), _number(m["c_dl_ref_uf_cm2"])
    value = direct if direct is not None else (cdl * 1000 / ref if cdl is not None and ref is not None and ref > 0 else None)
    return value if value is not None and value > 0 else None


def _self_checks(group: str, scan: dict[str, Any], m: dict[str, Any], report: Report) -> None:
    if scan["valid"] == 0:
        return
    current, j = _current(scan, m)
    convention = m["current_convention"]
    if convention in ("anodic_positive", "cathodic_positive"):
        expected = 1 if (convention == "anodic_positive") == (m["scan_direction"] == "anodic") else -1
        if np.any(scan["current"] * expected < 0):
            eid = report.evidence("sign", group, "电流符号与约定及扫描方向不符")
            report.flag("CURRENT_SIGN_MISMATCH", "error", eid, group)
    elif convention is None:
        eid = report.evidence("sign", group, "未给电流正方向")
        report.flag("unknown", "warn", eid, group)
    # A potential reversal blocks fitting, but its intact adjacent rows can
    # still show negative dE/dI in acquisition order.
    if current is not None and scan["valid"] == scan["rows"] and len(np.unique(scan["e"])) == scan["valid"]:
        di, de = np.diff(current), np.diff(scan["e"])
        negative = (np.abs(di) > 1e-12) & (de * di < 0)
        if np.any(negative):
            index = int(np.flatnonzero(negative)[0]) + 2
            eid = report.evidence("rows", f"{group}.csv:{index}-{index+1}", "dE/dI < 0")
            report.flag("NEGATIVE_DIFF_RESISTANCE", "error", eid, group)
    if scan["bad"]:
        eid = report.evidence("data", group, "原始数据有非有限值或重复电位，暂停拟合")
        report.gap("data_bad", f"{group}.fit", "数据体检未过", "更正原始记录后重算", eid)
        return
    if current is None:
        eid = report.evidence("meta", f"meta.{group}.area_cm2", "无法从电流密度换算总电流")
        report.gap("missing_field", f"{group}.area_cm2", "无法计算 R_est 或载量/ECSA 基准",
                   "提供几何面积后可复算", eid)
    else:
        _ir(group, scan, current, j, m, report)
    _tafel(group, scan, j, m, report)


def _ir(group: str, scan: dict[str, Any], current: np.ndarray, j: np.ndarray | None,
        m: dict[str, Any], report: Report) -> None:
    e = scan["e"]
    if j is None or len(j) < 10 or np.max(np.abs(j)) <= 0:
        eid = report.evidence("window", group, "高电流窗口不足 10 点或 j 不可得")
        report.gap("data_bad", f"{group}.r_est", "线性段不足", "扩展高电流采样", eid)
        return
    mask = np.abs(j) >= 0.8 * np.max(np.abs(j))
    indices = np.flatnonzero(mask)
    if len(indices) < 10:
        eid = report.evidence("window", group, f"高电流窗口仅 {len(indices)} 点")
        report.gap("data_bad", f"{group}.r_est", "线性段不足", "扩展高电流采样", eid)
        return
    fitted = _fit(current[mask], e[mask])
    if fitted is None or fitted[2] < 0.98:
        eid = report.evidence("window", group, "高电流最小二乘 R² < 0.98")
        report.gap("data_bad", f"{group}.r_est", "线性段不足", "复查高电流数据", eid)
        return
    slope, _, r2 = fitted
    report.data["ir"][group] = {"r_est_ohm": abs(slope), "r2": r2, "points": len(indices)}
    rs = _number(m["rs_ohm"])
    if rs is not None and rs > 0 and abs(slope) > 2 * rs:
        eid = report.evidence("window", f"{group}.csv:{indices[0]+2}-{indices[-1]+2}",
                              f"R_est={abs(slope):.6g} Ω; Rs={rs:.6g} Ω; R²={r2:.5f}")
        report.flag("COMPENSATION_LOW", "error", eid, group)


def _tafel(group: str, scan: dict[str, Any], j: np.ndarray | None,
           m: dict[str, Any], report: Report) -> None:
    if scan["valid"] < 50 or j is None:
        return
    e = scan["e"]
    blank = m["blank_csv"]
    if blank is not None:
        # Blank subtraction is supported only for exactly aligned acquisition grids.
        try:
            with Path(blank).open("r", encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            be = np.asarray([float(r["potential_v"]) for r in rows])
            bj = np.asarray([float(r["current_density_ma_cm2"]) for r in rows])
            if len(be) != len(e) or not np.array_equal(be, e) or not np.all(np.isfinite(bj)):
                raise ValueError("空白扫描电位网格不一致")
            j = j - bj
        except (OSError, ValueError, KeyError, UnicodeError) as exc:
            eid = report.evidence("blank", str(blank), str(exc))
            report.flag("BLANK_UNUSABLE", "error", eid, group)
            report.gap("data_bad", f"{group}.blank_csv", "空白扫描不可用", "提供同网格空白扫描", eid)
            return
    else:
        if np.any(np.abs(j) < 1):
            eid = report.evidence("window", group, "<1 mA/cm² 且未给空白扫描")
            report.flag("low_current_unverified", "warn", eid, group)
            report.gap("better_control", f"{group}.blank_csv", "低电流段未经背景校正",
                       "补空白扫描", eid)
    mask = np.isfinite(j) & (np.abs(j) >= 1)
    if np.count_nonzero(mask) < 8:
        return
    logj = np.log10(np.abs(j[mask]))
    potentials = e[mask]
    if float(np.ptp(logj)) < TAFEL_MIN_DECADES:
        eid = report.evidence("window", group, f"可拟合域跨幅 <{TAFEL_MIN_DECADES} decade")
        report.gap("data_bad", f"{group}.tafel_span", "Tafel 跨幅不足", "扩展有效电流范围", eid)
        return
    candidates = []
    start = float(np.min(logj))
    stop = float(np.max(logj)) - 1.0
    while start <= stop + 1e-9:
        indices = np.flatnonzero((logj >= start - 1e-10) & (logj <= start + 1 + 1e-10))
        if len(indices) >= 8:
            fit = _fit(logj[indices], potentials[indices])
            if fit is not None:
                candidates.append((fit[2], float(np.max(potentials[indices])), start,
                                   indices, fit[0] * 1000))
        start = round(start + 0.1, 10)
    report.data["tafel"]["candidates"] += len(candidates)
    if not candidates:
        eid = report.evidence("window", group, "无 ≥8 点的 1.0 decade 窗口")
        report.gap("data_bad", f"{group}.tafel_window", "无有效 Tafel 窗口", "增加电流采样", eid)
        return
    best_r2 = max(candidate[0] for candidate in candidates)
    candidates = [candidate for candidate in candidates if candidate[0] >= TAFEL_MIN_R2]
    if not candidates:
        eid = report.evidence("window", group, f"所有候选窗最高 R²={best_r2:.5f} < {TAFEL_MIN_R2}")
        report.gap("data_bad", f"{group}.tafel_window", f"无窗口达标（R²<{TAFEL_MIN_R2}）",
                   "复查原始数据或扩大有效扫描范围", eid)
        return
    candidates.sort(key=lambda c: (-c[0], -c[1], c[2]))
    r2, _, start, indices, slope = candidates[0]
    count = max(1, math.ceil(len(indices) * 0.15))
    left = _fit(logj[indices[count:]], potentials[indices[count:]])
    right = _fit(logj[indices[:-count]], potentials[indices[:-count]])
    stable = bool(left and right and abs(left[0] * 1000 - slope) < TAFEL_STABILITY_DELTA_B_MV
                  and abs(right[0] * 1000 - slope) < TAFEL_STABILITY_DELTA_B_MV)
    window = [float(np.min(potentials[indices])), float(np.max(potentials[indices]))]
    eid = report.evidence("window", group, f"log10|j|={start:.3f}..{start+1:.3f}; n={len(indices)}; R²={r2:.5f}")
    entry = {"b": slope if stable else None, "r2": r2, "window": window,
             "points": len(indices), "stable": stable, "segments": None,
             "evidence_id": eid}
    if not stable:
        report.flag("WINDOW_SENSITIVE", "error", eid, group)
    # Check all candidate windows, not only the best-fitting one.
    by_start = sorted(candidates, key=lambda c: c[2])
    if len(by_start) >= 5:
        pairs = [(x, y) for x in by_start for y in by_start
                 if 0 < y[2] - x[2] <= 1.0 and TAFEL_MIN_DECADES <= y[2] - x[2] + 1.0 <= 2.0]
        drift = [(abs(y[4] - x[4]) / (y[2] - x[2]), x, y) for x, y in pairs]
        if drift and max(drift, key=lambda t: t[0])[0] > TAFEL_MULTI_SLOPE_DRIFT_MV:
            _, one, two = max(drift, key=lambda t: t[0])
            entry["b"] = None
            entry["segments"] = [
                {"b": c[4], "window": [float(np.min(potentials[c[3]])),
                                        float(np.max(potentials[c[3]]))],
                 "points": len(c[3]), "r2": c[0], "evidence_id": eid}
                for c in (one, two)
            ]
            report.flag("MULTI_SLOPE", "error", eid, group)
    report.data["tafel"][group] = entry


def _matrix(scans: dict[str, dict[str, Any]], m: dict[str, dict[str, Any]], report: Report) -> None:
    d = report.data["reversal"]
    if not report.data["comparable"] or any(scans[k]["valid"] < 2 or scans[k]["bad"] for k in ("a", "b")):
        return
    if any(f["code"] == "ref_offset" for f in report.data["flags"]):
        eid = report.evidence("conversion", "meta.*.reference_electrode", "参比偏移只允许比较斜率")
        report.gap("incomparable", "absolute_current_ranking", "参比偏移 5–20 mV",
                   "校准参比后才能比较同电位电流排序", eid)
        return
    potentials = {}
    densities = {}
    for k in ("a", "b"):
        _, j = _current(scans[k], m[k])
        if j is None or len(np.unique(scans[k]["e"])) < 2:
            return
        off = _ref_offset(m[k])
        if off is None:
            return
        order = np.argsort(scans[k]["e"] + off)
        potentials[k] = (scans[k]["e"] + off)[order]
        densities[k] = np.abs(j[order])
    lo = max(potentials[k][0] for k in ("a", "b"))
    hi = min(potentials[k][-1] for k in ("a", "b"))
    if hi <= lo:
        eid = report.evidence("overlap", "a.csv,b.csv", "无共同 RHE 电位区间")
        report.gap("data_bad", "common_potential", "无共同电位区间", "补充重叠电位扫描", eid)
        return
    grid = np.linspace(lo + (hi-lo)*0.1, hi - (hi-lo)*0.1, 21)
    values = {k: np.interp(grid, potentials[k], densities[k]) for k in ("a", "b")}
    factors = {
        "geometric": {k: 1.0 for k in ("a", "b")},
        "loading": {k: _number(m[k]["loading_mg_cm2"]) for k in ("a", "b")},
        "ecsa": {k: None for k in ("a", "b")},
    }
    for k in ("a", "b"):
        area, ecsa = _number(m[k]["area_cm2"]), _ecsa(m[k])
        factors["ecsa"][k] = ecsa / area if area and ecsa and area > 0 else None
    method_unknown = any(m[k]["ecsa_method"] is None for k in ("a", "b"))
    mismatch = m["a"]["ecsa_method"] != m["b"]["ecsa_method"] and all(
        m[k]["ecsa_method"] is not None for k in ("a", "b"))
    if mismatch:
        eid = report.evidence("meta", "meta.*.ecsa_method", "两组 ECSA 方法不同")
        report.flag("ECSA_METHOD_MISMATCH", "error", eid)
    for basis in ("geometric", "loading", "ecsa"):
        fa, fb = factors[basis]["a"], factors[basis]["b"]
        if fa is None or fb is None or fa <= 0 or fb <= 0 or (basis == "ecsa" and (mismatch or method_unknown)):
            eid = report.evidence("normalization", f"meta.*.{basis}", "归一化参数缺失或不可比")
            report.gap("missing_field", basis, "不能计算此基准排序",
                       "提供同法测得的面积、载量或 ECSA", eid)
            continue
        difference = values["a"] / fa - values["b"] / fb
        if np.all(difference > 0):
            d["basis"][basis] = "A>B"
        elif np.all(difference < 0):
            d["basis"][basis] = "B>A"
        else:
            d["basis"][basis] = None
            eid = report.evidence("normalization", basis, "排序在共同电位区间内变化")
            report.gap("data_bad", f"{basis}.ranking", "排序不稳定",
                       "缩小比较区间并说明依据", eid)
    for basis in ("ecsa", "loading", "geometric"):
        if d["basis"][basis] is not None:
            d["recommended_basis"] = basis
            break
    orders = {v for v in d["basis"].values() if v is not None}
    if len(orders) > 1 and not mismatch:
        unc = {k: _number(m[k]["ecsa_uncertainty_pct"]) for k in ("a", "b")}
        if any(v is None for v in unc.values()):
            eid = report.evidence("meta", "meta.*.ecsa_uncertainty_pct", "ECSA 不确定度缺失")
            report.gap("missing_field", "ecsa_uncertainty_pct", "反转无法报告完整不确定度",
                       "补充 ECSA 测量不确定度", eid)
            return
        d["code"] = "APPARENT_REVERSAL"
        all_j = np.concatenate([values[k] for k in ("a", "b")])
        d["range"] = [float(np.min(all_j)), float(np.max(all_j))]
        d["ecsa_uncertainty_pct"] = unc if d["basis"]["ecsa"] is not None else None
        eid = report.evidence("normalization", "a.csv,b.csv",
                              f"共同 RHE 电位 {lo:.6g}..{hi:.6g} V；21 个插值点；三基准排序")
        d["evidence_id"] = eid
        report.flag("APPARENT_REVERSAL", "error", eid)


def _mechanism(m: dict[str, dict[str, Any]], report: Report) -> None:
    a, b = (report.data["tafel"][k] for k in ("a", "b"))
    diff = abs(a["b"] - b["b"]) if a["b"] is not None and b["b"] is not None else None
    result = report.data["mechanism"]
    result["slope_difference_mv_dec"] = diff
    rs_a, rs_b = (_number(m[k]["rs_ohm"]) for k in ("a", "b"))
    ir_ok = (m["a"]["ir_corrected"] is True and m["b"]["ir_corrected"] is True) or (
        rs_a is not None and rs_b is not None and min(rs_a, rs_b) > 0
        and abs(rs_a-rs_b)/min(rs_a, rs_b) < 0.2)
    control = all(m[k]["cross_condition_control_reproduced"] is True for k in ("a", "b"))
    eligible = (report.data["comparable"] and ir_ok and a["stable"] is True and b["stable"] is True
                and diff is not None and diff >= MECH_MIN_SLOPE_DIFF_MV and control)
    eid = report.evidence("mechanism", "a.csv,b.csv", "C6 五项触发条件逐项复核")
    result["evidence_id"] = eid
    if eligible:
        result["hint"] = "斜率差提示需用独立对照区分可能原因"
        result["hypotheses"] = [
            {"hypothesis": "传质影响", "experiment": "改变转速", "expected": "斜率差随转速改变"},
            {"hypothesis": "质子参与步骤", "experiment": "改变 pH 或做同位素对照", "expected": "斜率差呈 pH 或同位素依赖"},
            {"hypothesis": "面积效应", "experiment": "比较 ECSA 与载量归一", "expected": "差异在归一化后缩小或消失"},
        ]
    else:
        value = "未知" if diff is None else f"{diff:.3f}"
        result["hint"] = f"斜率差 {value} mV/dec（条件不足，不作机制解释）"


def diagnose(a: Path, b: Path, meta_path: Path) -> tuple[dict[str, Any], bool]:
    report = Report(a, b, meta_path)
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("meta 顶层必须是对象")
    except (OSError, ValueError, UnicodeError) as exc:
        raw = {}
        eid = report.evidence("meta", meta_path.name, str(exc))
        report.flag("META_READ_ERROR", "error", eid)
        report.gap("block", "meta.json", "元数据不可读", "提供有效 JSON 对象", eid)
        report.data["errors"].append(str(exc))
    m = _meta(raw, report)
    scans = {"a": _load_csv(a, "a", report), "b": _load_csv(b, "b", report)}
    empty = any(scans[k]["rows"] == 0 for k in ("a", "b"))
    _compare_meta(m, report)
    if not report.data["comparable"]:
        # C1 failure permits only single-group C2/C3/C4 checks.
        for k in ("a", "b"):
            _self_checks(k, scans[k], m[k], report)
    else:
        for k in ("a", "b"):
            _self_checks(k, scans[k], m[k], report)
        _matrix(scans, m, report)
        _mechanism(m, report)
    return report.finish(empty), empty


def _markdown(d: dict[str, Any]) -> str:
    lines = ["# LSV 诊断报告", "", f"- verdict: `{d['verdict']}`",
             f"- comparable: `{str(d['comparable']).lower()}`", "",
             "## 可比性", ""]
    lines.extend(f"- {r['field']}: {r['rule']} (证据 {r['evidence_id']})" for r in d["reasons"])
    lines.extend(["", "## Flags", ""])
    lines.extend(f"- {f['id']} {f['code']} [{f['severity']}] (证据 {f['evidence_id']})" for f in d["flags"])
    lines.extend(["", "## Tafel", ""])
    for k in ("a", "b"):
        t = d["tafel"][k]
        lines.append(f"- {k}: b={t['b']} mV/dec; R²={t['r2']}; stable={t['stable']}; evidence={t['evidence_id']}")
    lines.extend(["", "## 三基准排序", ""])
    lines.extend(f"- {k}: {v}" for k, v in d["reversal"]["basis"].items())
    lines.extend(["", "## 缺口", ""])
    lines.extend(f"- {g['code']} / {g['field']}: {g['why']}；{g['answers']} (证据 {g['evidence_id']})" for g in d["gaps"])
    lines.extend(["", "## 机制提示", "", d["mechanism"]["hint"] or "未执行", ""])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare two LSV CSV files")
    for name in ("a", "b", "meta"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path("report.md"))
    parser.add_argument("--json", type=Path, default=Path("report.json"))
    args = parser.parse_args(argv)
    try:
        d, empty = diagnose(args.a, args.b, args.meta)
    except OSError as exc:
        parser.error(str(exc))
    args.out.write_text(_markdown(d), encoding="utf-8")
    args.json.write_text(json.dumps(d, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return 2 if empty else 0


if __name__ == "__main__":
    raise SystemExit(main())
