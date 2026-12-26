# 分类体系、受控标签与四级元数据溯源规范

## 1. 资料目录分层与受控文档类型

本工具采用 OAIS 风格非破坏整理结构，默认在 `/app/output/organized_library/` 下建立五个语义分桶；若运行时 `case.json` 显式声明 `hierarchy.root = "library"`，则自动切换至 `library/<document_type>/<year>/` 与 `library/archive/{duplicates,versions}/`。

| 受控类型 (`document_type`) | 核心判定依据 | 默认落库分桶 |
|---|---|---|
| `journal_article` | sidecar/case.json 正式声明、期刊名/正式 DOI、`Abstract + Methods/Results/References` 结构 | `authoritative/` |
| `review` | 标题或文件名含 `review`/`survey`/`meta-analysis`/`综述`（不因正文出现 `peer reviewed` 误判） | `authoritative/` |
| `preprint` | 预印本 DOI 前缀（`10.1101/`、`10.48550/` 等）、arXiv/bioRxiv/EGUsphere 标识或显式 `preprint`/`v1` 标记 | 有正式版时归 `superseded/`，否则 `authoritative/` |
| `conference_paper` | 标题/文件名或元数据声明含 `conference`/`proceedings`/`workshop`/`会议论文` | `authoritative/` |
| `thesis` | 标题/文件名或元数据含 `thesis`/`dissertation`/`学位论文` | `authoritative/` |
| `supplement` | 标题/文件名或显式声明含 `supplement`/`supporting information`/`附录`（不扫正文避免误判） | `authoritative/` |
| `dataset` | `.csv`/`.tsv`/`.xlsx` 或显式数据集标识（Zenodo/Figshare/Dryad） | `authoritative/` |
| `admin_note` | 管理员版本说明、变更备忘录（`admin`/`version_note`/`curation_memo` 等） | `authoritative/` |
| `metadata_record` | `.bib` 参考文献库或 `.meta.json`/`.metadata.json`/`.sidecar.json` 伴随元数据 | `metadata_bib/` |
| `scan` | 有效 PDF 或光栅图像但无可提取文字层 | `quarantine/` |
| `unclassified` | 损坏/截断文件、加密 PDF、0 字节文件、无权限或缺乏可核验证据 | `quarantine/` |

## 2. 证据加权与置信度映射

每个文件都会记录完整的 `classification_evidence` 列表，按权重降序择优：

- **高置信度（`high`，权重 ≥ 80）**：健康态异常隔离（95）、BibTeX/sidecar 结构化元数据（92）、管理员版本备忘录（88）、表格数据扩展名（86）、sidecar/case.json 显式类型声明（100）、原文显式 `Document Type:` 标签（85）、无文本层扫描件确认（85）。
- **中置信度（`medium`，权重 45–79）**：预印本 DOI/arXiv 号（78）、预印本仓储标识（72）、文件名/标题显式类型词（64–70）、学术论文正文结构或期刊字段（44–58）。
- **低置信度（`low`，权重 < 45）**：仅凭扩展名兜底（20）或无强信号回退（10）。

## 3. 四级元数据溯源与“未知保持 `null`”铁律

针对 `title`、`authors`、`year`、`journal`、`doi`、`arxiv_id`、`version_label` 逐字段按以下顺序取首个可证实值，并在 `provenance` 中逐项标注来源与置信度：

1. **伴随 sidecar（`high`）**：支持同目录或跨目录（如 `meta/`、`bib_records/`）通过显式 `target_file`、精确文件名、去后缀词干或词元对齐绑定至主文件。
2. **`case.json` 显式元数据（`high`）**：读取 `metadata`、`documents`、`files_metadata` 等字段。
3. **语料库 BibTeX（`high`）**：通过 DOI 精确匹配或规范化标题词元交并比（≥ 0.55）回溯 `.bib` 条目。
4. **原文显式文本（`medium`）**：仅提取显式键值标签（`Title:`、`Authors:`、`Journal:`、`Year:`、`DOI:`、`# 标题`），不随意把正文首句当标题。
5. **文件名线索（`low`）**：仅提取年份、年份前非停用词单作者及非泛化标题词；**严禁**凭 DOI 前缀反推期刊名，**严禁**从文件名捏造完整作者名单，缺失字段一律保持 `null` 并写入 `unknown_fields`。

## 4. 受控标签归一与安全命名规则

- **防标签爆炸**：每篇资料输出 `3–6` 个受控标签，覆盖受控文档类型、版本角色（`version-of-record`/`preprint`/`revised-version`）、年份与 DOI 索引态或隔离健康态；同义词统一折叠（如 `pre-print`/`预印本` → `preprint`，`formal version`/`正式版` → `version-of-record`）。
- **命名模板与降级**：优先遵循 `case.json` 的 `naming_template`，默认按 `<year>_<first_author>_<short_slug>_<variant><ext>` 生成；缺失值降级为 `nd`/`anon`/`untitled`。执行 Unicode NFC 规范化、非法字符替换为 `-`、规避 Windows 保留名（`CON`/`PRN`/`AUX`/`NUL`/`COM1-9`/`LPT1-9` 加前缀 `_`）以及 UTF-8 字节安全截断。
