# COMSOL Multiphysics Simulation Audit Protocol (L2 Verifier)

> Purpose: Provide a license-free static parameter audit and standardized MCP tool interface contract before launching expensive COMSOL multiphysics solves inside an AI4S / RSI feedback loop.

## 1. Why L2 Needs a Static Pre-Check Before Solving

Running a full 3D electrochemical + mass-transport + fluid-flow COMSOL simulation can take minutes to hours. Feeding hallucinated parameters directly into a solver wastes compute and causes opaque convergence crashes. Therefore, L2 operates as a **two-stage gate**:

1. **Stage L2-A (Static Parameter Lint, millisecond)**: Check physical bounds, unit consistency, boundary completeness, Peclet/Damkohler stability risks, and mesh-independence metadata.
2. **Stage L2-B (MCP Solver Execution / Mock Bridge)**: Dispatch validated JSON parameter payloads to a COMSOL MCP Server (or deterministic Mock Adapter in CI/offline environments) and return compact residuals + conservation metrics to the LLM/RL loop.

## 2. Mandatory Parameter & Boundary Checklist

| Check Category | Hard Blocker Conditions | Warning Conditions |
|---|---|---|
| **Geometry & Scale** | Any non-positive dimension (`<= 0`), or channel/membrane thickness outside physical regime (e.g., PEM thickness `< 1e-6 m` or `> 1e-2 m` without justification). | Missing explicit SI units (`m`, `K`, `Pa`, `A/m^2`, `mol/m^3`). |
| **Electrochemistry Kinetics** | Exchange current density $j_0 \le 0$; transfer coefficient $\alpha \notin (0, 1)$; temperature $T \le 0\ \text{K}$ or aqueous $T > 373.15\ \text{K}$ at 1 atm without pressurization flag. | Missing Butler-Volmer symmetry check or missing reference concentration. |
| **Transport & Conservation** | Diffusion coefficient $D \le 0$; electrolyte conductivity $\sigma \le 0$; inlet flow rate or pressure drop undefined in flow-cell models. | High cell Peclet number ($Pe > 100$) without stabilization note. |
| **Solver & Mesh Quality** | Relative tolerance `<= 0` or `> 1e-2`; `mesh_elements <= 0`. | Missing mesh-independence study (`mesh_independence_checked: false`); relative tolerance `> 1e-4` for coupled reactive transport. |

## 3. Standardized MCP Tool Contract (Decoupled from Commercial License)

To keep the repository reproducible without a local COMSOL license, `scripts/comsol_mcp_interface.py` defines:
- `ComsolSimulationSpec`: typed input schema (geometry, physics, boundary conditions, mesh, solver settings).
- `lint_simulation_spec(spec)`: pure-Python L2-A static validator.
- `ComsolMCPClient` (Protocol) & `MockComsolMCPClient`: deterministic surrogate solver returning residual, mass-balance error, polarization voltage, and structured solver diagnostics for multi-turn agent self-correction.
