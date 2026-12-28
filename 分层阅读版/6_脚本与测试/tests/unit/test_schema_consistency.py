# ── 文件说明 ────────────────────────────────────────────────
# 所在层：测试代码（单元测试 + 集成测试）
# 干什么：建表 SQL 与 ORM 枚举的一致性检查。
# ────────────────────────────────────────────────────────────
"""建表 SQL 与 ORM 枚举的一致性检查。

背景（本项目真实踩到的坑）：
`app/db/sql/001_schema.sql` 把枚举列声明成中文值
（`state ENUM('候选','待审核',...)`），而 SQLAlchemy 的 `Enum(PythonEnum)`
默认**存枚举成员名**（`CANDIDATE`/`PUBLISHED`）。两边口径不一致时：

- SQLite 上能跑（VARCHAR 不校验），所以单测和本地联调都发现不了；
- MySQL 8 严格模式下写入 `CANDIDATE` 会报 1265 Data truncated，
  所有带枚举列的表（knowledge_units / documents / messages / kg_nodes …）全部写不进去。

修复方式：给每个枚举列加 `values_callable=lambda x: [e.value for e in x]`
（或统一用 `app.models.orm.base.enum_column()` 工厂函数创建）。
修好后把下面 `test_orm_enum_persists_chinese_value` 的 xfail 标记去掉即可。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from sqlalchemy import text

from app.models.enums import (
    AssessmentStatus,
    DocType,
    DocumentStatus,
    KUState,
    MessageRole,
    MessageStatus,
    NodeType,
    QuestionType,
    RelationType,
)
from app.models.orm.knowledge_unit import KnowledgeUnit

ROOT = Path(__file__).resolve().parents[2]
SQL_FILE = ROOT / "app" / "db" / "sql" / "001_schema.sql"

# 建表 SQL 里的「列名 -> Python 枚举」对照，用于逐列比对取值集合
COLUMN_TO_ENUM = {
    ("users", "role"): None,  # users.role 在 ORM 里是 String，不参与比对
    ("documents", "doc_type"): DocType,
    ("documents", "status"): DocumentStatus,
    ("knowledge_units", "state"): KUState,
    ("messages", "role"): MessageRole,
    ("messages", "status"): MessageStatus,
    ("kg_nodes", "node_type"): NodeType,
    ("kg_edges", "relation"): RelationType,
    ("assessments", "question_type"): QuestionType,
    ("assessments", "status"): AssessmentStatus,
}

_ENUM_PATTERN = re.compile(r"^\s*(\w+)\s+ENUM\((.*?)\)", re.IGNORECASE | re.MULTILINE)


def _parse_sql_enums() -> dict[tuple[str, str], set[str]]:
    """从建表 SQL 里解析出 (表名, 列名) -> 允许的取值集合。"""
    content = SQL_FILE.read_text(encoding="utf-8")
    result: dict[tuple[str, str], set[str]] = {}
    current_table = ""
    for line in content.splitlines():
        table_match = re.search(r"CREATE TABLE(?: IF NOT EXISTS)?\s+`?(\w+)`?", line, re.IGNORECASE)
        if table_match:
            current_table = table_match.group(1)
        enum_match = _ENUM_PATTERN.match(line)
        if enum_match and current_table:
            column = enum_match.group(1)
            values = {item.strip().strip("'\"") for item in enum_match.group(2).split(",")}
            result[(current_table, column)] = values
    return result


def test_sql_enum_values_match_python_enum() -> None:
    """建表 SQL 里每个枚举列的取值必须和 Python 枚举的 value 完全一致。"""
    sql_enums = _parse_sql_enums()
    assert sql_enums, "未能从 001_schema.sql 解析出任何 ENUM 列，检查解析逻辑"

    for key, enum_cls in COLUMN_TO_ENUM.items():
        if enum_cls is None:
            continue
        assert key in sql_enums, f"建表 SQL 缺少枚举列 {key}"
        python_values = {member.value for member in enum_cls}
        assert sql_enums[key] == python_values, (
            f"{key} 的 SQL 取值 {sorted(sql_enums[key])} 与 {enum_cls.__name__} "
            f"的 value {sorted(python_values)} 不一致"
        )


def test_orm_enum_persists_chinese_value(db_session) -> None:
    """ORM 落库时应写入枚举的 value（中文），而不是成员名。"""
    unit = KnowledgeUnit(
        document_id=1,
        name="黑盒测试",
        page_no=1,
        anchor="p1-s1-aaaaaaaa",
        state=KUState.CANDIDATE,
    )
    db_session.add(unit)
    db_session.flush()

    raw = db_session.execute(text("SELECT state FROM knowledge_units")).scalar()
    assert raw == KUState.CANDIDATE.value, f"期望落库「候选」，实际落库 {raw!r}"
