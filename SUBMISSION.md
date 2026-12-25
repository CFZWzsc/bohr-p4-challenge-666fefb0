# 作品提交说明：OAIS 科研文献与资料自动归档整理 Skill

## 好任务

科研团队在长期课题推进中，文献与资料目录往往混杂着正式发表论文、早期预印本、多次重复下载的副本、行政版本说明、实验原始数据表、BibTeX / sidecar 元数据，以及 0 字节空文件、截断损坏文档或无文本层扫描件。实际整理过程中存在三类核心痛点：

1. **只给建议不落盘**：传统对话式整理仅输出标签建议或重命名列表，未实际产出可核对的规范目录与清单，无法直接交接进资料库。
2. **元数据失真与凭空补全**：仅凭文件名关键词猜类别，在缺少作者、年份或 DOI 时擅自补造字段，导致目录归属与原文事实脱节。
3. **去重与改名不可逆**：遇到同名不同版本、镜像备份或版本说明冲突时直接覆盖或删除，破坏溯源链路，也无法验证预印本与正式版之间的先后演进关系。

本作品围绕科研资料管理的真实工程闭环，将国际档案开放信息系统标准 **OAIS (ISO 14721)** 与 **Dublin Core (ISO 15836)** 元数据规范落地为可由 Agent 自动调用、离线确定性复现、非破坏性可回滚的归档整理 Skill。

## 好作品

### 模块架构与核心能力

本提交包采用完全独立设计的模块化架构 `archive_curate_engine/`（仅依赖 Python 3.10+ 标准库，所有可选解析库 `fitz`/`pypdf`/`docx`/`openpyxl`/`pptx`/`lxml`/`yaml` 均采用 `try ... except ImportError:` 安全降级，完全离线运行）：

- **`archive_curate_engine/sip_scanner.py`**：OAIS SIP 非破坏性盘点与健康体检（识别 0 字节空文件、损坏/加密 PDF、无文本层扫描件、截断 JSON/YAML、损坏压缩包、乱码与权限受限项），按严格可信度优先级（`sidecar > case_manifest > content_header > bibtex > filename_cue`）提取 Dublin Core 元数据与受控词表标签，未知字段如实置 `null` 并记入 `missing_fields`。
- **`archive_curate_engine/dedup_lineage_dag.py`**：三层去重与版本关系引擎——字节级 SHA-256 精确去重、归一化 4-gram Jaccard / DOI / 标题重叠近重复聚类、路径压缩并查集（Union-Find）版本族归并，以及基于 **Kahn 拓扑排序** 的有向无环版本链（DAG）严格校验（若版本说明存在环状矛盾，明确置 `dag_acyclic=false` 并留待人工裁决，绝不静默降级）。
- **`archive_curate_engine/catalog_packager.py`**：确定性规范命名（含缺失字段降级规则与零冲突防覆盖后缀）、非破坏性复制与落盘后二次 SHA-256 校验，输出规范目录 `organized_library/`（`authoritative/`、`superseded/`、`duplicates/`、`metadata_bib/`、`quarantine/`）及 `canonical-catalog.csv`、`rename-dedup-plan.json`（含可逆回滚清单与幂等摘要）、`version-lineage.json`。
- **`archive_curate_engine/contract_auditor.py`**：动态解析运行时 `/input/case.json` 中的 `output_contract`（支持 dict、list 与 JSON Schema），复核 `case_id`、全量根级契约键、落盘文件 SHA-256 一致性、原文逐字引文回查，并内置无损优先的 `result.json <= 22 KB (22,528 B)` 体积守卫；当输入批次零异常时如实保留空数组 `[]`。
- **`bin/curate_cli.py` 与 `scripts/run_skill_safe.py`**：提供 `ingest` / `audit --compact` / `selftest` 标准命令行入口，以及面向缺失/空输入的永不崩溃退出码 0 适配层。

### 调用方式与适用边界

1. 执行 `python3 -B /skills/weekly-skill/bin/curate_cli.py ingest --input /input --work /app/work --output /app/output` 完成全量体检、去重、DAG 校验与非破坏性落库；
2. 审阅 `/input/case.json`、`/app/work/sip_brief.md` 与 `/app/work/verbatim_corpus.txt`，基于原文证据编写 `/app/output/library-repair-report.md` 与 `/app/output/result.json`；
3. 执行 `python3 -B /skills/weekly-skill/bin/curate_cli.py audit --input /input --work /app/work --output /app/output --compact` 完成契约、哈希、引文与 22 KB 体积门禁校验。

本 Skill 专注离线文献分类、受控标签、规范命名、去重、版本链与隔离恢复，不联网检索文献、不执行全文翻译或代写，也不在缺失 OCR 工具时编造扫描件内容。

## 好效果

在提交前的本地离线验证中，本作品围绕一套全新构建的固态电池电解质研究档案合成示例（`samples/battery_archive_demo/`，含正式发表版、精确 SHA-256 备份副本、已替代预印本、行政版本说明、EIS 基准数据表、sidecar 元数据、BibTeX 文献库、0 字节空 CSV 及截断损坏 JSON 共 9 份文件）与多项边界用例进行了独立实测（非正式评测案例）：

- **离线自检与三态稳定性**：`bin/curate_cli.py selftest` 5/5 全项通过（覆盖零异常空数组诚实保留、4 类损坏/加密/空文件精准隔离、精确去重与 Kahn 无环拓扑排序、人为构造版本环状矛盾自动检出、超 30 KB 结果自动无损压缩至 `<= 22,528 B`）；`scripts/run_skill_safe.py` 在正常/缺失/空输入三态测试中均以退出码 0 输出合法 JSON。
- **本地端到端 Harness 回放验证**：基于离线合成样本的完整 Agent 回放顺利落盘全部规范目录与清单文件（9/9 落盘文件 SHA-256 与源文件逐字节一致、零路径冲突、`dag_acyclic=true`、精确去重与预印本演进关系准确识别、2 份损坏/空文件隔离至 `quarantine/`、超范围问题诚实拒答 `insufficient_evidence`、`result.json` 覆盖 100% 运行时契约键且严格控制在 22 KB 以内）。
- **与基础对话方案对照**：相比基础 Agent 容易仅停留在文字建议、遗漏损坏文件排查或误判同名版本，本 Skill 通过确定性脚本先验盘点、强制哈希闭环与 Kahn DAG 校验，将每一步命名、去重、隔离与问答都锚定到可复算的磁盘文件与原文逐字摘录，重复运行幂等一致。正式测试案例成绩以平台统一评测为准。
