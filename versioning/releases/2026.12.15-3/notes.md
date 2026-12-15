# 2026.12.15-3 · 技能 v2.27.0

- 契约版本：2
- 变更片段：1 个；文件：206 个
- 轴变化：skill=minor / contract=none / spec=none

> 云端封存基线可从零逐字节恢复；bootstrap/自动补齐/依赖声明/回归测试

## 新功能（1）
- [baseline] 新增云端封存基线与从零恢复：58 个受保护基线文件逐文件 SHA-256，bootstrap_baseline 支持 verify/restore/ensure/snapshot；缺 reports 自动补齐，session_start 与 realtime_scan 接入，依赖声明补全

## 组合指纹

```json
{
  "tree": "472027593e1ff1eb7082e218250ad2872edfcc037fbc7beb3c133bd9e9f346d3",
  "code": "2b3e50fa2ed6c28dd778d7c951a458f10a6c730bc9233edc507f0a7c35a5bfe9",
  "docs": "6d9c7cceeab3cc699184feb41970df098148e6a957742f4639357e9c56b9c47c",
  "specs": "2505f40bdf93ed308dd8514713e2931ba9685ff48be64db5828e0609252d1f84",
  "dimensions": "2dad3cb4c962ea9452dcf6a9a7a31f39b9650bb1813111e7186fc7d13ffb7964"
}
```
