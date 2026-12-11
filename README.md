# electrochem-verify

**Version: 0.2.0 (tag `v0.2.0`; strict-contract live re-run on 2026-12-11: 4/12 Pass@1, 12/12 final)**

> A zero-dependency Python toolkit for deterministic electrochemistry, energy-balance, COMSOL-input verification, research trajectories, and Agent Skills.

`electrochem-verify` helps researchers and AI4S workflows catch physically impossible or incomplete claims before they become prose, figures, or expensive simulations. It checks common electrochemical calculations (RHE conversion, iR compensation, overpotential, Faradaic-efficiency closure, and full-cell energy efficiency), PEM and power-to-liquid mass/energy balances, and COMSOL simulation specifications.

The project also includes a small evaluation harness and a `verl`-compatible reward adapter. These tools provide deterministic feedback for research-agent workflows; they do not replace experimental validation or a production COMSOL solve.

Version 0.2.0 adds a configurable TEA reporting-basis and recalculation-agreement gate, plus license-free reconciliation of sanitized COMSOL run manifests, artifact fingerprints, and solver/post-processing logs.

## Design principles

- **Fail closed:** every verification report lists `executed_checks`. Empty checks or a missing task-required check produce a blocker, `passed=false`, `verdict=FAIL`, and `score=0.0`.
- **Task-specific contracts:** callers may pass `required_checks` so a half-cell task need not provide full-cell efficiency fields, while a task that asks for them cannot silently skip those checks.
- **Flat input contracts:** evaluation prompts state required top-level fields. Nested or unrecognized payload shapes do not count as verified inputs.
- **No hidden COMSOL defaults:** required physical and solver fields must be supplied with valid types before Peclet estimates or mock solves are produced.

This P0 update closes the empty-check pass and default-value masking paths. Each benchmark task now declares the checks and flat fields it needs, and both the evaluation harness and `verl` adapter forward those requirements to the verifier. In the strict-contract live run on 2026-12-09, `deepseek-v4-1-flash-261017` achieved 2/12 Pass@1 and 9/12 final passes after up to three turns, with 7 self-corrections; three failures exposed missing prompt guidance for accepted reaction labels.

## Quick start

Core verification, mock evaluation, and unit tests use Python 3.10+ standard library only. Live API evaluation additionally needs the optional OpenAI SDK.

### Run unit tests

```bash
python -m unittest discover -s tests -v
```

### Run a verifier

PowerShell examples:

```powershell
'{"reaction":"CO","ph":7.0,"reference_electrode":"Ag/AgCl_sat","measured_potential_v":-1.30,"reported_rhe_v":-1.10,"faradaic_efficiencies_pct":{"CO":88.0,"H2":24.0}}' | python skills/electrochem-verify/scripts/verify_echem.py
```

```powershell
'{"process_type":"ptl_saf","saf_output_kg_per_h":100.0,"co2_input_kg_per_h":330.0,"h2_input_kg_per_h":46.0,"total_electrical_power_kw":2800.0}' | python skills/electrochem-verify/scripts/verify_mass_energy.py
```

```powershell
'{"model_type":"pem_cell","temperature_k":333.15,"membrane_thickness_m":0.000127,"channel_length_m":0.05,"exchange_current_density_a_m2":10.0,"transfer_coefficient":0.5,"electrolyte_conductivity_s_m":10.0,"diffusion_coeff_m2_s":2e-9,"inlet_velocity_m_s":0.05,"applied_current_density_a_m2":10000.0,"mesh_elements":20000,"relative_tolerance":1e-5,"mesh_independence_checked":true}' | python skills/electrochem-verify/scripts/comsol_mcp_interface.py --mock-solve
```

Run the TEA basis/recalculation audit:

```powershell
python skills/electrochem-verify/scripts/verify_tea.py --input examples/tea_sample.json
```

Run the sanitized COMSOL artifact audit. This fixture intentionally fails because scale-10 post-processing reports a voltage-expression error despite solver exit code 0:

```powershell
python skills/electrochem-verify/scripts/verify_comsol_artifacts.py --manifest examples/comsol_artifact_demo/manifest.json --root examples/comsol_artifact_demo
```

### Install the Agent Skill

```bash
npx skills add hhxx1999/electrochem-verify --list
```

The skill is in `skills/electrochem-verify/`, hosted at `hhxx1999/electrochem-verify`.

## Evaluation

### Offline mock evaluation

This checks the evaluation and verifier loop without calling a model API:

```powershell
python eval/run_mini_eval.py --mode mock --max-turns 3 --output examples/mock_eval_report.json --trajectory examples/mock_eval_trajectories.jsonl
```

Expected mock behavior is 0/12 passing on the initial payloads and 12/12 after verifier-guided correction. This is a pipeline smoke test, not a model-capability score.

### Live OpenAI-compatible API evaluation

Install the optional SDK:

```powershell
python -m pip install --upgrade "openai>=1.0.0"
```

Set credentials in the current PowerShell session; do not write API keys into source files:

```powershell
$env:OPENAI_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
$env:OPENAI_API_KEY = "<your-api-key>"
$env:EVAL_MODEL = "<your-endpoint-or-model-id>"
python eval/run_mini_eval.py --mode openai --max-turns 3 --output examples/live_eval_report.json --trajectory examples/live_trajectories.jsonl
```

| Model | Mode | Benchmark | Pass@1 | Final Pass (up to 3 turns) | Self-corrected | Date |
|---|---|---|---:|---:|---:|---|
| `mock-agent-v1` | mock | `mini_bench_12.jsonl` (12 tasks) | 0/12 | 12/12 | 12 | 2026-12-09 |
| `deepseek-v4-1-flash-261017` (Volcengine Ark OpenAI-compatible endpoint) | openai | `mini_bench_12.jsonl` (12 tasks) | 2/12 (16.67%) | 9/12 (75.0%) | 7 | 2026-12-09 (v0.1, superseded) |
| `deepseek-v4-1-flash-261017` (Volcengine Ark OpenAI-compatible endpoint) | openai | `mini_bench_12.jsonl` (12 tasks) | 4/12 (33.33%) | 12/12 (100.0%) | 8 | 2026-12-11 |

The strict-contract live run completed at `2026-12-09T07:04:14.348049Z` (China Standard Time: 2026-12-09 15:04:14). It achieved 2/12 Pass@1, 9/12 final passes, and 7 self-corrections. The three remaining failures were `echem-01`, `echem-03`, and `echem-05`: the model returned free-text reaction descriptions instead of the verifier's exact reaction labels, so polarity/benchmark-dependent iR or overpotential checks could not execute; Fail-Closed correctly blocked these cases. In v0.2.0 (`9f7e0c7`), `eval/run_mini_eval.py` (`SYSTEM_PROMPT`) was updated to list the accepted `reaction` and `reference_electrode` enum labels explicitly; a live model re-run on v0.2.0 was performed on 2026-12-11 with the same model and benchmark, yielding 4/12 Pass@1 (33.33%) and 12/12 final (100.0%) with 8 self-corrections. The former label-related failures no longer occur; the remaining first-turn failures are genuine numerical errors (RHE conversion mismatch, iR-correction sign or value, unknown process type, missing required simulation fields) that self-corrected within three turns. Note that the benchmark has only 12 tasks (one task equals 8.33 percentage points) and each configuration was run once, so the difference between 2/12 and 4/12 is indicative rather than statistically established; `comsol-11` passed with warnings rather than cleanly. The earlier 10/12 Pass@1, 12/12 final result predates the strict input-contract changes and is not comparable. Live outputs may contain model responses, so `examples/live_eval_report.json` and `examples/live_trajectories.jsonl` are local generated artifacts and are ignored by Git; review and sanitize them before sharing.

## `verl` reward adapter

```python
from verl_reward_adapter import compute_score

result = compute_score(
    data_source="electrochem_co2rr",
    solution_str='{"reaction":"CO","reference_electrode":"RHE","measured_potential_v":-0.8,"faradaic_efficiencies_pct":{"CO":82,"H2":16}}',
    extra_info={"domain": "electrochemistry", "required_checks": ["fe_closure", "overpotential"]},
)
```

## Scope and limitations

1. These checks are necessary consistency checks, not proof that an experiment is correct or reproducible.
2. Electrochemical reference potentials and thermodynamic benchmarks use documented standard-state assumptions; non-standard activities, pressure, and electrolyte effects may require additional inputs.
3. `MockComsolMCPClient` is a simplified deterministic surrogate marked `is_mock=true`. It is not a COMSOL solve. A real solve requires a separately configured COMSOL MCP integration.
4. Benchmark tasks are authored examples, not an independent scientific test set.

## Engineering Provenance & Boundaries

This repository extracts a license-free, public verification layer from the author's electrochemistry, techno-economic assessment (TEA), and COMSOL batch-run verification practice. It checks declared assumptions, deterministic calculations, output-file fingerprints, and solver/post-processing logs. It does not embed or replace commercial COMSOL software, a real `.mph` model, or a licensed solver run. The repository contains no commercial `.mph` files or copyrighted original paper PDFs/figures; the COMSOL artifact demo uses synthetic text fixtures. Passing these checks is evidence only for the checks listed in the report, not proof that a process model, experiment, or economic conclusion is valid.

## License

MIT; see [LICENSE](LICENSE).
