# 精确哈希去重与无环版本血缘 DAG 规范

## 1. 完整字节 SHA-256 精确去重

- **判定前提**：仅对可读、非空（`file_bytes > 0`）且完整计算哈希（`sha_scope == "full"`）的文件执行精确重复聚类；超大截断哈希（`partial`）或损坏/0 字节文件不参与误合并。
- **确定性主本（Keeper）排序键**：同一 SHA-256 簇内严格按以下元组升序择一为主本，保证跨机器、跨重跑结果完全一致：
  1. 非隔离健康文件优先于隔离文件；
  2. 非备份/镜像目录（排除 `backups/`、`duplicates_raw/`、`mirror/`、`archive/` 等）优先；
  3. 非副本命名（排除含 `copy`、`backup`、`mirror`、`dup`、`(1)`、`副本` 等文件名）优先；
  4. 正式/修订版本角色优先于预印本与其他角色；
  5. 存在绑定 sidecar 元数据者优先；
  6. 目录层级更浅、路径更短且字典序更小者优先。
- **非破坏处置**：非主本副本完整保留其原始字节并复制到 `organized_library/duplicates/`（或 `library/archive/duplicates/`），在 `version-lineage.json` 中建立 `exact_duplicate_of` 有向边，严禁删除输入或覆盖主本。

## 2. 预印本、修订版与正式版血缘识别

对剔除精确副本与隔离项后的学术文档两两计算关联信号，满足任一强证据即以并查集归入同一工作簇（`VER-01`, `VER-02`, ...）：

1. **相同规范化 DOI**（去除尾随标点并转小写）；
2. **相同 arXiv/预印本编号**；
3. **管理员版本备忘录交叉引用**：解析 `admin_note` 正文中同时提及的文件名对，捕获跨版本取代说明；
4. **标题与作者联合匹配**：去停用词后标题词元 Jaccard ≥ 0.55（且第一作者不冲突），或同第一作者且标题 Jaccard ≥ 0.40。

### 权威版本排序与边语义

簇内将补充材料（`supplement`）单独挂接为 `supplement_of` 边，其余正文版本按 `formal (0) < revision (1) < preprint (2) < other (3)` 排序，同级再按是否具正式 DOI、是否有 sidecar、年份更新（更晚年份优先）及路径字典序决出唯一权威版（`authoritative`）：

- `superseded_by`：旧预印本/旧修订版 → 权威正式版（旧版本非破坏归档至 `organized_library/superseded/`）；
- `supplement_of`：补充材料 → 权威正式版；
- `exact_duplicate_of`：精确镜像副本 → 主本；
- `metadata_for`：伴随 `.meta.json` sidecar → 目标主文档。

## 3. Kahn 拓扑排序无环校验（DAG Invariant）

所有资产节点与四类有向边汇总后执行 Kahn 入度队列拓扑排序：

- 当且仅当访问节点数等于总节点数时，`dag_acyclic = true`，并将确定的 `topological_order` 写入 `version-lineage.json`；
- 若极端脏数据触发有向环，算法确定性断开未访问环内边并登记 `cycle_breaks` 与 `uncertainty`，确保交付血缘图严格满足无环不变式。

## 4. 命名冲突零覆盖保障

当两份内容不同（SHA-256 不同）的源文件映射到同一规范目标路径，或目标磁盘位置已存在不同内容的文件时，自动在扩展名前追加 `__<sha256前8位>`（极端情况再递增加数字后缀），将冲突原路径、提议路径、消解路径与原因写入 `conflicts`，杜绝任何静默覆盖。
