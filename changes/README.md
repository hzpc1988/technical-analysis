# changes/ —— 待发布变更片段（迭代轨）

**一个改动 = 一个 JSON 文件**，由 `scripts/versionctl.py change` 生成。不要手写、不要手工改已发布片段。

```bash
python scripts/versionctl.py change --kind feat --scope versioning \
  --note "一句话说明这次改了什么（面向用户/评审）"
```

- 文件名：`<时间戳>-<变更内容哈希>.json`；内容含 kind/note/scope/axes/改动文件+sha256/账本序号；
- **不升版本号**：版本号只在 `versionctl release` 时按片段类型自动升；
- 并行安全：多 AI 各写各的片段，不会在同一个 CHANGELOG 上冲突；
- 发布后自动归档到 `changes/archive/<train_id>/`（保留历史，不删）；
- 幂等：同 kind+note+文件内容只会产生一个片段。

规则：

1. 文档/规格/代码/测试的任何**内容改动**都要先 `change`；
2. 只改测试且不动行为可 `--kind test`（不升 skill 版本，只记账）；
3. 一次改动跨多个关注点就拆多个片段（例如 `feat` + `docs`），发布时自动取最高 bump；
4. 片段里的 `note` 会进入 release notes 与 CHANGELOG，写成人话。
