---
name: wenxian-archive-curator
description: 对科研文献与多格式资料目录执行确定性盘点、证据分类、受控标签生成、四级溯源元数据索引、完整 SHA-256 精确去重、预印本至正式版无环血缘 DAG 构建、损坏与扫描件隔离恢复及非破坏落库，产出符合运行时 output_contract 的 result.json、规范资料库目录与可回滚清单。
---

# 科研文献与资料自动分类、命名与去重

## 立即执行（严格三步闭环，禁止绕路）

> **效率红线**：全程**只运行**下方两条 CLI 命令并配合 `read_file`/`write_file`——**严禁**执行 `ls`/`cat`/`find` 或编写临时 `.py` 检查脚本，也**无需**阅读本 Skill 源码；`/app/work/library_dossier.md` 与 `/app/work/verbatim_excerpts.txt` 已汇总全部元数据、哈希、血缘边、回滚摘要、隔离诊断与逐字摘录，读完即可直接写出最终产物。

### 第 1 步：全量盘点、血缘校验与非破坏落库（Turn 1 直接调用）

```bash
python3 -B /skills/weekly-skill/cli/wenxian_cli.py inspect --input /input --work /app/work --output /app/output
```

该命令单次完成：递归只读扫描（含 PDF/DOCX/XLSX/BibTeX/sidecar/CSV/多编码文本）、四级溯源元数据抽取、完整 SHA-256 精确去重、Kahn 拓扑排序无环血缘校验、损坏/加密/0 字节/无文本扫描件分诊、逐字节校验复制到 `/app/output/organized_library/`，并落盘 `canonical-catalog.csv`、`rename-dedup-plan.json`、`version-lineage.json`、`rollback-manifest.json` 及工作简报 `/app/work/library_dossier.md`、`/app/work/verbatim_excerpts.txt`（不预写 `result.json`）。

### 第 2 步：精读工作简报并直写两份最终成果

并行读取 `/app/work/library_dossier.md` 与 `/app/work/verbatim_excerpts.txt`（对照首轮已给出的 `/input/case.json`），随后直接调用 `write_file` 写出：

1. `/app/output/library-repair-report.md`：按六类要素（文件类型、元数据字段与 `null` 缺口、规范目录层级、SHA-256 精确重复簇、预印本/正式版无环血缘与行政说明、权限/来源与隔离恢复方案）完整汇报，若含工单检索问题则逐题附原文定位与逐字引文。
2. `/app/output/result.json`：根层平铺 `case_id`、`status`（正常完成写 `"answered"`；仅当无输入资料文件时写 `"insufficient_input"`）、`/input/case.json` 中 `output_contract` 声明的**全部顶层键**（非空容器、不套额外外壳），以及 `uncertainty`、`missing_information`、`change_log`。每条问答引文逐字取自 `verbatim_excerpts.txt`，总字节控制在 `<= 22,528 B`。

### 第 3 步：非阻塞终检与体积守卫（通过即结束）

```bash
python3 -B /skills/weekly-skill/cli/wenxian_cli.py audit --input /input --work /app/work --output /app/output --autofix
```

脚本恒返回退出码 `0`，自动校验 `case_id`、全量文件覆盖、磁盘副本 SHA-256、DAG 无环、逐字引文匹配、零宿主路径泄露及 `<= 22,528 B` 无损压缩，绝不覆盖实质内容或将正常状态降级为 `partial`。看到 `ok=true` 且 `hard_issues=[]` 后立即停止工具调用并输出简洁结论。

## 核心事实与安全纪律

1. **未知保持 `null`、超范围诚实拒答**：缺失元数据一律记 `null` 并入 `unknown_fields`，严禁凭文件名或 DOI 前缀编造作者/年份/期刊/DOI；工单问题超出原文校准域或未测量时必须标 `insufficient_evidence` 并引用原文局限声明。
2. **输入只读、零静默覆盖**：严禁改动或删除 `/input`；重名冲突自动追加 `__<sha8>` 并记录 `conflicts`；重复运行幂等。
3. **异常诚实隔离**：损坏/加密/0 字节/无文本层扫描件统一归入 `quarantine/` 并给出恢复步骤，绝不伪造 OCR 正文或把未完成写成完成。

## 异常分诊速查

| 异常情形 | 归属与处置 | 状态与记录口径 |
|---|---|---|
| 损坏 PDF / 畸形 JSON / 损坏压缩包 | 归入 `quarantine/`，类型 `unclassified`，给重下/修复方案 | 正常批次维持 `answered`，登记于 `quarantine_recovery` |
| 加密 PDF / 0 字节 / 符号链接 / 无权限 | 不破解、不跟随符号链接；记录原因、字节数与恢复动作 | 如实写入 `quarantine_recovery` 与 `missing_information` |
| 有效 PDF/图片但无文本层 | 类型 `scan`，标记需离线 OCR，严禁编造文字 | 写入 `quarantine_recovery` 与 `uncertainty` |
| `case.json` 缺失或空目录 | 缺失时仍盘点真实文件；0 文件输出完整空库结构 | 无输入目录记 `failed`；0 文件记 `insufficient_input` |

## 按需查阅参考文档

| 文档路径 | 适用时机 |
|---|---|
| `references/taxonomy-and-metadata.md` | 核对分类权重、受控标签归一、四级元数据溯源与命名转义 |
| `references/dedup-and-lineage-dag.md` | 核对 SHA-256 重复主本排序、预印本/正式版血缘边与无环校验 |
| `references/triage-and-recovery.md` | 核对损坏/扫描/编码异常分诊、幂等重跑与可逆回滚操作 |
| `references/contract-and-qa-discipline.md` | 核对动态 `output_contract` 适配、逐字引文校验、拒答与 22 KB 预算 |
