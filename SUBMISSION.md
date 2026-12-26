# 科研文献与资料自动分类、命名与去重 Skill（`wenxian-archive-curator`）

## 一、好任务：解决科研资料库失序与不可逆损毁的真实痛点

一线科研课题组在论文调研、数据归档与阶段交接中，本地资料库往往混杂期刊正式版、早期预印本、多次重复下载的镜像副本、伴随 `.meta.json`/`.bib` 书目记录、实验数据表、管理员版本备忘录，以及截断损坏 PDF、0 字节占位文件与无文本层扫描件。人工整理既耗时又极易出错，而通用对话模型直接处理此类目录通常存在三类顽疾：

1. **只给建议不落库**：在回复中列出分类思路，却未在输出目录真正构建可验证、可交接的文件层级；
2. **凭文件名臆造元数据与越界回答**：面对缺失年份/DOI 的资料或超出原文范围的检索问题强行补全，造成书目污染与事实幻觉；
3. **去重与重命名不可逆**：同名不同版本直接覆盖或误删旧版预印本，事后既无法核对原文件哈希，也无法追踪正式版取代预印本的演进脉络。

因此，构建一个兼具**确定性文件系统操作、证据驱动元数据索引、无环版本血缘校验与诚实异常分诊**的离线 Skill，对课题组资料复现与知识沉淀具有直接且可复用的工程价值。

## 二、好作品：模块化架构、核心流程与适用边界

本作品采用独立干净室包结构 `wenxian_curator`（6 个职责正交的 Python 模块）配合精炼中文 `SKILL.md` 与 4 份按需披露的中文规范文档，全部可选解析库（`fitz`、`pypdf`、`docx`、`openpyxl`）均实施受保护导入并提供纯标准库降级解析，离线、零外网依赖且重复运行幂等。

### 核心三步闭环

1. **确定性盘点与非破坏落库（`cli/wenxian_cli.py inspect`）**：
   - 递归扫描 `/input`（全程只读），逐文件计算完整 SHA-256、读取权限与多格式正文（含 PDF/DOCX/XLSX/BibTeX/sidecar JSON/多编码文本）；
   - 按 `sidecar > case.json > bibtex > 原文显式字段 > 文件名低置信度线索` 四级溯源补全元数据，缺失字段严格保持 `null` 并入账 `unknown_fields`；
   - 基于完整字节 SHA-256 建立精确重复簇，联合 DOI、arXiv 号、管理员版本说明与标题作者相似度构建版本血缘图，并通过 **Kahn 拓扑排序**严格证明图无环（`dag_acyclic = true`）；
   - 将全部文件非破坏复制到 `/app/output/organized_library/`（`authoritative/`、`superseded/`、`duplicates/`、`metadata_bib/`、`quarantine/`；亦支持 `case.json` 指定 `library/<type>/<year>/` 层级），回读核验每份副本 SHA-256 零失配，遇同名冲突自动追加 `__<sha8>` 绝不覆盖，同时生成 `canonical-catalog.csv`、`rename-dedup-plan.json`、`version-lineage.json`、`rollback-manifest.json` 及工作区摘要 `/app/work/library_dossier.md` 与逐字摘录 `/app/work/verbatim_excerpts.txt`。
2. **证据综述与契约直写**：Agent 精读工作简报与逐字摘录，撰写中文综合修复报告 `/app/output/library-repair-report.md` 与覆盖运行时 `output_contract` 全部顶层键的 `/app/output/result.json`；若含工单检索问答，逐条绑定原文定位并对其超范围问题如实标 `insufficient_evidence`。
3. **非阻塞终检与 22 KB 体积守卫（`cli/wenxian_cli.py audit --autofix`）**：核验 `case_id`、全量文件覆盖、落库磁盘 SHA-256、DAG 无环、逐字引文匹配与零宿主路径泄露，并在 `result.json` 超过 `22,528` 字节时执行无损压缩；全程不覆盖已写实质内容、不将正常状态误降级为 `partial`，恒返回退出码 `0`。

### 适用边界

- **适用**：多格式混合科研文献与数据资料库的离线分类、受控标签生成、规范重命名、精确去重、版本血缘管理、损坏/扫描件分诊及基于原文件的检索核对。
- **不适用**：联网检索 Crossref/PubMed 外部书目库、对加密 PDF 执行口令破解、或伪造无文本层扫描件的 OCR 正文（本 Skill 仅诚实识别并转入隔离恢复队列）。

## 三、好效果：离线多场景自检与沙盒复现验证

与未加载本 Skill 的基础通用 Agent（需反复手写临时脚本做哈希与拷贝、易在 PDF/编码异常处中断或遗漏回滚清单与超范围拒答）相比，加载 `wenxian-archive-curator` 后，确定性盘点、多格式抽取、血缘无环校验与 SHA-256 逐字节落库可在单次 CLI 调用内一次完成，使推理预算集中于证据复核、工单问答与高质量报告交付。

- **五场景离线单元测试（`cli/wenxian_cli.py selftest`）**：覆盖 9 文件多格式混合库（真实含文本 PDF、无文本扫描件 PDF、加密 PDF、截断损坏 PDF、DOCX 管理员说明、BibTeX、精确副本、0 字节空表及幂等二次重跑）、缺失输入目录、空 `case.json`、同名冲突与 Windows 保留名 `CON.md` 规避，以及 `>30 KB` 超长 `result.json` 无损压缩至 `<= 22,528 B` 且保持 `status="answered"`，全部 5 项均通过。
- **三态冒烟与本地沙盒回放验证**：在 `samples/glacial_hydrology_archive/`（9 文件高寒冰川水文合成样例，含正式版/预印本 v1、精确镜像副本、管理员版本备忘录、BibTeX、sidecar JSON、径流 CSV、畸形 JSON、0 字节日志及 3 道含超范围拒答的工单问答）上完成完整三态测试与多轮沙盒回放，实现 `9/9` 文件全覆盖、`9/9` 副本 SHA-256 零失配、DAG 无环、逐字引文 100% 回查命中及 `result.json <= 22,528 B`。
