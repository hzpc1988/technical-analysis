# 2026.12.15-1 · 技能 v2.26.2

- 契约版本：2
- 变更片段：1 个；文件：200 个
- 轴变化：skill=patch / contract=none / spec=none

> Gitee 只读认证修复：使用私人令牌提升额度，错误分类与回归测试

## 修复（1）
- [gitee-auth] 修复只读 Gitee API 匿名额度 403：状态检查/远端拉取/发布统一使用本地令牌认证头，区分 401/403/429 并停止对 4xx 的盲目重试

## 组合指纹

```json
{
  "tree": "7af6e879982a68e4b50d80d184df16b601f64811c9a0a32a7c11fd38a6261fdf",
  "code": "e5ec3eca0a9fa5811cdb95b6dc690f1da5823f9efe27aa2a4840a7d6b27aca49",
  "docs": "6f6d372e734e2ed921784c3f34d5fa039bb04ba900b35edb311c042349cee6aa",
  "specs": "2505f40bdf93ed308dd8514713e2931ba9685ff48be64db5828e0609252d1f84",
  "dimensions": "2dad3cb4c962ea9452dcf6a9a7a31f39b9650bb1813111e7186fc7d13ffb7964"
}
```
