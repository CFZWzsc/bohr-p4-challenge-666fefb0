# 失败模式与降级（文献与资料自动分类）

| 症状 | 动作 |
|---|---|
| `case.json` 缺失或无法解析 | 写 `status=failed` 的 `result.json` 并退出码 0，在 `missing_information` 说明缺失项 |
| 必需材料缺失 / 不可读 | 对应字段留 `null`，写入 `uncertainty` 与 `missing_information`，`status=partial` |
| 契约键未知（运行时新增字段） | 保留该键并填 `null` 或最小结构，在 `uncertainty` 记为待确认 |
| 材料之间自相矛盾 | 两侧都记录并标冲突来源，不擅自取舍；进 `change_log` 与待确认清单 |
| 任务口径与约束冲突 | 两侧都记录；按题面优先级处理并写明理由，无法判断时标待确认 |
| 材料不足、无法判断 | 不编造；`null` / `unknown` + 原因，必要时 `insufficient_input` |
| 输出超字数或格式受限 | 优先保住必需字段与核心产物，余量精简；不删证据 |
| 脚本异常 / 依赖缺失 | 仍写 `result.json`（标注中断位置与已完成部分），退出码 0 |
| 预算接近上限 | 停止扩展，保存现有部分结果并如实标 `partial` |
| 无法生成 docx / pdf 等格式 | 交付可编辑 Markdown 等价物并说明未生成原因，工具记 `unavailable` |
| 无权限目录 | 跳过并记录路径与原因，进 `failure_recovery.skipped`，不写「全部完成」 |
| 同名文件冲突 | 按内容哈希建立版本链，不覆盖；写明保留哪一条与依据 |
| 超大文件 / 深层目录 | 记录跳过或分批处理策略，说明未处理范围 |
| 压缩包损坏 | 记录损坏条目与恢复方式，未展开部分进 `failure_recovery` |

## 原则

1. 任何异常路径都必须**仍写出可解析的 `result.json` 并退出码 0**，否则调用方无法区分「失败」与「没跑」。
2. `status` 只是结论；`uncertainty` / `missing_information` 才是证据，必须写出缺什么、影响什么、打算怎么补。
3. 不静默修改、不静默丢弃、不静默补全：所有改动进 `change_log`。

<!--
Package reference notes for modular workflow.
-->
