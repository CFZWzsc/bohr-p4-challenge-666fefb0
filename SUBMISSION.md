# 作品说明：OAIS 与纳米出版物溯源增强型科研文献自动归档 Skill

## 好任务

课题组日常积累的科研资料目录往往处于高度异构状态：同行评议正式期刊论文、早期预印本草稿、误重复下载的备份副本、行政版本更替说明、原始实验表格、BibTeX/sidecar 描述文件、TriG 溯源记录，以及零字节空表、截断损坏 PDF 或无文本层扫描件混杂共存。如果缺少确定性工程纪律，自动化整理极易陷入三大典型失真：

1. **停留在对话建议而未真实落库**：仅输出分类列表，未按规范层级生成可交接、逐字节校验的物理目录树与清单文件；
2. **元数据臆断与标识符失配**：面对缺失作者、年份、DOI 或 ORCID 的文件擅自补造信息，造成标签与原文依据脱节；
3. **重命名与去重破坏溯源链**：同名异版文件被静默覆盖或删除，无法验证预印本向正式版演进的无环拓扑关系，也无法无损回滚。

本方案将档案学开放信息系统标准 **OAIS (ISO 14721)**、**Dublin Core (ISO 15836)**、**ISO/IEC 7064:2003 MOD 11-2 ORCID 校验**、**RFC 6906 Trusty URI (`RA`+43 Base64 SHA-256)** 与 **Nanopublication TriG 四命名图结构检查** 深度融合，打造离线确定性、只读无损且可逐项复核的科研资料治理闭环。

## 好作品

### 三步完备与无损融合架构（Turn-1 Complete + Optional Enrichment Architecture）

本作品独立构建了 `nanopub_graph_engine/` 领域引擎与统一入口 `/skills/weekly-skill/scripts/run_skill.py`（纯 Python 3.10+ 标准库即可运行，所有可选解析库均采用 `try ... except ImportError:` 安全降级，完全离线、零网络请求）：

- **`nanopub_graph_engine/trig_harvester.py`**：执行只读 `/input` 整树 SHA-256 不可变快照计算、多介质体检（识别 0 字节、截断/加密 PDF、无文本层扫描件、破损 JSON/YAML/ZIP/Office 与编码乱码），按五级权威优先级（`sidecar > case_manifest > content_header > bibtex > filename_cue`）抽取 Dublin Core 元数据并执行同义词收敛受控打标。
- **`nanopub_graph_engine/orcid_trusty_ops.py`**：集成三层去重（字节级 SHA-256 精确簇、4-gram Jaccard / DOI / 标题重叠近重复聚类）、路径压缩并查集（`ArchiveEquivalenceForest`）、Kahn 拓扑排序无环版本 DAG 校验（检出环状版本矛盾时绝不静默降级），并按需执行 ORCID MOD 11-2 校验位计算、Trusty URI 语法校验与 TriG 四命名图（`:Head`/`:assertion`/`:provenance`/`:pubinfo`）结构核查。
- **`nanopub_graph_engine/graph_publisher.py`**：无损复制全部可读文件至 `/app/output/organized_library/` 并立即复算目标文件 SHA-256（零路径碰撞自动消歧 `__c2`），同步产出 `canonical-catalog.csv`、`rename-dedup-plan.json`、`version-lineage.json` 与契约按需扩展产物；同时按 `<= 6,000 B` 分块写出 `/app/work/nanopub_index.md` 与 `nanopub_chunk_XX.md` 供大模型快速精读，并由第一步 `prepare` 立即产出完整、契约合规的 `status="completed"` 基线 `/app/output/result.json`（`<= 16.5 KB`）与全要素 `library-repair-report.md`。
- **`nanopub_graph_engine/knowledge_merger.py` 与 `scripts/run_skill.py`**：第二步大模型将语义研判精炼写入 `/app/work/nanopub_curate_payload.json`（`<= 10.5 KB`）及 `/app/work/nanopub_synthesis_report.md`（`<= 10.5 KB`）后，第三步 `finalize --autofix` 统一执行 `/input` 不可变复核、磁盘 SHA-256 逐字节对账、原文逐字引文回查、数值/单位/否定范围守恒检查、零外部伪造 DOI 门禁与残留词清理，无损融合产出终稿；即便第二步精炼文件缺失、为空或格式异常，`finalize --autofix` 亦完整保留第一步已生成的 `status="completed"` 全套产物并以退出码 `0` 返回 `"signal":"DONE_STOP_NOW"`。

### 适用范围与调用方式

1. Step 1：`python3 -B /skills/weekly-skill/scripts/run_skill.py prepare --input /input --work /app/work --output /app/output`（立即产出完整 `status="completed"` 基线与 `<= 6 KB` 紧凑卷宗）
2. Step 2：阅读 `/app/work/nanopub_index.md` 及分块文件 `/app/work/nanopub_chunk_*.md`，精炼输出 `/app/work/nanopub_curate_payload.json` 与 `/app/work/nanopub_synthesis_report.md`（单文件 `<= 10,500 B`）
3. Step 3：`python3 -B /skills/weekly-skill/scripts/run_skill.py finalize --input /input --work /app/work --output /app/output --autofix`（无损融合校验并在返回 `DONE_STOP_NOW` 后停止）

本 Skill 专注离线文献资料分类、标签归一、规范命名、去重、版本演进与损坏隔离，不执行联网检索、全文翻译或无 OCR 工具时的扫描件内容臆测。

## 好效果

围绕随包构建的离线合成验证集 `samples/garnet_archive_demo/`（涵盖正式发表论文、精确镜像备份、已替代预印本、行政版本指令、伴随实验数据表、sidecar 元数据、TriG 四命名图溯源文档、截断 JSON 与 0 字节空表）及多项边界场景开展了端到端离线复现验证（注：均为本地合成自测，非官方正式评测数据）：

- **离线自检全量通过**：`python3 -B /skills/weekly-skill/scripts/run_skill.py --selftest` 6/6 项测试全过，覆盖零异常空数组 `[]` 诚实保留与条件式 ORCID/TriG 抑制、四类缺陷文件精准隔离与保守恢复、ORCID MOD 11-2 合法/非法校验位与 RFC 6906 Trusty URI / TriG 四命名图核验、9 文件 Garnet 演示集首轮独立完备（`status="completed"`、`<= 14.5 KB`）及缺失/破损精炼文件下 `finalize --autofix` 无损回退、语义融合分表与 Kahn 环状冲突检测以及缺失/空输入三态永不崩溃退零验证。
- **确定性守恒与可回滚保障**：相较基础对话模式容易遗漏隐藏损坏文件、混淆预印本与正式版数值或在超长输入下产生格式截断，本方案通过先验分块摘录、严格只读不可变校验与第四轮非阻塞确定性核验门禁，确保每一条目录归属、数值对比、引文摘录与回滚路径均可独立复算复核。正式案例表现以平台统一评测结果为准。
