# 2026.12.15-10 · 技能 v2.30.4

- 契约版本：2
- 变更片段：2 个；文件：217 个
- 轴变化：skill=patch / contract=none / spec=none

> 修正 realtime_scan 选股摘要：与 HTML 卡片统一分组、技术条件和财务字段。

## 修复（1）
- [selection-report] realtime_scan 的 Markdown/CSV 改由 HTML 展示数据装配：使用展示分组、完整技术条件与 TTM/环比/单季同比，移除人工表的报价时间。

## 测试（1）
- [versioning-tests] 修复版本管理测试夹具未复制 scripts/_atomic.py 导致的 23 项离线测试失败。

## 组合指纹

```json
{
  "tree": "f7af8ee34ab24e055aadd2d9ecf16ddcaa98823ca04bb16a9fe6137c1570b889",
  "code": "46e57d45603c4561a9774e3ddb7e51f69560decf95fdb3a42f8a7699673462d0",
  "docs": "39a93417fd6e2769f97cbfad58792d9e6fc8f398f58f55226e2b8e13ac985f30",
  "specs": "2505f40bdf93ed308dd8514713e2931ba9685ff48be64db5828e0609252d1f84",
  "dimensions": "2dad3cb4c962ea9452dcf6a9a7a31f39b9650bb1813111e7186fc7d13ffb7964"
}
```
