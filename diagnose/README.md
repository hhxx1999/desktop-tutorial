# LSV 诊断层 v0.1

本模块实现 `规格-诊断层-v0.1.md`（7,054 B，SHA-256 前 8 位 `3E22B9EE`）。

运行：

```powershell
python -m diagnose.lsv --a examples/diagnose/A.csv --b examples/diagnose/B.csv --meta examples/diagnose/meta.json --out examples/diagnose/report.md --json examples/diagnose/report.json
```

`report.json` 不写时间戳，固定输入可逐字节复现。退出码 2 表示空扫描或无法读取输入；其余诊断用 `verdict` 表示。样例数据是数学合成数据，只用于验收程序路径，不代表实验观察。

## 规格未锁定的实现选择

- 我选了将 C4 的“跨 ≥1.5 decade”用于可拟合数据域、1.0 decade 用于滑窗，因为两项若同时要求单窗满足会互相矛盾。
- 我选了 pH 差 >0.1 才硬阻断，差 >0.05 且 ≤0.1 标 `PH_TOLERANCE_BAND`，因为 C1 同时写了“>0.1 才判不同”和“判同界 ±0.05”。
- 我选了扫速相对差除以较小扫速，因为规格只给 ±5% 而未给分母。
- 我选了支持 RHE/none、Ag/AgCl/sat_KCl、Ag/AgCl/3M_KCl、Ag/AgCl/3.5M_KCl，并沿用仓内现有 298 K 标准电位，因为规格未列参比电位表；其余组合阻断，不外推填充液电位温度系数。
- 我选了在共同 RHE 电位重叠区间的中间 80% 取 21 个固定点作三基准排序，仅全点同向才给排序，因为规格未规定不同曲线在何处比较；排序在区间内交叉时给 `null` 和缺口。
- 我选了反转需要 `ecsa_uncertainty_pct`，且双方同法 ECSA 才能参与反转，因为规格要求附 ECSA 不确定度却没有输入字段。
- 我选了 `cross_condition_control_reproduced=true` 在 A/B 两组均显式提供才满足 C6 第五门槛，因为规格未定义跨条件对照的数据结构。
- 我选了 `blank_csv` 作为可选的同网格空白扫描路径，要求列 `potential_v,current_density_ma_cm2`，因为规格只规定有空白则扣除、未定义传入方式；网格不一致时不插值也不拟合。
- 我选了 `ir_corrected=true` 且 `rs_method=none`、或给出 ECSA 方法却没有 ECSA/Cdl 数据作为 meta 自相矛盾，因为规格要求此项必红却未列具体矛盾组合。
- 我选了有 NaN、断点或重复电位时保留原始行证据、暂停所有拟合，因为规格禁止为了 R² 删除点。
- 我选了任何无法给出 Tafel 或反转的对象仍含 `evidence_id`，数值字段为 `null`，因为输出契约要求缺值明确且所有条目可追溯。
- 我选了以 `abs(dE/dI)` 报 `R_est`、以原始有符号导数检查负微分电阻，因为 C3 给出阈值却未说明阴极电流的符号处理。

当前不估计 EIS/KK、CV-ECSA、FE 或 TEA。参比温度系数、液接电位和 ECSA 误差传播也未在 v0.1 规格中给出，因此输出只是诊断提示，不替代实验校准。
