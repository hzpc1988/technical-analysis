# 2026.11.13-9 · 技能 v1.3.0

- 契约版本：1
- 变更片段：1 个；文件：169 个
- 轴变化：skill=minor / contract=none / spec=none

> 发车方式升级：默认任务收尾即发（task_end），不再依赖闹钟

## 新功能（1）
- [automation] 新增 task_end 触发模式：任务收尾即发车（不等定时、不靠闹钟）；默认 trigger_mode=task_end，保留 schedule/manual

## 组合指纹

```json
{
  "tree": "596fde0e05874b441185d8e1ffdd94a45039a4fd7db78ba84d39591f56b68f5c",
  "code": "a0e495eb7bd43093dff653b3dae356beaf8d84d75a45929b828c260d29018c39",
  "docs": "4f8dc84ea33b4167cbab9533f143b54d0f3d1bd145bcd876633fc17426b3924a",
  "specs": "6a944c062c603c3c167c279db4bc058c14a3f6be692f322b0257bb01ec30ff74",
  "dimensions": "c0b621b77afdb1be72b27570458e8048518ecb7a190891674153cfd67a7b6c2a"
}
```
