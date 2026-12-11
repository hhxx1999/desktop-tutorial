# TEA Reporting Basis and Recalculation Audit

This reference defines the minimum metadata and a project-configurable reporting gate. It does **not** define universal TEA assumptions or establish economic feasibility.

## Minimum reporting basis

Every audited result must identify:

1. `reference_year`: currency/cost basis year (integer year).
2. `electricity_price_usd_per_kwh`: stated electricity price and unit.
3. `plant_scale`: scale value and basis (for example, kg product/h); provide a positive number or a descriptive non-empty value only when the project contract separately defines its numeric basis.
4. `system_boundary`: included process blocks and exclusions.
5. `capex_basis`: cost-estimation basis, currency/year, and included equipment scope.
6. At least one of `lifetime_years` or `discount_rate`.

The audit reports missing basis fields as `BLOCKER_TEA_MISSING_BASIS`. It does not infer prices, scale, boundary, or finance assumptions.

## Recalculation agreement gate

Inputs are `reported_value` and `recalculated_value` in the same declared metric/unit. Relative error is `abs(reported - recalculated) / abs(recalculated) * 100`. When the recalculated value is zero, two zero values have zero error; otherwise the error is unbounded and blocked.

- `<= 2%`: point reporting is allowed by this configured gate.
- `> 2%` and `<= 5%`: only interval reporting is allowed, and `reported_interval` (`lower`, `upper`) must cover both values. The verifier emits `WARN_TEA_RECALCULATION_DIVERGENCE`.
- `> 5%`: `BLOCKER_TEA_RECALCULATION_DIVERGENCE`; a point value cannot be delivered.

These thresholds are a conservative project policy, not a universal TEA reporting standard. A pass only means the submitted numbers and declared basis satisfy this software gate; it does not validate the underlying process model, source data, cost correlations, or investment decision.
