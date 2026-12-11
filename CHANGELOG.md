# Changelog

本仓此前没有 changelog；本文件自 2026-12-11 起记录变更。

## [0.2.1] - 2026-12-11

- `diagnose/lsv.py`：阈值改为在 import 期从 `diagnose/criteria.json` 读取（单一口径来源）。
  缺文件 ⇒ `FileNotFoundError`，缺 key ⇒ `KeyError`，都是显式失败，不静默回落到默认值。
- `tests/test_diagnose_lsv.py`：新增 2 例——改 `criteria.json` 里的 `comparability.ph_tol` 会改变 CLI 判定；
  删一个必需 key 会让 import 失败。
