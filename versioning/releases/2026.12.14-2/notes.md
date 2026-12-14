# 2026.12.14-2 · 技能 v2.26.1

- 契约版本：2
- 变更片段：1 个；文件：198 个
- 轴变化：skill=patch / contract=none / spec=none

> 修复清理规则对当前实时 HTML 的保护

## 修复（1）
- [cleanup] 修复当前实时 HTML 报告的动态保护：按 realtime_scan.json 的 as_of 日期保留，避免超过保留期后被误清

## 组合指纹

```json
{
  "tree": "d3ad68debdb605987401feddae01554a211015594bca134c8d14fb051a929adc",
  "code": "822d2650e62704a143eaeb7584b3b232ee889c92f4aeb69794aeb074329c09e7",
  "docs": "56e196589b25d96e409e393338d64baac02ba4b1be6dcaa996e3b874b69f0dae",
  "specs": "2505f40bdf93ed308dd8514713e2931ba9685ff48be64db5828e0609252d1f84",
  "dimensions": "2dad3cb4c962ea9452dcf6a9a7a31f39b9650bb1813111e7186fc7d13ffb7964"
}
```
