# TAS 云端封存基线

- `manifest.json`：基线文件清单、大小、逐文件 SHA-256 与归档摘要。
- `tas-baseline-20261216.zip`：按字节封存的 57 个本地基线文件（`cleanup_policy.json` 白名单 12 个目录 + 当前 `reports/realtime` 结果，不含已废弃的 `realtime_scan.md`）。

恢复/校验（只用 Python 标准库）：

```bash
python scripts/bootstrap_baseline.py verify
python scripts/bootstrap_baseline.py restore
```

这是**封存还原**，不是宣称从外部源重新算出旧基线；哪些产物可重算、哪些只能封存、换机步骤见 `docs/基线重建.md`。
