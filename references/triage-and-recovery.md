# 异常文件隔离分诊、幂等落库与可逆回滚规范

## 1. 多格式安全读取与无第三方依赖兜底

工具采用“可选解析库保护导入 + 纯标准库兜底”的双层容错机制：

- **PDF**：校验 `%PDF-` 文件头与 `/Encrypt` 加密字典；依次尝试 `fitz`（PyMuPDF）、`pypdf`、`pdftotext` CLI 与纯 Python `zlib` 内容流（`Tj`/`TJ`）解析器。精确区分四类健康态：`healthy_text`（有效含文本）、`scanned_no_text`（有效 PDF 但零文本操作符）、`encrypted_pdf`（加密拒破）、`corrupt_pdf`（头损坏或截断）。
- **Office 文档（`.docx`/`.xlsx`）**：受保护导入 `python-docx`/`openpyxl`，缺失时自动回退至标准库 `zipfile + xml.etree.ElementTree` 读取正文、表格与共享字符串表；损坏 ZIP 归类为 `corrupt_archive`。
- **文本与 JSON/BibTeX**：依次尝试 `utf-8-sig`、`utf-8`、`gb18030`、`big5`、`cp1252`，自动兼容中文编码差异并记录回退编码；解析失败的 JSON 标为 `corrupt_json`。
- **路径脱敏**：所有异常诊断信息在落盘前统一剥离宿主绝对路径，确保日志与 `result.json` 零本地路径泄露。

## 2. 八类隔离态与标准恢复建议

| 健康态 (`health_status`) | 自动分桶 | 禁止行为 | 建议恢复操作 (`recovery_action`) |
|---|---|---|---|
| `corrupt_pdf` | `quarantine/` | 禁止凭文件名伪造摘要或页数 | 从出版商或上游原始备份重新获取并验证 `%PDF` 文件头与页面流 |
| `corrupt_json` | `quarantine/` | 禁止猜测缺失键值 | 修复畸形 JSON 语法或由权威书目源重新导出 sidecar |
| `corrupt_archive` | `quarantine/` | 禁止强行拼凑乱码 | 重新获取完好 `.docx`/`.xlsx` 压缩包 |
| `encrypted_pdf` | `quarantine/` | 禁止尝试口令破解 | 向版权/课题组负责人获取授权解密副本 |
| `empty_file` | `quarantine/` | 禁止按表头模板补造数据行 | 用仪器原始导出或归档源替换 0 字节占位文件 |
| `scanned_no_text` | `quarantine/` | 禁止编造 OCR 识别正文 | 对核验副本运行离线 OCR 工具（`ocr-tool`）确认文本层后再入库 |
| `permission_denied` | 仅记录跳过 | 禁止静默忽略文件 | 修正源文件读权限后重新运行整理命令 |
| `symlink_skipped` | 仅记录跳过 | 禁止自动跟随外部符号链接 | 人工核验链接目标并将实体文件拷入工作区 |

## 3. 逐字节验证、幂等重跑与回滚清单

1. **逐字节回读核验**：每份落库副本写入 `/app/output/organized_library/` 后立即重新计算目标文件 SHA-256，与源文件完整哈希比对，记录 `copies_verified` 与 `sha_mismatches`（要求 `sha_mismatches == 0`）。
2. **严格幂等性**：对同一输出目录重复执行 `inspect` 时，若规范目标文件已存在且 SHA-256 完全一致，直接记为 `already_present` 并跳过重复写盘；输出目录文件数与目录结构保持不变。
3. **一键可逆回滚**：`/app/output/rollback-manifest.json` 明确记录 `inputs_modified: false`、所有新建输出副本清单（`created_files` 含源路径、目标路径与 SHA-256）以及新建目录列表（`created_dirs`）。回滚时只需按清单删除新建输出副本并按路径深度逆序清理空目录，原始 `/input` 全程零改动。
