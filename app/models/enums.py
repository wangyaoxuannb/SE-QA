# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（枚举、实体方法与公共类型）
# 干什么：全局枚举定义。
# ────────────────────────────────────────────────────────────
"""【模型层】全局枚举定义。

KUState 是知识单元的生命周期状态，直接决定学生端能否检索到内容，
五态迁移规则见设计说明书 3.4 节「知识单元状态迁移图」，实现时不得放宽。
"""

from __future__ import annotations

from enum import Enum


class KUState(str, Enum):
    """知识单元状态（对应 knowledge_units.state）。

    迁移规则：
        候选 → 待审核：系统按文档整批提交；
        待审核 → 已发布：教师确认，且必填要素齐备；
        待审核 → 候选：教师退回，必须记录退回理由；
        已发布 → 已失效：必须由教师确认，系统只能提示；
        任意态 → 归档：学期结束后的冷数据。
    """

    CANDIDATE = "候选"
    PENDING_REVIEW = "待审核"
    PUBLISHED = "已发布"
    DEPRECATED = "已失效"
    ARCHIVED = "归档"


class DocumentStatus(str, Enum):
    """文档解析状态（对应 documents.status）。"""

    UPLOADED = "已上传"
    PARSING = "解析中"
    PARSED = "已解析"
    FAILED = "解析失败"


class MessageRole(str, Enum):
    """消息角色。"""

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


class MessageStatus(str, Enum):
    """回答消息状态（对应 messages.status）。"""

    GENERATING = "生成中"
    COMPLETED = "已完成"
    FAILED = "已失败"
    STOPPED = "已中止"


class UserRole(str, Enum):
    """用户角色（RBAC 的最小集合）。"""

    STUDENT = "学生"
    TEACHER = "教师"
    ASSISTANT = "助教"
    ADMIN = "管理员"


class DocType(str, Enum):
    """文档类型。"""

    TEXTBOOK = "教材"
    SLIDE = "课件"
    LAB = "实验指导"
    EXAM = "试题"
    TEMPLATE = "模板"
    SUBTITLE = "字幕"


class NodeType(str, Enum):
    """图谱节点类型（kg_nodes.node_type）。"""

    COURSE = "课程"
    CHAPTER = "章"
    SECTION = "节"
    UNIT = "知识单元"
    ELEMENT = "要素"
    TERM = "术语"


class RelationType(str, Enum):
    """图谱关系类型（kg_edges.relation）。"""

    PREREQUISITE = "先修"
    CONTAINS = "包含"
    BELONGS_TO = "属于"
    CONTRAST = "对比"
    CONFUSABLE = "易混"
    EXAMPLE = "示例"
    RELATED = "相关"


class RetrievalChannel(str, Enum):
    """三路召回通道。"""

    KEYWORD = "keyword"
    VECTOR = "vector"
    GRAPH = "graph"


class SSEEventType(str, Enum):
    """流式问答的事件类型（POST /api/chat 的 SSE 通道）。"""

    TOKEN = "token"
    CITATION = "citation"
    DONE = "done"
    ERROR = "error"
    STOPPED = "stopped"


class QuestionType(str, Enum):
    """测评题型。"""

    CHOICE = "选择"
    SHORT_ANSWER = "简答"
    CASE = "案例分析"
    UML = "UML设计"


class AssessmentStatus(str, Enum):
    """测评批改状态。"""

    PENDING = "待批改"
    GRADED = "已批改"


class AnswerDecision(str, Enum):
    """阈值判定结果（问答编排的分流点）。"""

    ANSWER = "作答"
    REFUSE = "拒答"          # maxScore < τ 或相关片段不足 2 条
    DEGRADED = "降级"        # 生成超时转检索摘要


class CacheNamespace(str, Enum):
    """缓存命名空间，避免不同业务键互相覆盖。"""

    RETRIEVAL = "retrieval"
    ANSWER = "answer"
    SESSION_CONTEXT = "session_ctx"
    KG_NEIGHBORS = "kg_neighbors"
    RATE_LIMIT = "rate_limit"
