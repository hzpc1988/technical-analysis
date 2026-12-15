# 2026.12.15-7 · 技能 v2.30.1

- 契约版本：2
- 变更片段：1 个；文件：215 个
- 轴变化：skill=patch / contract=none / spec=none

> 修复便携 Python 依赖构建后端；curl 优先下载；继续隔离验收

## 修复（1）
- [zero-python-setup] 修复便携 embeddable Python 构建 pytdx：setup 固定 SHA 安装 setuptools/wheel 到私有 site-packages，仅对便携解释器启用 --no-build-isolation；curl.exe 优先下载避免 PowerShell IWR 卡住

## 组合指纹

```json
{
  "tree": "1712d40af8d5671f1a73643d949ae271884159de2fa4cf1e61ec453a163dc13a",
  "code": "8cc3c55d8922c9e64b787bb2d11d28bfbf8dc3c5367662eef2cfb5a167a88351",
  "docs": "2f0530680c52b534c1236192cecceb5bb462c7a86c848c350841dfd54820c938",
  "specs": "2505f40bdf93ed308dd8514713e2931ba9685ff48be64db5828e0609252d1f84",
  "dimensions": "2dad3cb4c962ea9452dcf6a9a7a31f39b9650bb1813111e7186fc7d13ffb7964"
}
```
