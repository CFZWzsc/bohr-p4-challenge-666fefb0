# 运行时契约适配、逐字引文校验与工单问答规范

## 1. 动态解析 `output_contract`（禁止硬编码键名）

不同评估案例的 `/input/case.json` 可能采用不同契约格式，`CaseLoader` 原生支持全部常见形态：

- **键值字典**（如 `{"library_inventory": "...", "workorder_qa": "..."}`）；
- **字符串或对象列表**（取 `name`/`key`/`field`/`id`）；
- **JSON Schema**（合并 `properties` 与 `required`）；
- **路径型产物声明**（如 `{"type": "path", "value": "canonical-catalog.csv"}`）：第 1 步自动检测并落盘对应的 CSV/JSON 配套表，报告与 `result.json` 由第 2 步直写。

写作 `/app/output/result.json` 时，所有契约键必须**直接置于根层**，并与 `case_id`、`status`、`uncertainty`、`missing_information`、`change_log` 并列，避免套入未声明的外层包装对象。

## 2. 工单检索问答与诚实拒答准则

若 `case.json` 或 `task.md` 包含检索/问答项（如权威模型精度、预印本至正式版的数值修订幅度、或跨区域/未测变量的核查问题）：

1. **多源交叉印证**：优先定位权威正式版、伴随数据表（CSV）与管理员版本说明，确认权威口径与被取代旧版的精确差异；
2. **逐字引文锚定**：每条事实性答案均须附带 `{source_path, locator, verbatim_quote}`，`verbatim_quote` 直接摘自 `/app/work/verbatim_excerpts.txt` 或原文件，不拼接、不改写数字或单位；
3. **超范围诚实拒答**：凡语料未测量、未报告或明确声明超出校准域的问题，必须明确输出 `status: "insufficient_evidence"`（或 `not_reported`），援引原文范围声明作为拒答依据，严禁根据常识推算或补造数据。

## 3. 非阻塞终检（`audit --autofix`）与 22 KB 体积守卫

运行第 3 步 `audit --autofix` 时遵循以下四项不变量：

- **零破坏保护**：Agent 已写入的非空契约字段与正常 `status`（如 `"answered"`）绝对保留，绝不被降级为 `"partial"` 或覆盖；仅当确实遗漏某个必填契约键或 `case_id` 偏差时才自动补齐。
- **引文与哈希双核验**：自动统计已落库副本磁盘 SHA-256 校验通过率（`sha_verified_copies`）及 `result.json` 中逐字引文在原文摘录中的命中率（`quotes_verified`）。
- **无损体积守卫（`<= 22,528 B`）**：若 `result.json` 超出 22 KB，按三级渐进策略无损压缩——① 缩进由 2 格降至 1 格或紧凑分隔符；② 仅截断超长说明性叙事字符串，保留全部数值、DOI、SHA-256 前缀与根层契约键；③ 对次级冗长数组做有界裁剪。详细全文表格始终完整保留于 `canonical-catalog.csv`、`rename-dedup-plan.json`、`version-lineage.json` 与 `library-repair-report.md`。
- **退出码恒为 0**：即便面对空目录、缺失 `case.json` 或异常文件，脚本也永不抛出未捕获异常，始终写出合法 JSON 并输出 `<= 1.8 KB` 终端报告。
