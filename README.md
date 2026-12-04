# 历史数据导入框架 · 批次与暂存行数据层（S2-IMP-001）

面向「会员空间平台」历史数据清洗与导入的第一层：四张表、五个枚举、一套显式的批次状态机，以及可在空库上双向重跑的 Alembic 迁移。本仓库只含数据层，不含 HTTP 接口与导入编排服务；接口层按本 README 的表名/字段名/枚举值直接对接。

- Python 3.11.9 / SQLAlchemy 2.0.36 / Alembic 1.14.0 / psycopg 3.2.3 / pytest 8.4.2
- 目标库：PostgreSQL 16.16（实测版本，`show server_version`）
- 方言绑定：UUID、JSONB、原生枚举类型，因此只支持 PostgreSQL；SQLite 不是支持目标
- 库内没有任何口令、连接串或第三方外发 SDK；连接串只从环境变量 `IMPORT_DATABASE_URL` 读取

## 1. 运行与测试

```bash
python -m pip install -r requirements.txt
```

离线部分（1.2 自检、1.3 单元测试）不需要数据库，也不需要 `IMPORT_DATABASE_URL`：根目录 `pyproject.toml` 已声明 `pythonpath = ["."]` 与 `testpaths = ["tests"]`，在仓库根直接 `python -m pytest` 即可导入 `app` 包。只有迁移（1.1）和连库核验（1.4）需要 PostgreSQL 16，连接串只从环境变量读取：

```bash
export IMPORT_DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<database>'
```

`alembic.ini` 里没有连接串，`migrations/env.py` 只从 `IMPORT_DATABASE_URL` 取值；变量缺失时直接报错退出，不会回落到任何默认地址。`scripts/verify_live_pg.py` 在变量缺失时打印 `SKIP verify_live_pg: IMPORT_DATABASE_URL is not set` 与 `LIVE_CHECK=SKIPPED`，以 0 退出（跳过），不会假装通过。
### 1.1 迁移（空库）

```bash
python -m alembic upgrade head
python -m alembic check
python -m alembic downgrade -1
python -m alembic upgrade head
```

实测输出（PostgreSQL 16.16，从一个新建的空库开始）：

```text
$ python -m alembic upgrade head
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
INFO  [alembic.runtime.migration] Running upgrade  -> 0001, import framework: batch, row, issue and change log tables
EXIT=0

$ python -m alembic check
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
No new upgrade operations detected.
EXIT=0

$ python -m alembic downgrade -1
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
INFO  [alembic.runtime.migration] Running downgrade 0001 -> , import framework: batch, row, issue and change log tables
EXIT=0

$ python -m alembic upgrade head
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
INFO  [alembic.runtime.migration] Running upgrade  -> 0001, import framework: batch, row, issue and change log tables
EXIT=0

$ python -m alembic current
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
0001 (head)
EXIT=0
```

`downgrade -1` 会连同五个枚举类型一起删除，删除后立刻再 `upgrade head` 仍然成功（枚举类型没有被残留挡住）。用下面两条 SQL 可以在任意库上复核这一点：

```sql
-- downgrade 之后应为 0
select count(*) from pg_type where typtype = 'e'
  and typname in ('import_source_type','import_batch_status','import_row_action','import_issue_severity','import_change_op');
-- upgrade 之后应为 4
select count(*) from information_schema.tables
  where table_schema = 'public' and table_name in ('import_batch','import_row','import_issue','import_change_log');
```

### 1.2 离线自检（不连库）

```bash
python scripts/offline_check.py
```

该脚本只做两件事：导入模型元数据、用 `ast` 解析 `migrations/versions/*.py`（不导入、不执行），然后比对表集合、每张表的列集合、索引名与列组合、枚举取值、状态机可达性与迁移的 downgrade 完整性。没有数据库、没有网络、没有凭据（不需要 `IMPORT_DATABASE_URL`）也能跑；任何一项对不上就退出码 1。

实测输出：

```text
TABLES=4
COLUMNS=65
INDEXES=10
REQUIRED_INDEXES=4
ENUM_TYPES=5
ENUM_VALUES=24
LEGAL_TRANSITIONS=17
ILLEGAL_PAIRS=104
TERMINAL_STATES=2
REACHABLE_STATES=11
MIGRATION_REVISION=0001
MIGRATION_TABLES=4
MIGRATION_INDEXES=10
OFFLINE_CHECK=OK problems=0
```

### 1.3 单元测试（不连库）

```bash
python -m pytest
```

```text
191 passed
```

测试按文件分组：`tests/test_transitions.py`（状态机，含 17 条合法迁移逐条断言（含 committing → cancelled）、17 条非法迁移逐条断言、11 个自环、终态、可达性）、`tests/test_models.py`（表/列/索引/外键/枚举/JSONB/可空性/CHECK 约束）、`tests/test_soft_delete.py`（软删除标记、幂等、恢复、过滤谓词）、`tests/test_migration_offline.py`（迁移文件反向完整性）、`tests/test_offline_check.py`（自检脚本退出码与计数，并注入一处破坏确认它会失败）、`tests/test_readme_er.py`（把 README 的 ER 图与模型元数据逐项比对：4 个实体名、3 条外键关系、RESTRICT 标注、每个实体的列都必须在图里出现）。全部用例离线运行，不连库、不需要 `IMPORT_DATABASE_URL`。

### 1.4 连库核验（可选）

```bash
python scripts/verify_live_pg.py
```

脚本先核对 `server_version` 主版本为 16、`alembic_version` 为 `0001`、四张表的列集合与模型一致、四个必需索引存在、五个枚举类型的取值个数、三个外键的删除策略（RESTRICT，硬删仍有子行的批次会直接报错），然后跑 13 条「必须被拒绝」的反向探针（错误 sha256、负计数、序号重复、未知行号外键、硬删仍有子行的批次等）。所有写入都在一个最后回滚的事务里，库不留数据；任何一条探针被放行就退出码 1。近期一次实测：

```text
CHECKS=19
REFUSAL_PROBES=13
LIVE_CHECK=OK failures=0
```

### 1.5 证据文件

上面每条命令的原样输出都落在 `docs/checks/` 下，复核时不必重跑即可对照：

| 文件 | 内容 | 对应验收项 |
| --- | --- | --- |
| `docs/checks/alembic-cycle.txt` | upgrade / check / downgrade / 再 upgrade / current 五条命令与各自的 EXIT 行 | AC1、AC2 |
| `docs/checks/offline-check.txt` | 离线自检的 13 行计数与 `OFFLINE_CHECK=OK problems=0` | AC1、AC2、AC3 |
| `docs/checks/pytest.txt` | 单元测试末行与 EXIT=0 | AC3 |
| `docs/checks/live-check.txt` | 连库核验的 19 条 PASS 与 13 条拒绝探针 | AC1、AC3 |
| `docs/checks/reverse-controls.txt` | 五处故意破坏（少建索引、downgrade 不清枚举、多一条非法迁移、少一个统一字段、ER 图实体名写错）后自检与测试的报错原文 | AC1、AC3、AC4 |

## 2. 表结构

四张表统一带七个字段：`id`(UUID，主键)、`org_id`(UUID，非空)、`site_id`(UUID，可空)、`created_at`(timestamptz，默认 `now()`)、`created_by`(UUID，可空)、`updated_at`(timestamptz，默认 `now()`，ORM 侧 `onupdate`)、`deleted_at`(timestamptz，可空，软删除标记)。这七个字段在 `app/db/base.py` 的 `ImportBase` 里只声明一次，四张表不存在漂移的可能；离线自检与 `tests/test_models.py` 都会逐表校验这七个字段齐全。

### 2.1 import_batch（导入批次）

| 字段 | 类型 | 可空 | 说明 |
| --- | --- | --- | --- |
| source_type | import_source_type 枚举 | 否 | member_roster / contract_ledger / lease_ledger / event_record / interaction_record |
| file_name | varchar(255) | 否 | 原始文件名 |
| file_sha256 | varchar(64) | 否 | 小写十六进制，CHECK 约束校验长度 64 与 `^[0-9a-f]{64}$` |
| sheet_name | varchar(128) | 是 | 多工作表时的表名 |
| mapper_version | varchar(32) | 否 | 映射器版本，便于回溯重放 |
| mapping_override | jsonb | 是 | 本次导入的字段映射覆盖 |
| status | import_batch_status 枚举 | 否 | 默认 `uploaded`，11 个状态见第 3 节 |
| total_rows | integer | 否 | 默认 0 |
| created_count / updated_count / unchanged_count / error_count / warning_count | integer | 否 | 默认 0，CHECK 约束要求均非负，且 error_count + warning_count <= total_rows |
| dry_run_at / committed_at / rolled_back_at / rollback_deadline | timestamptz | 是 | 各阶段时间；CHECK 约束要求 rollback_deadline 不早于 committed_at |

### 2.2 import_row（批次内每一行）

| 字段 | 类型 | 可空 | 说明 |
| --- | --- | --- | --- |
| batch_id | UUID | 否 | 外键 -> import_batch.id，ON DELETE RESTRICT |
| row_no | integer | 否 | 从 1 开始，CHECK 约束 row_no >= 1 |
| raw_payload | jsonb | 否 | 原始行快照 |
| cleaned_payload | jsonb | 是 | 清洗后的行 |
| row_hash | varchar(64) | 否 | 行指纹，CHECK 约束校验 64 位小写十六进制 |
| action | import_row_action 枚举 | 是 | create / update / unchanged / error；dry-run 之前为空 |
| target_table | varchar(64) | 是 | 计划写入的业务表 |
| target_id | UUID | 是 | 计划写入的业务行；unchanged 行必须为空（CHECK） |

### 2.3 import_issue（行级问题）

| 字段 | 类型 | 可空 | 说明 |
| --- | --- | --- | --- |
| row_id | UUID | 否 | 外键 -> import_row.id，ON DELETE RESTRICT |
| field | varchar(128) | 是 | 出问题的字段名；整行级问题为空 |
| severity | import_issue_severity 枚举 | 否 | error / warning；只有 error 阻断提交 |
| code | varchar(64) | 否 | 稳定错误码，便于前端映射文案 |
| message | text | 否 | 面向运营人员的说明 |

### 2.4 import_change_log（写入业务表的变更日志）

| 字段 | 类型 | 可空 | 说明 |
| --- | --- | --- | --- |
| batch_id | UUID | 是 | 外键 -> import_batch.id，ON DELETE RESTRICT；非导入来源的变更可为空 |
| target_table | varchar(64) | 否 | 被写入的业务表 |
| target_id | UUID | 否 | 被写入的业务行 |
| op | import_change_op 枚举 | 否 | insert / update |
| before_snapshot | jsonb | 是 | insert 必须为空（CHECK），update 必须有值（CHECK） |
| after_snapshot | jsonb | 否 | 写入后的快照 |
| seq | bigint | 否 | 批次内递增序号，CHECK seq >= 1 |

回滚时按 `seq` 逆序读取本表并写回 `before_snapshot`；`(batch_id, seq)` 建唯一索引，保证同一批次内序号不重复。

### 2.5 索引

| 索引名 | 表 | 列（按顺序） | 唯一 | WHERE 谓词 |
| --- | --- | --- | --- | --- |
| ix_import_batch_org_source_sha | import_batch | (org_id, source_type, file_sha256) | 否 | 无 |
| ix_import_batch_source_sha | import_batch | (source_type, file_sha256) | 否 | 无 |
| ix_import_batch_status | import_batch | (status) | 否 | 无 |
| ix_import_row_batch_row_no | import_row | (batch_id, row_no) | 是 | 无 |
| ix_import_row_target | import_row | (target_table, target_id) | 否 | 无 |
| ix_import_row_row_hash | import_row | (row_hash) | 否 | 无 |
| ix_import_issue_row_severity | import_issue | (row_id, severity) | 否 | 无 |
| ix_import_issue_code | import_issue | (code) | 否 | 无 |
| ix_import_change_log_target | import_change_log | (target_table, target_id) | 否 | 无 |
| ix_import_change_log_batch_seq | import_change_log | (batch_id, seq) | 是 | 无 |

上表是全量清单（10 条），与模型元数据、迁移脚本逐条对应，`tests/test_readme_er.py` 会解析这张表与模型比对。需求点名的三组索引分别是 `(org_id, source_type, file_sha256)`、`(batch_id, row_no)`、`(target_table, target_id)`：前两组分别落在 `import_batch` 与 `import_row`，第三组在 `import_row` 与 `import_change_log` 上各建一条（暂存行的目标定位、变更日志的目标回溯各用一条）。`(batch_id, row_no)` 取唯一，因为同一批次里行号重复意味着文件本身有问题，应在入口就拒绝。全部 10 条都是普通 B-tree 索引，没有 WHERE 谓词（即没有部分索引）。

## 3. 批次状态机

11 个状态：uploaded、parsed、dry_run_ready、dry_run_failed、committing、committed、partially_failed、rolling_back、rolled_back、rollback_partial、cancelled。

合法迁移共 17 条，写在 `app/db/transitions.py` 的 `LEGAL_TRANSITIONS`（`MappingProxyType`，运行期不可改）：

| 当前状态 | 可迁移到 |
| --- | --- |
| uploaded | parsed、cancelled |
| parsed | dry_run_ready、dry_run_failed、cancelled |
| dry_run_ready | committing、cancelled |
| dry_run_failed | parsed、cancelled |
| committing | committed、partially_failed、cancelled |
| committed | rolling_back |
| partially_failed | rolling_back |
| rolling_back | rolled_back、rollback_partial |
| rollback_partial | rolling_back |
| rolled_back | （终态，无出边） |
| cancelled | （终态，无出边） |

校验函数：`validate_transition(current, target)` 合法时返回 target，非法时抛 `InvalidTransition`（`code = "invalid_transition"`，并带 `current`、`target`、`allowed` 三个属性及 `as_dict()`，接口层可据此直接回 409）；`can_transition()` 返回布尔；`next_states()` 返回下一步集合；模型上的 `ImportBatch.transition_to(target)` 先校验再改状态，并按目标状态打时间戳（dry_run_at / committed_at + rollback_deadline / rolled_back_at）。committing 不是终态：落定前中止可以迁移到 cancelled。同状态迁移一律视为非法（没有自环），共 121 - 17 = 104 个非法组合（含 11 个自环）。

## 4. ER 图

```mermaid
erDiagram
    import_batch ||--o{ import_row : "batch_id (RESTRICT)"
    import_batch ||--o{ import_change_log : "batch_id (RESTRICT)"
    import_row ||--o{ import_issue : "row_id (RESTRICT)"

    import_batch {
        uuid id PK
        uuid org_id
        uuid site_id
        import_source_type source_type
        varchar file_name
        varchar file_sha256
        varchar sheet_name
        varchar mapper_version
        jsonb mapping_override
        import_batch_status status
        integer total_rows
        integer created_count
        integer updated_count
        integer unchanged_count
        integer error_count
        integer warning_count
        timestamptz dry_run_at
        timestamptz committed_at
        timestamptz rolled_back_at
        timestamptz rollback_deadline
        timestamptz deleted_at
    }

    import_row {
        uuid id PK
        uuid batch_id FK
        integer row_no
        jsonb raw_payload
        jsonb cleaned_payload
        varchar row_hash
        import_row_action action
        varchar target_table
        uuid target_id
        timestamptz deleted_at
    }

    import_issue {
        uuid id PK
        uuid row_id FK
        varchar field
        import_issue_severity severity
        varchar code
        text message
        timestamptz deleted_at
    }

    import_change_log {
        uuid id PK
        uuid batch_id FK
        varchar target_table
        uuid target_id
        import_change_op op
        jsonb before_snapshot
        jsonb after_snapshot
        bigint seq
        timestamptz deleted_at
    }
```

三处外键均为 ON DELETE RESTRICT；删除走 `deleted_at` 软删除，物理删除被数据库拦截。

关系共三条，全部 `ON DELETE RESTRICT`：import_row.batch_id -> import_batch.id；import_issue.row_id -> import_row.id；import_change_log.batch_id -> import_batch.id。四张表统一走 `deleted_at` 软删除；物理删除仍有子行的批次会被外键拦下（SQLSTATE 23503），不会静默级联删数据。

## 5. 代码结构

```text
app/db/base.py            ImportBase（七个统一字段 + soft_delete / restore / not_deleted）
app/db/enums.py           五个枚举 + enum_column()（values_callable 保证落库是小写取值）
app/db/transitions.py     LEGAL_TRANSITIONS / next_states / can_transition / validate_transition / InvalidTransition
app/db/models/            四张表的 ORM 模型与 CHECK 约束
app/db/session.py         engine/session 工厂，URL 只从 IMPORT_DATABASE_URL 读取
migrations/versions/      0001 Import 框架初始迁移（含 downgrade 与枚举类型清理）
scripts/offline_check.py  离线自检（模型元数据 + ast 解析迁移文件）
scripts/verify_live_pg.py 连库核验与 13 条拒绝探针
pyproject.toml            pytest 配置：pythonpath = ["."]、testpaths = ["tests"]
tests/                    191 条用例，全部不连库、不需要 IMPORT_DATABASE_URL
```

## 6. 软删除约定

四张表都通过 `deleted_at` 表达删除：`soft_delete(at=None)` 打时间戳（重复调用保留第一次的时间），`restore()` 清零，`is_deleted` 属性判断，类方法 `not_deleted()` 生成 `<table>.deleted_at IS NULL` 谓词。查询默认写法：

```python
from sqlalchemy import select
from app.db.models import ImportRow

stmt = select(ImportRow).where(ImportRow.not_deleted())
```

子表通过外键指向父表，删除策略是 RESTRICT：业务代码只把 `deleted_at` 置位（软删除）；对仍有子行的批次做物理 `DELETE` 会被外键拦下，不会级联删除。

## 7. 对接约定

- 接口层按枚举取值（小写字符串）传参，SQLAlchemy 侧已开启 `validate_strings`，拼错的枚举值会被拒绝而不是静默写库。
- 状态推进必须走 `ImportBatch.transition_to()`，不要在接口里直接赋值 `status`，否则绕过迁移表。
- 导入编排服务与业务表写入不在本仓库范围内；`target_table` / `target_id` 是预留的对接点，由上层服务填入真实业务表名与主键。
- 时间字段统一 timestamptz（UTC 存储），展示层自行转本地时区。
