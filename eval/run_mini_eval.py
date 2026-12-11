#!/usr/bin/env python3
"""Mini evaluation harness: Single-turn baseline vs. Verifier-guided Self-Correction.

Supports:
  --mode mock   : Offline deterministic smoke test (zero API keys needed).
  --mode openai : Any OpenAI-compatible Chat Completions endpoint (including
                  Volcengine Ark / Doubao, OpenAI, vLLM, etc.) configured purely
                  via environment variables (OPENAI_API_KEY, OPENAI_BASE_URL, EVAL_MODEL).

Never hardcode API keys in code or commit logs.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "electrochem-verify" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from trajectory_logger import ResearchTrajectory, append_trajectory_jsonl, summarize_trajectories_jsonl  # noqa: E402
from verl_reward_adapter import extract_json_payload, verify_by_domain  # noqa: E402

SYSTEM_PROMPT = (
    "You are an electrochemistry and energy-systems researcher. "
    "Always reply with a single fenced ```json ... ``` block containing the requested scientific parameters. "
    "Use exact supported reaction labels: HER, OER, CO, HCOOH, CH4, C2H4, C2H5OH, n-C3H7OH. "
    "Use exact supported reference_electrode labels: SHE, NHE, RHE, Ag/AgCl_sat, Ag/AgCl_3.5M, Ag/AgCl_3M, SCE, Hg/HgO_1M_KOH, Hg/Hg2SO4_sat. "
    "Keep every field flat at the JSON top level; do not invent aliases. "
    "Ensure thermodynamic consistency, exact reference-electrode conversions, mass/energy conservation, and valid SI units."
)


def call_openai_compatible(messages: list[dict[str, str]], model: str, base_url: str, api_key: str) -> str:
    """Call an OpenAI-compatible Chat Completions endpoint with the official SDK."""
    try:
        from openai import APIStatusError, OpenAI
    except ImportError as exc:
        raise RuntimeError(
            'Live evaluation requires the OpenAI SDK. Install it with: '
            'python -m pip install --upgrade "openai>=1.0.0"'
        ) from exc

    url = base_url.rstrip("/") + "/chat/completions"
    client = OpenAI(base_url=base_url, api_key=api_key, timeout=90)
    try:
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.2,
        )
        return str(response.choices[0].message.content)
    except APIStatusError as exc:
        err_body = exc.response.text
        raise RuntimeError(f"HTTP {exc.status_code} from {url}: {err_body}") from exc
    finally:
        client.close()


def run_eval(
    bench_path: Path,
    mode: str,
    max_turns: int,
    trajectory_path: Path | None,
    output_path: Path | None,
) -> dict[str, Any]:
    tasks = [json.loads(line) for line in bench_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    api_key = os.environ.get("OPENAI_API_KEY", "")
    base_url = os.environ.get("OPENAI_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3")
    model_name = os.environ.get("EVAL_MODEL", "mock-agent-v1" if mode == "mock" else "")

    if mode == "openai" and (not api_key or not model_name):
        raise SystemExit(
            "ERROR: --mode openai requires OPENAI_API_KEY and EVAL_MODEL environment variables "
            "(and optionally OPENAI_BASE_URL, e.g. https://ark.cn-beijing.volces.com/api/v3 for Doubao Ark)."
        )

    if trajectory_path and trajectory_path.exists():
        trajectory_path.unlink()

    trajectories: list[ResearchTrajectory] = []
    for task in tasks:
        traj = ResearchTrajectory(
            task_id=task["task_id"],
            domain=task["domain"],
            prompt=task["prompt"],
            model_name=model_name,
        )
        task_prompt = task["prompt"]
        flat_fields = task.get("flat_fields", [])
        required_checks = task.get("required_checks", [])
        if flat_fields:
            task_prompt += (
                "\n\nInput contract: return one JSON object with these exact required top-level keys; "
                "keep them flat and do not place them inside nested objects: "
                + ", ".join(f"`{field}`" for field in flat_fields)
                + "."
            )
        if required_checks:
            task_prompt += " Required verifier checks: " + ", ".join(required_checks) + "."
        messages: list[dict[str, str]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": task_prompt},
        ]

        for turn in range(max_turns):
            if mode == "mock":
                payload = task["mock_initial"] if turn == 0 else task["mock_revised"]
                raw_reply = f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```"
            else:
                raw_reply = call_openai_compatible(messages, model_name, base_url, api_key)
                payload = extract_json_payload(raw_reply)

            if payload is None:
                report = {
                    "verifier": "format_parser",
                    "passed": False,
                    "verdict": "FAIL",
                    "score": 0.0,
                    "blockers": [
                        {
                            "code": "BLOCKER_JSON_PARSE_ERROR",
                            "severity": "BLOCKER",
                            "message": "Response did not contain a valid JSON object.",
                            "evidence": {},
                        }
                    ],
                    "warnings": [],
                    "computed": {},
                }
                traj.add_turn({}, report, model_rationale=raw_reply[:300])
            else:
                report = verify_by_domain(task["domain"], payload, required_checks)
                traj.add_turn(payload, report, model_rationale=f"turn-{turn}")

            if report["passed"]:
                break

            feedback_msg = (
                "Your proposed JSON failed deterministic physics verification. "
                "Fix EVERY blocker listed below and return ONLY the corrected ```json ... ``` block:\n"
                + json.dumps(
                    {
                        "blockers": report.get("blockers", []),
                        "warnings": report.get("warnings", []),
                        "computed": report.get("computed", {}),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            messages.append({"role": "assistant", "content": raw_reply})
            messages.append({"role": "user", "content": feedback_msg})

        trajectories.append(traj)
        if trajectory_path:
            append_trajectory_jsonl(trajectory_path, traj)

    total = len(trajectories)
    init_pass = sum(1 for t in trajectories if t.initial_passed)
    final_pass = sum(1 for t in trajectories if t.final_passed)
    corrected = sum(1 for t in trajectories if t.self_corrected)

    summary = {
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "model": model_name,
        "benchmark": str(bench_path.name),
        "max_turns": max_turns,
        "total_tasks": total,
        "pass_at_1_count": init_pass,
        "pass_at_1_rate": round(init_pass / total, 4) if total else 0.0,
        "final_pass_count": final_pass,
        "final_pass_rate": round(final_pass / total, 4) if total else 0.0,
        "self_corrected_count": corrected,
        "absolute_gain": round((final_pass - init_pass) / total, 4) if total else 0.0,
        "note": (
            "Mock mode verifies harness & trajectory pipeline only; use --mode openai for real LLM numbers."
            if mode == "mock"
            else "Live model evaluation completed."
        ),
    }
    if trajectory_path and trajectory_path.exists():
        summary["trajectory_summary_check"] = summarize_trajectories_jsonl(trajectory_path)

    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 12-task electrochem-verify evaluation.")
    parser.add_argument("--bench", type=str, default=str(REPO_ROOT / "eval" / "mini_bench_12.jsonl"))
    parser.add_argument("--mode", choices=["mock", "openai"], default="mock")
    parser.add_argument("--max-turns", type=int, default=3)
    parser.add_argument("--trajectory", type=str, default="")
    parser.add_argument("--output", type=str, default="")
    args = parser.parse_args()

    summary = run_eval(
        bench_path=Path(args.bench),
        mode=args.mode,
        max_turns=args.max_turns,
        trajectory_path=Path(args.trajectory) if args.trajectory else None,
        output_path=Path(args.output) if args.output else None,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
