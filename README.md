# electrochem-verify

> **Tiered Deterministic Physics Verifier, Research Trajectory Harness & Agent Skill for Electrochemistry, Energy Conversion, and Multiphysics Simulation.**
>
> 面向电化学与能源科研（$\text{CO}_2$RR / HER / OER / PEM 制氢 / $\text{CO}_2$-to-SAF / COMSOL 仿真）的**分层快速物理验证器、研究过程轨迹（Research Trajectory）采集沙盒与开源科研 Skill**。

---

## Why This Exists（解决什么核心痛点）

In AI for Science (AI4S) and Recursive Self-Improvement (RSI), **Coding** achieved rapid RL scaling because compilers and unit tests provide millisecond deterministic feedback. **Wet-lab electrochemistry and multiphysics engineering** lack that loop—real experiments take weeks, and general LLMs routinely hallucinate:
- RHE conversion errors (forgetting temperature or pH terms),
- Inverted cathodic/anodic iR compensation signs or $>100\%$ over-compensation,
- Faradaic efficiencies summing to $115\%$+,
- Full-cell voltages below standard thermodynamic reversible limits ($E^\circ_{\text{cell}}$),
- Power-to-SAF / PEM electrolysis claims violating atomic C/H balance or the First Law of Thermodynamics,
- Invalid COMSOL kinetics/boiling/solver parameters before running expensive FEM solves.

`electrochem-verify` bridges two workflows in one lightweight, **zero-dependency Python 3.10+** repository:
1. **For Researchers (Agent Skill)**: Works seamlessly alongside manuscript/figure skills (e.g., `nature-skills`) to audit physical validity *before* writing or plotting.
2. **For AI4S / RLVR Post-Training**: Compresses slow scientific feedback into a **tiered verification funnel** (`L0 Format -> L1 Millisecond Physics & Conservation -> L2 COMSOL MCP Interface`), logs structured **failure-to-fix Research Trajectories (JSONL)**, and exposes a **`verl`-compatible verifiable reward function (`compute_score`)**.

---

## Architecture（分层压缩验证周期架构）

```text
  LLM / Research Agent Proposal (JSON)
                 │
                 ▼
  ┌───────────────────────────────────────────────────────────┐
  │  L0/L1: Millisecond Deterministic Physics & Conservation  │
  │  • verify_echem.py       (RHE, iR, FE, η, EE bounds)      │
  │  • verify_mass_energy.py (PEM H2 & CO2-to-SAF C/H/E floor)│
  └──────────────┬────────────────────────────────────────────┘
                 │  PASS? ──No──▶ Structured BLOCKER Diagnostics
                 ▼ Yes                    │
  ┌───────────────────────────────────────┼───────────────────┐
  │  L2: Multiphysics COMSOL Gate         │ (Self-Correction  │
  │  • L2-A Static Parameter Lint (ms)    │  Loop & RLVR      │
  │  • L2-B Decoupled MCP Client / Mock   │  Reward = 0.0)    │
  └──────────────┬────────────────────────┘                   │
                 ▼                                            ▼
     Verified Metrics + verl `compute_score`     `trajectory_logger.py`
                                                 (JSONL Research Data)
```

---

## Quick Start（10 秒跑通）

Core verifiers and mock evaluation use only the Python 3.10+ standard library (tests run with `unittest` and are also compatible with `pytest`). Live API evaluation additionally requires the optional OpenAI SDK: `python -m pip install --upgrade "openai>=1.0.0"` (or install the project with `pip install -e ".[eval]"`).

### 1. Run Unit Tests
```bash
python -m unittest discover -s tests -v
# or with pytest:
pytest -v
```

### 2. Run CLI Verifiers Directly
*(On Windows PowerShell, prefer piping JSON via stdin or passing `--input file.json` to avoid quote-stripping.)*

```bash
# Audit a CO2RR-to-CO measurement payload (Linux/macOS bash or PowerShell stdin pipe)
echo '{"reaction":"CO","ph":7.0,"reference_electrode":"Ag/AgCl_sat","measured_potential_v":-1.30,"reported_rhe_v":-1.10,"faradaic_efficiencies_pct":{"CO":88.0,"H2":24.0}}' | python skills/electrochem-verify/scripts/verify_echem.py

# Audit a coupled PEM-H2 + CO2-to-SAF plant mass & energy balance
echo '{"process_type":"ptl_saf","saf_output_kg_per_h":100.0,"co2_input_kg_per_h":330.0,"h2_input_kg_per_h":46.0,"total_electrical_power_kw":2800.0}' | python skills/electrochem-verify/scripts/verify_mass_energy.py

# Run L2 COMSOL static lint + deterministic offline mock solver
echo '{"model_type":"pem_cell","temperature_k":333.15,"transfer_coefficient":0.5,"mesh_elements":20000,"relative_tolerance":1e-5,"mesh_independence_checked":true}' | python skills/electrochem-verify/scripts/comsol_mcp_interface.py --mock-solve
```

### 3. Install as an Agent Skill
Follows the standard `skills/<skill-name>/SKILL.md` layout (compatible with Claude Code, Codex, Antigravity, and `npx skills`):
```bash
npx skills add <your-github-username>/electrochem-verify --list
```

---

## Mini-Benchmark Evaluation（12 题单轮裸答 vs 验证器多轮纠错）

### Offline Harness Smoke Test（无 API Key 离线验证管线）
```bash
python eval/run_mini_eval.py --mode mock --output examples/mock_eval_report.json --trajectory examples/sample_trajectory.jsonl
```

### Live LLM Evaluation（兼容豆包火山方舟 / OpenAI 兼容 API）
Configure credentials via environment variables (never hardcode keys):
```powershell
# Install the SDK once if it is not already installed.
python -m pip install --upgrade "openai>=1.0.0"

# PowerShell example (Doubao / Volcengine Ark OpenAI-compatible endpoint)
$env:OPENAI_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
$env:OPENAI_API_KEY  = "<your-api-key>"
$env:EVAL_MODEL      = "<your-endpoint-or-model-id>"

python eval/run_mini_eval.py `
  --mode openai `
  --max-turns 3 `
  --output examples/live_eval_report.json `
  --trajectory examples/live_trajectories.jsonl
```

> **Note on Results**: Replace the placeholder row below **only with your real measured runs** (include model version and evaluation date).

| Model | Mode | Benchmark | Pass@1 (首轮回答) | Final Pass (<=3 Turns + Verifier) | Self-Corrected | Eval Date |
|---|---|---|---:|---:|---:|---|
| `mock-agent-v1` (harness smoke test) | `--mode mock` | `mini_bench_12.jsonl` (12 tasks) | 0 / 12 (0.0%) | 12 / 12 (100.0%) | 12 | 2026-12-08 |
| `deepseek-v4-1-flash-261017` (Volcengine Ark OpenAI-compatible endpoint) | `--mode openai` | `mini_bench_12.jsonl` (12 tasks) | 10 / 12 (83.33%) | 12 / 12 (100.0%) | 2 | 2026-12-09 |

> The live run was evaluated at `2026-12-09T03:42:53.705035Z` (China Standard Time: 2026-12-09 11:42:53). Pass@1 means the first model response, before receiving verifier feedback, was checked by the deterministic verifier; it does **not** mean the verifier was removed from scoring. Two tasks initially failed and passed after one verifier-guided revision each: `echem-05` corrected an unsupported reference-electrode label (`Ag/AgCl(sat. KCl)` → `Ag/AgCl_sat`), and `saf-10` added the required top-level `saf_output_kg_per_h` field. The local artifacts are `examples/live_eval_report.json` and `examples/live_trajectories.jsonl`.
>
> This is one run of 12 authored benchmark tasks against one model/endpoint. “Final pass” means the payload satisfied the checks currently encoded by this verifier; it does not establish experimental validity, scientific novelty, general model capability, or performance on an independent test set. The mock row is a pipeline smoke test, not a model capability score.

---

## `verl` RLVR Integration Example

```python
from verl_reward_adapter import compute_score

result = compute_score(
    data_source="electrochem_co2rr",
    solution_str='```json\n{"reaction": "CO", "faradaic_efficiencies_pct": {"CO": 82, "H2": 16}}\n```',
    extra_info={"domain": "electrochemistry"},
)
# -> {"score": 1.0, "passed": True, "reason": "PASS", "diagnostics": {...}}
```

---

## Explicit Scope & Limitations（诚实边界）

1. **L1 Checks Are Necessary, Not Sufficient**: Passing thermodynamic, Nernst, and stoichiometric checks eliminates impossible claims and LLM hallucinations, but **does not replace wet-lab characterization or full 3D FEM validation**.
2. **Ambient Standard-State Defaults**: Default $E^\circ$ and reference electrode potentials correspond to $298.15\ \text{K}$ standard aqueous conventions; non-ambient high-pressure/non-aqueous systems trigger warnings for explicit activity and reference-drift correction.
3. **Decoupled COMSOL L2 Mock**: `MockComsolMCPClient` uses a simplified Butler-Volmer + ohmic surrogate explicitly tagged `"is_mock": true` for license-free reproducibility. Production high-fidelity solves require binding a local COMSOL MCP Server implementing `ComsolMCPClient`.

## License

MIT License — see [LICENSE](LICENSE).
