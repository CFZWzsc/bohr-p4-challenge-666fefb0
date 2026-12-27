# 输出契约（文献与资料自动分类）

## 1. `result.json` 顶层字段

| 字段 | 说明 |
|---|---|
| `case_id` | 与 `/input/case.json` 的 `case_id` 一致（原样保留） |
| `status` | `complete` / `partial` / `failed` / `blocked` / `insufficient_input` |
| `library_result` | 运行时 `output_contract` 的 `library_result` 键，必须出现在顶层 |
| `operation_evidence` | 运行时 `output_contract` 的 `operation_evidence` 键，必须出现在顶层 |
| `failure_recovery` | 运行时 `output_contract` 的 `failure_recovery` 键，必须出现在顶层 |
| `change_log` | 运行时 `output_contract` 的 `change_log` 键，必须出现在顶层 |
| `uncertainty` | 列表：`{kind, item, detail, resolution}` |
| `missing_information` | 列表：缺失的材料或信息 |
| `change_log` | 列表：做了哪些改动、为什么、哪些待人工确认 |
| `verification` | 对象：逐门自检结果（pass/partial/fail + 理由） |

## 2. 契约键的来源

- `output_contract` 是 dict：键名即契约键；值是该字段的说明文字。
- `output_contract` 是 list：取每项的 `name` / `key` / `field`。
- `output_contract` 是 JSON Schema：取 `properties` 与 `required`。
- **不要硬编码任何字段名**：以运行时 `/input/case.json` 为准；本文件只解释常见字段的语义。

## 3. 随包产物（写到 `/app/output/`）

### `inventory.json`

- 目的：文件清单：原路径、新路径、分类、标签、哈希、版本。
- 要求：合法 JSON（UTF-8），顶层是对象或数组；每条记录含稳定 `id`；引文片段放 `quote` 且逐字可回查；定位放 `location` 且可回查。

### `classification-map.csv`

- 目的：扁平分类映射：文件、类别、标签、命名、重复组。
- 要求：UTF-8 CSV，首行表头，列名固定；缺失值留空并在 `uncertainty` 说明。

### `rename-plan.json`

- 目的：改名与移动计划（含降级规则与回滚信息）。
- 要求：合法 JSON（UTF-8），顶层是对象或数组；每条记录含稳定 `id`；引文片段放 `quote` 且逐字可回查；定位放 `location` 且可回查。

### `audit-log.json`

- 目的：批量操作记录：幂等、跳过与未处理项。
- 要求：合法 JSON（UTF-8），顶层是对象或数组；每条记录含稳定 `id`；引文片段放 `quote` 且逐字可回查；定位放 `location` 且可回查。

## 4. 写法约定

1. 所有产物都写到 `/app/output/`，文件名与本文件第 3 节一致。
2. 不写任何凭证、令牌或内部路径；不写评分数字或自评语。
3. 不确定内容写 `null` / `unknown` 并在 `uncertainty` 说明，不编造。
4. `result.json` 必须在顶层包含 `contract_keys` 列出的全部键（`scripts/result_skeleton.py` 会列出）。

<!--
Package reference notes for modular workflow.
-->
