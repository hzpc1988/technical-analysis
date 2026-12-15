# 2026.12.15-5 · 技能 v2.29.0

- 契约版本：2
- 变更片段：1 个；文件：209 个
- 轴变化：skill=minor / contract=none / spec=none

> 基线自动重建只在新环境首次触发，同环境零扫描跳过；测试与文档同步

## 新功能（1）
- [baseline-env] 云端封存基线自动重建改为仅换机/新终端/新解释器首次触发：环境指纹状态存克隆本地 .git/tas_runtime，同环境后续只读跳过；re-clone 同路径自动失效；手工 restore/ensure 保留，不覆盖已有不同文件

## 组合指纹

```json
{
  "tree": "828d70a71403928ec8eb1bc714049eb31453699387180e50d6964a8bf4ed9d5b",
  "code": "fe502ac69a5b2d89834efa7014fb27a788b52c5a55d45bb432e257885610faba",
  "docs": "b09773849db2c6fdb21f02bd0e9f9cfb7b3a5839d1130ab8f24d472e8eaf940c",
  "specs": "2505f40bdf93ed308dd8514713e2931ba9685ff48be64db5828e0609252d1f84",
  "dimensions": "2dad3cb4c962ea9452dcf6a9a7a31f39b9650bb1813111e7186fc7d13ffb7964"
}
```
