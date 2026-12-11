# AGENTS.md 草稿 · electrochem-verify（待宿主批准后放进仓根）

> 用途：给外部执行工具（Codex 等）看的项目规矩。**批准前不落进仓库**。
> 落点：`E:\agy\ai video up\electrochem-verify\AGENTS.md`

## 这个仓是什么

电化学结果的**验证**与**诊断**工具，两件事一套代码：

- **验证**（已有，别动）：`verify_echem.py`／`verify_comsol_artifacts.py`／`verify_tea.py` —— Fail-Closed 判"结论对不对"；
- **诊断**（新增）：`diagnose\lsv.py` —— 判"两组数据能不能比、漏了什么、该补什么"。

## 输入

- 诊断：两组 LSV（CSV：`potential_v`、`current_a` 或 `current_density_ma_cm2`）＋ `meta.json`（参比/填充液/实测 pH/温度/电解液/扫速/方向/圈数/iR 状态，字段见规格 v0.1 §一）。
- 验证：既有 JSON 契约，格式不改。

## 怎么做

1. **只写 `diagnose\` 与 `tests\`**；现有 `verify_*.py` 一行不动。
2. 新分支 `feat/diagnose-lsv`，**不 main、不 push**（推送与代码验收归 DSH-superagent）。
3. 只跑本地、不联网；**不加新依赖**（标准库 + 仓里已有的 numpy）。
4. 判据只照 `规格-诊断层-v0.1.md` 写；**规格没写死的，在 `diagnose\README.md` 写一行"我选了 X，因为 Y"**，不许静默决定。

## 验收

- `python -m diagnose.lsv --a … --b … --meta …` 出 `report.md`＋`report.json`，exit 0；
- **必红 9 条**各有用例：ECSA 反转／补偿不足／扫速不等⇒不可比／过补偿回弯／空数据／NaN 断点／<50 点／单位或参比错／meta 自相矛盾；
- 同输入连跑两次，JSON 除时间戳外逐字节一致；
- 单测 ≥15，`pytest -q` 全过。

## 不做

- 不改现有验证器与既有测试；不动 `examples\` 里的历史产物；
- 不编数字、不造"看起来对"的假数据；缺值写 `null`，不许省略字段；
- 不许为凑 R² 删点；无空白扫描时低电流段标 `low_current_unverified`；
- 措辞闸：`证明|说明机制是|确定是` = 0（机制只能叫"提示"）。

## 踩坑（这个仓踩过的，别重踩）

1. **Silent-Pass**：字段换名没读到、空检查直接过——v0.2 才改成 Fail-Closed。**任何"没检查也算过"的路径都必须堵死。**
2. **自动取"Tafel 线性最好一段"必然切错**：Pt 类材料有 30/60/120 多个区，必须多斜率检测。
3. **pH 名义值会把 RHE 带偏 ~30 mV**，正好等于机制误判阈值——RHE 换算只认实测 pH。
4. **同一份 README 里两个结论**（2/12 与 4/12）会让人当场质疑——数字要么标版本，要么别并列。
