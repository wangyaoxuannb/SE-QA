# ── 文件说明 ────────────────────────────────────────────────
# 所在层：服务层（service 业务逻辑）：所有业务流程都写在这一层
# 干什么：知识构建服务（对应设计的「知识构建服务 / 知识构建控制器」）。
# ────────────────────────────────────────────────────────────
"""【服务层】知识构建服务（对应设计的「知识构建服务 / 知识构建控制器」）。

流程：上传 → 解析 → 抽知识单元（候选）→ 切片 → 向量化 → 建索引 → 提交审核 → 发布。
状态机严格按 KUState：候选 → 待审核 → 已发布 → 已失效 → 归档。
解析与发布分离：解析只产生候选，发布必须经教师确认。

课程作业口径的简化（README「原型 vs 生产」已登记）：
- PDF 解析用 pypdf 抽纯文本（生产：版面分析 + 表格识别 + OCR）；
- 知识单元抽取按「章节标题正则」识别（生产：LLM 抽取 + 人工校对闭环）；
- 解析任务用进程内字典模拟队列（生产：Celery/RQ + Redis broker）；
- 「索引别名切换」用 data/index/alias.json 模拟（生产：ES/FAISS 的 alias API）。

分层纪律：本层只调用 repositories 协议方法，不出现 SQL；PDF 解析、路径拼接属
本层职责，向量读写一律经 VectorRepository / ChunkRepository。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.config import AppConfig
from app.core.exceptions import (
    AppError,
    ConflictError,
    InvalidFileError,
    NotFoundError,
    StateTransitionError,
)
from app.models.embedding.base import EmbeddingProvider
from app.models.enums import (
    DocType,
    DocumentStatus,
    KUState,
    NodeType,
    RelationType,
)
from app.models.orm.chunk import Chunk
from app.models.orm.document import Document
from app.models.orm.kg_edge import KgEdge
from app.models.orm.kg_node import KgNode
from app.models.orm.knowledge_unit import KnowledgeUnit
from app.models.schemas.document import DocumentOut, ParseTaskOut
from app.models.schemas.knowledge import KnowledgeUnitOut, PublishResult
from app.repositories.interfaces import (
    ChunkRepositoryProtocol,
    DocumentRepositoryProtocol,
    KnowledgeGraphRepositoryProtocol,
    KnowledgeUnitRepositoryProtocol,
    VectorRepositoryProtocol,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 状态机：五态迁移的唯一放行表
# 为什么写在本模块而不是复用 KnowledgeUnit.can_transition_to：
# 骨架里实体上的 can_transition_to / transition_to 仍为 pass（返回 None），
# 直接调用会被判成「非法迁移」。这里先按同一张表自己判，
# 等 entities 补实现后，只需把 _check_transition 换成委托调用。
# ---------------------------------------------------------------------------
_ALLOWED_TRANSITIONS: dict[KUState, tuple[KUState, ...]] = {
    KUState.CANDIDATE: (KUState.PENDING_REVIEW, KUState.ARCHIVED),
    KUState.PENDING_REVIEW: (KUState.PUBLISHED, KUState.CANDIDATE, KUState.ARCHIVED),
    KUState.PUBLISHED: (KUState.DEPRECATED, KUState.ARCHIVED),
    KUState.DEPRECATED: (KUState.ARCHIVED, KUState.PUBLISHED),
    KUState.ARCHIVED: (),
}

# 章节标题识别：第X章 / 第X节 / 1.2.3 三级编号 / 一、二级顿号标题
_HEADING_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*(第[一二三四五六七八九十百零\d]+[章节部分])\s*[、.．:：]?\s*(.{0,40})$"),
    re.compile(r"^\s*(\d+(?:\.\d+){0,3})\s*[、.．:：]?\s*(.{0,40})$"),
    re.compile(r"^\s*([一二三四五六七八九十]+)、\s*(.{0,40})$"),
)

# 单元「要素齐备度」的廉价代理指标：出现定义/示例/易错等信号词即加分
_ELEMENT_HINTS: tuple[str, ...] = ("定义", "是指", "指的是", "例如", "示例", "注意", "区别", "步骤", "优点", "缺点")


def _sha256(data: bytes) -> str:
    """计算 SHA-256（模块级私有工具，不属于服务类 API）。"""
    return hashlib.sha256(data).hexdigest()


def _make_anchor(page_no: int, seq: int, text: str) -> str:
    """生成原文锚点：p页码-s序号-内容指纹前 8 位（≤64 字符，与字段长度对齐）。"""
    digest = hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:8]
    return f"p{int(page_no)}-s{int(seq)}-{digest}"


def _extract_pages(file_path: str, page_limit: int) -> list[tuple[int, str]]:
    """用 pypdf 逐页抽文本，返回 [(页码, 文本)]，页码从 1 开始。

    pypdf 是纯 Python 实现、无系统依赖，符合「学生笔记本低配」的约束。
    抽不到文本层的页（扫描件）返回空串，由上层丢弃，不在这里抛错。
    """
    try:
        from pypdf import PdfReader  # 延迟导入：未安装时只影响解析，不影响服务启动
    except ImportError as exc:  # pragma: no cover
        raise InvalidFileError("未安装 pypdf，无法解析 PDF（pypdf not installed, run: pip install pypdf）") from exc

    pages: list[tuple[int, str]] = []
    try:
        reader = PdfReader(file_path)
        total = len(reader.pages)
        limit = total if page_limit <= 0 else min(total, int(page_limit))
        for index in range(limit):
            raw = reader.pages[index].extract_text() or ""
            pages.append((index + 1, _clean_text(raw)))
    except InvalidFileError:
        raise
    except Exception as exc:  # pypdf 的异常类型不稳定，统一包成业务异常
        raise InvalidFileError(f"PDF 解析失败（PDF parsing failed）: {exc}") from exc
    return pages


def _clean_text(text: str) -> str:
    """清洗抽取文本：压掉多空格与连续空行，保留段落分隔。"""
    normalized = text.replace("\u3000", " ").replace("\xa0", " ")
    normalized = re.sub(r"[ \t]+", " ", normalized)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def _split_text(text: str, size: int, overlap: int, min_len: int) -> list[str]:
    """按字符窗口切片，窗口间保留 overlap 个字符的重叠。

    中文场景按字符数切比按空白词切稳，且不需要额外依赖；
    优先在换行/句号处断开，避免把一句话劈成两半。
    """
    text = (text or "").strip()
    if not text:
        return []
    size = max(50, int(size))
    overlap = max(0, min(int(overlap), size // 2))
    pieces: list[str] = []
    start = 0
    length = len(text)
    while start < length:
        end = min(start + size, length)
        if end < length:
            # 回溯到最近的句读，最多回退 60 字，找不到就硬切
            window = text[start:end]
            cut = max(window.rfind("\n"), window.rfind("。"), window.rfind("；"))
            if cut > size // 2:
                end = start + cut + 1
        piece = text[start:end].strip()
        if len(piece) >= min_len or not pieces:
            # 极短尾巴（如只剩标点）直接并入上一块，避免产生噪声切片
            if piece:
                pieces.append(piece)
        elif pieces:
            pieces[-1] = f"{pieces[-1]}\n{piece}"
        if end <= start:
            break
        start = max(end - overlap, start + 1)
    return pieces


def _detect_heading(line: str) -> tuple[str, int] | None:
    """识别一行是否为章节标题，返回 (标题文本, 层级)；非标题返回 None。"""
    stripped = line.strip()
    if not stripped or len(stripped) > 60:
        return None
    for order, pattern in enumerate(_HEADING_PATTERNS, start=1):
        match = pattern.match(stripped)
        if match:
            number = match.group(1).strip()
            title = (match.group(2) or "").strip()
            text = f"{number} {title}".strip() if title else number
            return text, order
    return None


def _element_score(text: str) -> float:
    """估算单元要素齐备度（0~1），用于审核队列排序与「要素齐备」校验。"""
    hits = sum(1 for hint in _ELEMENT_HINTS if hint in (text or ""))
    return round(min(1.0, hits / 4.0), 2)


def _read_alias(alias_path: Path) -> dict[str, Any]:
    """读取索引别名文件（模拟版）；不存在或损坏时返回空字典。"""
    try:
        if alias_path.exists():
            return json.loads(alias_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("索引别名文件读取失败，按无别名处理: %s", alias_path)
    return {}


def _write_alias(alias_path: Path, payload: dict[str, Any]) -> None:
    """原子写入索引别名文件（先写临时文件再替换，避免半截文件）。"""
    alias_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = alias_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(alias_path)


def _check_transition(current: KUState, target: KUState) -> None:
    """按五态迁移表校验，非法迁移抛 StateTransitionError。

    刻意写成模块级私有函数而不是类方法：骨架里 KnowledgeBuildService 的方法清单
    已被用户锁定，不能在类上新增方法。状态机规则在「提交/审核/发布/下线/归档」
    五个入口都要用，因此抽到模块级复用，避免复制五遍后规则漂移。
    """
    allowed = _ALLOWED_TRANSITIONS.get(current, ())
    if target not in allowed:
        raise StateTransitionError(f"知识单元状态不能从「{current.value}」迁移到「{target.value}」（Invalid transition: {current.value} → {target.value}）")


def _switch_alias(index_dir: Path, alias_path: Path, version: str, vector_count: int, operator_id: int) -> bool:
    """模拟「索引别名切换」：备份当前索引 → 写 alias.json 指向新版本。

    FAISS 没有别名机制，单机原型的等价做法是：
    1) 把当前 index 文件快照到 versions/<旧版本>/，为 rollback 留退路；
    2) 把 alias.json 的 version 指向新版本，检索侧只认这个文件。
    生产（ES / Milvus）里「原子别名切换」由引擎提供，这段代码整体删除。
    """
    previous = _read_alias(alias_path)
    previous_version = str(previous.get("version") or "v0")
    try:
        index_dir.mkdir(parents=True, exist_ok=True)
        backup_dir = index_dir / "versions" / previous_version
        backup_dir.mkdir(parents=True, exist_ok=True)
        for item in index_dir.iterdir():
            # 只备份索引本体，不备份 alias.json 与 versions 目录本身
            if item.is_file() and item.suffix != ".json":
                shutil.copy2(item, backup_dir / item.name)
    except OSError as exc:
        logger.warning("索引快照备份失败（继续切换）: %s", exc)

    try:
        _write_alias(
            alias_path,
            {
                "alias": "seqa_index",
                "version": version,
                "switched_at": datetime.now().isoformat(timespec="seconds"),
                "operator_id": operator_id,
                "action": "publish",
                "vector_count": int(vector_count),
            },
        )
        return True
    except OSError as exc:
        logger.error("索引别名切换失败 version=%s: %s", version, exc)
        return False


def _to_unit_out(unit: KnowledgeUnit) -> KnowledgeUnitOut:
    """ORM → 视图 DTO（单元）。

    created_at 依赖数据库默认值，flush 后可能仍为 None，这里用当前时间兜底，
    避免 pydantic 校验把一次成功的写入报成失败。
    """
    return KnowledgeUnitOut(
        id=int(unit.id),
        document_id=int(unit.document_id),
        parent_id=unit.parent_id,
        chapter=unit.chapter,
        section=unit.section,
        name=unit.name,
        level=int(unit.level or 5),
        summary=unit.summary,
        page_no=int(unit.page_no or 0),
        anchor=unit.anchor,
        state=KUState(unit.state),
        element_score=float(unit.element_score or 0.0),
        created_at=unit.created_at or datetime.now(),
    )



class KnowledgeBuildService:
    """文档入库与知识单元生命周期管理。"""

    def __init__(
        self,
        document_repo: DocumentRepositoryProtocol,
        unit_repo: KnowledgeUnitRepositoryProtocol,
        chunk_repo: ChunkRepositoryProtocol,
        kg_repo: KnowledgeGraphRepositoryProtocol,
        vector_repo: VectorRepositoryProtocol,
        embedding: EmbeddingProvider,
        config: AppConfig,
    ) -> None:
        """注入仓库、嵌入模型与配置（切片参数、存储目录、同步页数阈值）。"""
        self._document_repo = document_repo
        self._unit_repo = unit_repo
        self._chunk_repo = chunk_repo
        self._kg_repo = kg_repo
        self._vector_repo = vector_repo
        self._embedding = embedding
        self._config = config

        # 解析参数预取
        self._pdf_dir = Path(config.pdf.storage_dir)
        self._page_limit = int(config.pdf.sync_page_limit)
        self._chunk_size = int(config.chunking.chunk_size)
        self._chunk_overlap = int(config.chunking.overlap)
        self._min_chunk_len = int(config.chunking.min_chunk_len)
        self._embed_batch = int(config.embedding.batch_size)

        # 索引目录与别名文件（原型用本地文件模拟「索引别名」）
        self._index_dir = Path(config.vector.index_dir)
        self._alias_path = self._index_dir / "alias.json"

        # 「任务队列」原型：进程内字典，重启即清空。生产换 Celery + Redis。
        self._parse_tasks: dict[int, ParseTaskOut] = {}
        # 页文本缓存：一次解析里 parse/extract/split 三次都要正文，缓存避免重复读盘。
        # 只在进程内有效，键为 document_id；文档被删时随重启自然清理。
        self._page_cache: dict[int, list[tuple[int, str]]] = {}

    # ---------- 上传与解析 ----------
    def upload_document(
        self,
        uploader_id: int,
        filename: str,
        content: bytes,
        *,
        title: str | None = None,
        doc_type: DocType = DocType.SLIDE,
        course_id: str | None = None,
    ) -> DocumentOut:
        """落盘 + 计算 checksum 去重 + 建 documents 记录（状态「已上传」）。"""
        # ---------- 1. 文件合规校验 ----------
        if not content:
            raise InvalidFileError("上传内容为空（Upload content is empty）")
        suffix = Path(filename).suffix.lower()
        allow_ext = [item.lower() for item in self._config.pdf.allow_ext]
        if suffix not in allow_ext:
            raise InvalidFileError(f"不支持的文件类型 {suffix or '(无扩展名)'}，仅允许 {', '.join(allow_ext)}（Unsupported file type; allowed: {', '.join(allow_ext)}）")
        max_bytes = int(self._config.pdf.max_size_mb) * 1024 * 1024
        if len(content) > max_bytes:
            raise InvalidFileError(f"文件超过 {self._config.pdf.max_size_mb}MB 上限（File exceeds {self._config.pdf.max_size_mb}MB limit）")

        # ---------- 2. 去重（秒传） ----------
        checksum = _sha256(content)
        existing = self._document_repo.get_by_checksum(checksum)
        if existing is not None:
            # 走 409 而不是静默返回旧文档：让前端能提示「这份课件已经在库里」
            raise ConflictError(f"该文件已存在（文档 id={existing.id}，标题：{existing.title}）（File already exists, document id={existing.id}, title: {existing.title}）")

        # ---------- 3. 落盘（本地磁盘，替代 MinIO） ----------
        # 用 checksum 前两位做子目录，避免单目录文件过多影响 ls 性能
        target_dir = self._pdf_dir / checksum[:2]
        target_path = target_dir / f"{checksum}{suffix}"
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            if not target_path.exists():
                target_path.write_bytes(content)
        except OSError as exc:
            raise InvalidFileError(f"文件落盘失败（Failed to save file）: {exc}") from exc

        # ---------- 4. 建文档记录 ----------
        document = self._document_repo.add(
            Document(
                title=(title or Path(filename).stem or "未命名文档")[:200],
                doc_type=doc_type.value if isinstance(doc_type, DocType) else str(doc_type),
                # 学期没有独立配置项（config.yaml 未定义），先固定为本学期；
                # 若要支持多学期，应加 pdf.semester 或 documents 上传表单字段
                semester="2026-2027-1",
                version=1,
                filename=filename[:255],
                file_path=str(target_path),
                checksum=checksum,
                file_size=len(content),
                page_count=0,
                course_id=course_id,
                status=DocumentStatus.UPLOADED.value,
                chunk_count=0,
                uploader_id=uploader_id,
            )
        )
        return DocumentOut(
            id=int(document.id),
            title=document.title,
            doc_type=DocType(document.doc_type),
            filename=document.filename,
            page_count=int(document.page_count or 0),
            chunk_count=int(document.chunk_count or 0),
            course_id=document.course_id,
            status=DocumentStatus(document.status),
            error_msg=document.error_msg,
            created_at=document.created_at or datetime.now(),
        )

    def parse_document(self, document_id: int) -> ParseTaskOut:
        """同步解析（≤ sync_page_limit 页）：抽文本 → 清洗 → 建知识单元与切片。"""
        document = self._document_repo.get(document_id)
        if document is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")
        # 解析中状态先落库：前端轮询列表页即可看到进度，不必等全部完成
        self._document_repo.update_status(document_id, DocumentStatus.PARSING.value)
        task = ParseTaskOut(document_id=document_id, stage="版面", progress=10)
        self._parse_tasks[document_id] = task

        try:
            # ---------- 1. 版面：抽页文本 ----------
            pages = _extract_pages(document.file_path, self._page_limit)
            if not pages or not any(text for _, text in pages):
                raise InvalidFileError("PDF 中没有可抽取的文本层（可能是扫描件，需 OCR）（No extractable text layer; likely a scanned page, OCR required）")
            self._page_cache[document_id] = pages
            task = ParseTaskOut(document_id=document_id, stage="表格", progress=30)
            self._parse_tasks[document_id] = task

            # ---------- 2. 抽取：识别章节标题，写候选单元 ----------
            task = ParseTaskOut(document_id=document_id, stage="抽取", progress=55)
            self._parse_tasks[document_id] = task
            units = self.extract_units(document_id)

            # ---------- 3. 切片：按单元归属切分，回填 chunk_count ----------
            task = ParseTaskOut(document_id=document_id, stage="切片", progress=80)
            self._parse_tasks[document_id] = task
            chunk_count = self.split_chunks(document_id)

            # ---------- 4. 收口：状态置已解析，回填页数与切片数 ----------
            # 已知越界（登记在 README 取舍里）：DocumentRepositoryProtocol 只有
            # update_status / update_chunk_count，没有「回写页数」的方法。
            # 页数是展示字段（引用定位靠 chunks.page_no，不依赖它），
            # 为了让列表页能显示「共 N 页」，这里直接赋属性依赖 ORM 脏检查落库。
            # 等协议允许新增方法时，改成 document_repo.update_page_count(id, n)。
            document.page_count = len(pages)
            self._document_repo.update_chunk_count(document_id, chunk_count)
            self._document_repo.update_status(document_id, DocumentStatus.PARSED.value)

            done = ParseTaskOut(document_id=document_id, stage="完成", progress=100)
            self._parse_tasks[document_id] = done
            logger.info(
                "文档解析完成 document=%s pages=%d units=%d chunks=%d",
                document_id,
                len(pages),
                len(units),
                chunk_count,
            )
            return done

        except (AppError, OSError) as exc:
            # 解析失败不抛穿：状态与原因落库，任务对象带回错误，接口层照常 200 返回进度
            message = str(exc) or exc.__class__.__name__
            logger.error("文档解析失败 document=%s: %s", document_id, message)
            try:
                self._document_repo.update_status(document_id, DocumentStatus.FAILED.value, message[:500])
            except AppError as inner:
                logger.error("回写解析失败状态也失败 document=%s: %s", document_id, inner)
            failed = ParseTaskOut(document_id=document_id, stage="失败", progress=100, error_msg=message[:200])
            self._parse_tasks[document_id] = failed
            self._page_cache.pop(document_id, None)
            return failed

    def enqueue_parse_task(self, document_id: int) -> str:
        """异步解析入口（大文件走 BackgroundTasks），返回任务标识。"""
        document = self._document_repo.get(document_id)
        if document is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")
        # 原型：只登记任务并把状态推到「解析中」，真正的执行由接口层
        # BackgroundTasks 回调 parse_document 完成（不在此处起线程/进程）。
        task_id = f"parse-{document_id}-{int(time.time() * 1000)}"
        self._parse_tasks[document_id] = ParseTaskOut(document_id=document_id, stage="排队", progress=0)
        self._document_repo.update_status(document_id, DocumentStatus.PARSING.value)
        logger.info("解析任务已登记 task=%s document=%s", task_id, document_id)
        return task_id

    def get_parse_task(self, document_id: int) -> ParseTaskOut:
        """查询解析进度，供前端轮询。"""
        task = self._parse_tasks.get(document_id)
        if task is not None:
            return task
        # 进程重启后内存任务丢失：用文档状态兜底推断，避免前端一直转圈
        document = self._document_repo.get(document_id)
        if document is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")
        if document.status == DocumentStatus.PARSED.value:
            return ParseTaskOut(document_id=document_id, stage="完成", progress=100)
        if document.status == DocumentStatus.FAILED.value:
            return ParseTaskOut(
                document_id=document_id, stage="失败", progress=100, error_msg=document.error_msg
            )
        return ParseTaskOut(document_id=document_id, stage="未知", progress=0)

    # ---------- 知识单元 ----------
    def extract_units(self, document_id: int) -> list[KnowledgeUnitOut]:
        """按标题级别/编号规则抽取知识单元，缺失锚点的单元不进待审核队列。"""
        document = self._document_repo.get(document_id)
        if document is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")

        # 幂等：已有单元的文档直接返回，重复解析不会产生一堆重复候选。
        # （没有删除接口不能真删，靠「先建后不建」保证不重复。）
        existing = self._unit_repo.list_by_document(document_id)
        if existing:
            return [_to_unit_out(unit) for unit in existing]

        pages = self._page_cache.get(document_id) or _extract_pages(document.file_path, self._page_limit)
        self._page_cache[document_id] = pages

        # ---------- 1. 扫描标题，记录（标题, 层级, 页码, 该标题起始处的正文累积） ----------
        found: list[dict[str, Any]] = []
        chapter: str | None = None
        section: str | None = None
        for page_no, text in pages:
            if not text:
                continue
            for line in text.splitlines():
                heading = _detect_heading(line)
                if heading is None:
                    continue
                title, level = heading
                # 一级标题视为章，二级视为节，三级及以下归到当前节
                if level == 1:
                    chapter = title
                    section = None
                elif level == 2:
                    section = title
                found.append(
                    {
                        "name": title[:120],
                        "level": min(5, level + 1),
                        "page_no": page_no,
                        "chapter": chapter,
                        "section": section,
                    }
                )

        # ---------- 2. 整页无标题（典型 PPT 课件）时按页兜底建单元 ----------
        if not found:
            for page_no, text in pages:
                body = (text or "").strip()
                if not body:
                    continue
                first_line = body.splitlines()[0].strip()[:40] or f"第{page_no}页"
                found.append(
                    {
                        "name": first_line[:120],
                        "level": 5,
                        "page_no": page_no,
                        "chapter": None,
                        "section": None,
                    }
                )

        if not found:
            raise InvalidFileError("未能从文档中识别出任何知识单元（No knowledge unit recognized from the document）")

        # ---------- 3. 落库（候选态），anchor 必须生成 ----------
        page_text = {page_no: text for page_no, text in pages}
        entities: list[KnowledgeUnit] = []
        for order, item in enumerate(found):
            body = page_text.get(item["page_no"], "")
            anchor = _make_anchor(item["page_no"], order, item["name"] + body[:200])
            if not anchor:
                # 理论上不会发生；保留断言是为了守住「无锚点不入库」这条硬规则
                logger.error("知识单元锚点生成失败，跳过 document=%s name=%s", document_id, item["name"])
                continue
            entities.append(
                KnowledgeUnit(
                    document_id=document_id,
                    parent_id=None,
                    chapter=(item["chapter"] or "")[:120] or None,
                    section=(item["section"] or "")[:120] or None,
                    name=item["name"],
                    level=int(item["level"]),
                    summary=body.strip()[:500] or None,
                    page_no=int(item["page_no"]),
                    anchor=anchor,
                    state=KUState.CANDIDATE.value,
                    element_score=_element_score(body),
                    order_no=order,
                    source="rule",
                )
            )

        if not entities:
            raise InvalidFileError("知识单元均缺少有效锚点，未写入候选队列（All units lack valid anchors; none written to candidate queue）")
        saved = self._unit_repo.bulk_add(entities)
        return [_to_unit_out(unit) for unit in saved]

    def split_chunks(self, document_id: int) -> int:
        """按知识单元切分片段，回填 chunks 与 documents.chunk_count。"""
        document = self._document_repo.get(document_id)
        if document is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")
        units = self._unit_repo.list_by_document(document_id)
        if not units:
            raise AppError("该文档还没有知识单元，请先执行抽取（No knowledge unit yet; run extraction first）")

        pages = self._page_cache.get(document_id) or _extract_pages(document.file_path, self._page_limit)
        self._page_cache[document_id] = pages

        # 按页归属：unit.page_no <= 当前页 的最后一个单元「负责」这一页的正文。
        # 简化理由：pypdf 只能拿到页内纯文本，没有字符级偏移；
        # 生产做法是按标题的字符 offset 切区间，这里按页归属已能保证
        # 「每个切片都有确定的单元与锚点」，不影响引用定位的可追溯性。
        ordered = sorted(units, key=lambda unit: (int(unit.order_no or 0), int(unit.id)))
        assign: dict[int, int] = {}  # page_no -> unit_id
        cursor = 0
        for page_no, _text in pages:
            while cursor + 1 < len(ordered) and int(ordered[cursor + 1].page_no or 0) <= page_no:
                cursor += 1
            assign[page_no] = int(ordered[cursor].id)

        chunks: list[Chunk] = []
        seq = 0
        for page_no, text in pages:
            unit_id = assign.get(page_no)
            for piece in _split_text(text, self._chunk_size, self._chunk_overlap, self._min_chunk_len):
                # anchor 必须生成：引用跳转、二次校验都依赖它，空锚点直接跳过该片
                anchor = _make_anchor(page_no, seq, piece)
                if not anchor:
                    continue
                seq += 1
                chunks.append(
                    Chunk(
                        document_id=document_id,
                        knowledge_unit_id=unit_id,
                        seq=seq,
                        content=piece,
                        char_count=len(piece),
                        page_no=page_no,
                        anchor=anchor,
                        start_offset=None,
                        end_offset=None,
                        vector_id=None,
                        is_indexed=False,
                    )
                )

        # 重建：先清掉旧切片再写入，保证「重复解析 = 幂等重建」。
        # 注意：清库前必须先把旧向量从索引摘掉，否则 FAISS 里会留下孤儿向量
        #（检索命中后回表查不到切片，上层只能丢弃，等于浪费召回名额）。
        old_ids = [int(chunk.id) for chunk in self._chunk_repo.list_by_document(document_id)]
        if old_ids:
            try:
                self._vector_repo.remove(old_ids)
            except AppError as exc:
                logger.warning("清理旧向量失败（不影响重建）document=%s: %s", document_id, exc)
            self._chunk_repo.delete_by_document(document_id)

        if not chunks:
            self._document_repo.update_chunk_count(document_id, 0)
            return 0

        saved = self._chunk_repo.bulk_add(chunks)
        self._document_repo.update_chunk_count(document_id, len(saved))
        logger.info("切片完成 document=%s chunks=%d", document_id, len(saved))
        return len(saved)

    def submit_for_review(self, document_id: int) -> int:
        """整批提交：候选 → 待审核（同一文档必须整批，避免章节结构断裂）。"""
        document = self._document_repo.get(document_id)
        if document is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")
        units = self._unit_repo.list_by_document(document_id)
        if not units:
            raise AppError("该文档没有可提交的知识单元（No submittable knowledge unit in this document）")

        # 缺锚点的单元不进队列：没有锚点的引用无法定位，审核通过也答不了「原文在哪」
        ready: list[int] = []
        skipped: list[str] = []
        for unit in units:
            if unit.state != KUState.CANDIDATE.value:
                continue
            if not (unit.anchor or "").strip():
                skipped.append(f"{unit.id}:{unit.name}")
                continue
            ready.append(int(unit.id))

        if not ready:
            # 全都是待审核/已发布，或者全都缺锚点：都是「这一批没东西可提」
            raise AppError(f"没有可提交的候选单元（缺锚点 {len(skipped)} 个）（No candidate unit to submit, {len(skipped)} missing anchors）")
        if skipped:
            logger.warning("提交审核时跳过缺锚点单元 document=%s: %s", document_id, "; ".join(skipped))

        return self._unit_repo.bulk_update_state(ready, KUState.PENDING_REVIEW.value)

    def review_units(self, reviewer_id: int, unit_ids: list[int], approve: bool, reason: str | None) -> int:
        """审核：通过 → 已发布；退回 → 候选（必须记录理由）。"""
        if not unit_ids:
            raise AppError("未指定要审核的知识单元（No knowledge unit selected for review）")
        if not approve and not (reason or "").strip():
            # 「退回必须记录理由」是设计说明书的硬规则，不是可选项
            raise AppError("退回必须填写理由（Rejection reason is required）")

        units = self._unit_repo.get_many([int(uid) for uid in unit_ids])
        missing = set(int(uid) for uid in unit_ids) - {int(unit.id) for unit in units}
        if missing:
            raise NotFoundError(f"知识单元不存在（Knowledge unit not found）: {sorted(missing)}")

        target = KUState.PUBLISHED if approve else KUState.CANDIDATE
        for unit in units:
            _check_transition(KUState(unit.state), target)
            if approve and not (unit.anchor or "").strip():
                # 通过审核前再校验一次锚点：抽取阶段被人工改坏的情况必须拦住
                raise AppError(f"知识单元 {unit.id} 缺少锚点，不能发布（Unit {unit.id} lacks an anchor and cannot be published）")

        return self._unit_repo.bulk_update_state(
            [int(unit.id) for unit in units],
            target.value,
            reviewer_id=reviewer_id,
            reviewed_at=datetime.now(),
            reject_reason=None if approve else (reason or "").strip()[:300],
        )

    def deprecate_units(self, reviewer_id: int, unit_ids: list[int], reason: str) -> int:
        """已发布 → 已失效（必须教师确认，系统不自动下线）。"""
        if not unit_ids:
            raise AppError("未指定要下线的知识单元（No knowledge unit selected for deprecation）")
        if not (reason or "").strip():
            raise AppError("下线必须填写理由（Deprecation reason is required）")

        units = self._unit_repo.get_many([int(uid) for uid in unit_ids])
        if not units:
            raise NotFoundError("知识单元不存在（Knowledge unit not found）")
        for unit in units:
            _check_transition(KUState(unit.state), KUState.DEPRECATED)

        return self._unit_repo.bulk_update_state(
            [int(unit.id) for unit in units],
            KUState.DEPRECATED.value,
            reviewer_id=reviewer_id,
            reviewed_at=datetime.now(),
            reject_reason=(reason or "").strip()[:300],
        )

    def archive_units(self, unit_ids: list[int]) -> int:
        """归档冷数据。"""
        if not unit_ids:
            raise AppError("未指定要归档的知识单元（No knowledge unit selected for archiving）")
        units = self._unit_repo.get_many([int(uid) for uid in unit_ids])
        if not units:
            raise NotFoundError("知识单元不存在（Knowledge unit not found）")
        for unit in units:
            _check_transition(KUState(unit.state), KUState.ARCHIVED)
        return self._unit_repo.bulk_update_state([int(unit.id) for unit in units], KUState.ARCHIVED.value)

    # ---------- 索引与发布 ----------
    def embed_and_index(self, document_id: int) -> int:
        """向量化并写入 FAISS，回填 chunks.vector_id 与 is_indexed。"""
        document = self._document_repo.get(document_id)
        if document is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")

        total = 0
        while True:
            # 分批拉未入索引的切片：一次全量 embed 在低配笔记本上会把内存打满
            batch = self._chunk_repo.list_unindexed(self._embed_batch)
            if not batch:
                break
            texts = [chunk.content or "" for chunk in batch]
            try:
                vectors = self._embedding.embed_texts(texts)
            except Exception as exc:  # 嵌入模型异常不区分类型，统一转业务异常
                raise AppError(f"文本向量化失败（Embedding failed）: {exc}") from exc
            if len(vectors) != len(texts):
                raise AppError("向量化结果数量与切片数量不一致（Vector count does not match chunk count）")

            ids = [int(chunk.id) for chunk in batch]
            # 约定「切片 id 即向量 id」，仓库内部完成 add + persist
            self._vector_repo.add(ids, [list(map(float, vec)) for vec in vectors])
            self._chunk_repo.mark_indexed(ids)
            total += len(ids)
            logger.info("向量写入 document=%s batch=%d total=%d", document_id, len(ids), total)
            if len(batch) < self._embed_batch:
                break

        return total

    def publish(self, operator_id: int, unit_ids: list[int], version_note: str | None) -> PublishResult:
        """发布：校验必填要素与锚点 → 置已发布（事务提交）→ 构建新索引版本 → 切换别名。"""
        if not unit_ids:
            raise AppError("未指定要发布的知识单元（No knowledge unit selected for publishing）")

        # ---------- 1. 取单元并校验 ----------
        units = self._unit_repo.get_many([int(uid) for uid in unit_ids])
        missing = set(int(uid) for uid in unit_ids) - {int(unit.id) for unit in units}
        if missing:
            raise NotFoundError(f"知识单元不存在（Knowledge unit not found）: {sorted(missing)}")

        invalid: list[str] = []
        publishable: list[int] = []
        for unit in units:
            if not (unit.anchor or "").strip():
                invalid.append(f"{unit.id}:缺少锚点(missing anchor)")
                continue
            if not (unit.name or "").strip():
                invalid.append(f"{unit.id}:缺少名称(missing name)")
                continue
            if int(unit.page_no or 0) <= 0:
                invalid.append(f"{unit.id}:缺少页码(missing page number)")
                continue
            state = KUState(unit.state)
            if state == KUState.PUBLISHED:
                publishable.append(int(unit.id))  # 幂等：已发布的重复提交直接算通过
                continue
            if state == KUState.CANDIDATE:
                # 候选必须先走「提交审核」，发布接口不能绕过教师确认
                invalid.append(f"{unit.id}:状态为候选，需先提交审核(candidate state, submit for review first)")
                continue
            _check_transition(state, KUState.PUBLISHED)
            publishable.append(int(unit.id))

        if invalid:
            raise StateTransitionError("以下知识单元不能发布（The following units cannot be published）: " + "；".join(invalid[:10]))

        # ---------- 2. 置已发布（落库；commit 由请求级事务统一完成） ----------
        published_count = self._unit_repo.bulk_update_state(
            publishable,
            KUState.PUBLISHED.value,
            reviewer_id=operator_id,
            reviewed_at=datetime.now(),
            reject_reason=None,
        )

        # ---------- 3. 构建新索引版本并切换别名 ----------
        version = f"ku_v{datetime.now():%Y%m%d%H%M%S}"
        message_parts: list[str] = []
        if version_note:
            message_parts.append(f"版本说明：{version_note[:200]}")
        try:
            indexed = self.rebuild_index(None)
            switched = _switch_alias(self._index_dir, self._alias_path, version, indexed, operator_id)
            message_parts.append(f"已发布 {published_count} 个单元，索引 {indexed} 条")
            if not switched:
                message_parts.append("别名切换失败，检索仍使用旧版本")
            return PublishResult(
                version=version,
                published_count=published_count,
                switched=switched,
                message="；".join(message_parts),
            )
        except AppError as exc:
            # 发布状态已提交成功（教师意图已生效），索引失败只降级不抛：
            # 检索仍走旧索引，命中结果可能少，但不会让「发布」这个动作丢失
            logger.error("发布后建索引失败 version=%s: %s", version, exc)
            message_parts.append(f"索引重建失败：{exc}；检索仍使用旧版本")
            return PublishResult(
                version=version,
                published_count=published_count,
                switched=False,
                message="；".join(message_parts),
            )

    def rollback(self, operator_id: int, version: str) -> PublishResult:
        """回滚到指定索引版本（别名指回旧版本）。"""
        if not (version or "").strip():
            raise AppError("未指定要回滚的索引版本（No index version selected for rollback）")
        target_dir = self._index_dir / "versions" / version
        if not target_dir.exists():
            # 别名切过去了但文件不在，等于把检索指到空索引，必须拒绝
            raise NotFoundError(f"索引版本不存在（Index version not found）: {version}")

        try:
            for item in target_dir.iterdir():
                if item.is_file():
                    shutil.copy2(item, self._index_dir / item.name)
            self._vector_repo.load()  # 重新加载磁盘上的索引
        except (OSError, AppError) as exc:
            raise AppError(f"索引版本回滚失败（Index rollback failed）: {exc}") from exc

        _write_alias(
            self._alias_path,
            {
                "alias": "seqa_index",
                "version": version,
                "switched_at": datetime.now().isoformat(timespec="seconds"),
                "operator_id": operator_id,
                "action": "rollback",
            },
        )
        count = self._vector_repo.count()
        return PublishResult(
            version=version,
            published_count=0,
            switched=True,
            message=f"已回滚到 {version}（当前索引 {count} 条向量）（Rolled back to {version}, current index has {count} vectors）",
        )

    def rebuild_index(self, document_id: int | None = None) -> int:
        """全量重建索引（维度变更或索引损坏时使用）。"""
        chunks = self._chunk_repo.list_for_index(document_id)
        if not chunks:
            # 空库重建是合法操作（例如首次部署），清空索引并返回 0
            self._vector_repo.rebuild([], [])
            return 0

        ids: list[int] = []
        vectors: list[list[float]] = []
        for start in range(0, len(chunks), self._embed_batch):
            batch = chunks[start : start + self._embed_batch]
            texts = [chunk.content or "" for chunk in batch]
            try:
                embedded = self._embedding.embed_texts(texts)
            except Exception as exc:
                raise AppError(f"索引重建时向量化失败（Embedding failed during index rebuild）: {exc}") from exc
            ids.extend(int(chunk.id) for chunk in batch)
            vectors.extend([list(map(float, vec)) for vec in embedded])

        self._vector_repo.rebuild(ids, vectors)
        self._chunk_repo.mark_indexed(ids)
        logger.info("索引重建完成 document=%s vectors=%d", document_id, len(ids))
        return len(ids)

    # ---------- 图谱 ----------
    def build_graph(self, document_id: int) -> tuple[int, int]:
        """从知识单元构建图谱节点与关系，返回 (节点数, 边数)。"""
        document = self._document_repo.get(document_id)
        if document is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")
        units = self._unit_repo.list_by_document(document_id)
        if not units:
            raise AppError("该文档还没有知识单元，无法构建图谱（No knowledge unit yet; cannot build graph）")

        # ---------- 1. 节点：章节点 + 知识单元节点 ----------
        chapter_names: list[str] = []
        for unit in units:
            chapter = (unit.chapter or "").strip()
            if chapter and chapter not in chapter_names:
                chapter_names.append(chapter)

        nodes: list[KgNode] = [
            KgNode(
                name=name[:200],
                node_type=NodeType.CHAPTER.value,
                document_id=document_id,
                knowledge_unit_id=None,
                props={"source": "rule"},
                degree=0,
            )
            for name in chapter_names
        ]
        nodes.extend(
            KgNode(
                name=(unit.name or f"单元{unit.id}")[:200],
                node_type=NodeType.UNIT.value,
                document_id=document_id,
                knowledge_unit_id=int(unit.id),
                props={
                    "chapter": unit.chapter,
                    "section": unit.section,
                    "page_no": int(unit.page_no or 0),
                    "anchor": unit.anchor,
                    "state": unit.state,
                },
                degree=0,
            )
            for unit in units
        )
        saved_nodes = self._kg_repo.upsert_nodes(nodes)
        node_by_key: dict[str, int] = {}
        for node in saved_nodes:
            node_by_key[f"{node.node_type}|{node.name}"] = int(node.id)

        # ---------- 2. 边：章 → 单元（包含）、相邻单元（先修） ----------
        edges: list[KgEdge] = []
        previous_unit_id: int | None = None
        previous_chapter: str | None = None
        for unit in units:
            unit_node_id = node_by_key.get(f"{NodeType.UNIT.value}|{(unit.name or f'单元{unit.id}')[:200]}")
            if unit_node_id is None:
                continue
            chapter = (unit.chapter or "").strip()
            if chapter:
                chapter_node_id = node_by_key.get(f"{NodeType.CHAPTER.value}|{chapter[:200]}")
                if chapter_node_id is not None:
                    edges.append(
                        KgEdge(
                            source_id=chapter_node_id,
                            target_id=unit_node_id,
                            relation=RelationType.CONTAINS.value,
                            weight=1.0,
                            evidence=chapter[:300],
                        )
                    )
            # 先修/顺序关系只在同一章内连，跨章连会把无关知识点串成一条链
            # 同名单元会映射到同一个节点，此时不能再连"自己指向自己"的自环边
            # （kg_edges 上有 uk_kg_edges_triple 唯一键，自环边会直接触发 1062 冲突）
            if (
                previous_unit_id is not None
                and previous_unit_id != unit_node_id
                and (previous_chapter or "") == (chapter or "")
            ):
                edges.append(
                    KgEdge(
                        source_id=previous_unit_id,
                        target_id=unit_node_id,
                        relation=RelationType.PREREQUISITE.value,
                        weight=0.8,
                        evidence=f"顺序：{unit.order_no}",
                    )
                )
            previous_unit_id = unit_node_id
            previous_chapter = chapter

        edge_count = self._kg_repo.upsert_edges(edges) if edges else 0
        try:
            # 度数冗余存库，避免前端力导向图每次渲染都算一遍
            self._kg_repo.refresh_degree([int(node.id) for node in saved_nodes])
        except AppError as exc:
            logger.warning("回写图谱度数失败 document=%s: %s", document_id, exc)

        logger.info("图谱构建完成 document=%s nodes=%d edges=%d", document_id, len(saved_nodes), edge_count)
        return len(saved_nodes), int(edge_count)

    # ---------- 删除 ----------
    def open_original(self, document_id: int, source: bool = False) -> tuple[Path, str, str]:
        """取文档原件路径（给「查看原文 / 下载」用），返回 (绝对路径, 下载文件名, MIME)。

        source=True 时优先返回同名的原始 Office 文件（如 PPT 转 PDF 前的那份 .pptx），
        找不到就退回入库用的 PDF。本方法只做路径解析与存在性校验，不读文件内容。
        """
        document = self._document_repo.get(int(document_id))
        if document is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")

        raw_path = str(document.file_path or "").strip()
        if not raw_path:
            raise NotFoundError(f"文档没有记录文件路径（Document has no file path）: {document_id}")

        # file_path 在库里存的是相对路径（data/pdfs/xx/xxx.pdf），这里统一解析成绝对路径，
        # 避免服务以不同工作目录启动时找不到文件
        doc_path = Path(raw_path)
        if not doc_path.is_absolute():
            doc_path = (Path.cwd() / doc_path).resolve()

        target = doc_path
        if source:
            # 找同目录、同主文件名的 Office 原件（.pptx/.ppt/.docx 视为「源文件」）
            for suffix in (".pptx", ".ppt", ".docx", ".doc"):
                candidate = doc_path.with_suffix(suffix)
                if candidate.is_file():
                    target = candidate
                    break

        if not target.is_file():
            raise NotFoundError(
                f"原文文件不在磁盘上（Original file missing）: {target.name}，"
                "可能被移动或清理过，可在「我的文档」里重新上传"
            )

        # 文件名优先用「文档标题 + 真实后缀」，下载下来比 checksum 命名更好认
        suffix = target.suffix.lower()
        mime_map = {
            ".pdf": "application/pdf",
            ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            ".ppt": "application/vnd.ms-powerpoint",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".doc": "application/msword",
        }
        mime = mime_map.get(suffix, "application/octet-stream")
        safe_title = re.sub(r'[\\/:*?"<>|]', "_", str(document.title or target.stem))[:80]
        return target, f"{safe_title}{suffix}", mime

    def delete_document(self, document_id: int) -> None:
        """删除文档并级联清理切片、引用、图谱节点与向量。"""
        document = self._document_repo.get(document_id)
        if document is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")

        # ---------- 1. 摘向量（必须在删切片之前拿到 id 清单） ----------
        chunk_ids = [int(chunk.id) for chunk in self._chunk_repo.list_by_document(document_id)]
        if chunk_ids:
            try:
                self._vector_repo.remove(chunk_ids)
            except AppError as exc:
                # 索引侧异常不阻塞删库：宁可留孤儿向量，也不能让文档删不掉
                logger.error("删除文档时清理向量失败 document=%s: %s", document_id, exc)

        # ---------- 2. 删 documents 一行，其余靠外键 ON DELETE CASCADE ----------
        # 001_schema.sql 中 knowledge_units / chunks / citations / kg_nodes
        # 都以 document_id 级联删除，kg_edges 再随 kg_nodes 级联，
        # 因此这里只需删主表；服务层不手写多条 DELETE，避免漏删。
        self._document_repo.delete(document_id)

        # ---------- 3. 清理进程内缓存（不动磁盘 PDF，避免误删证据） ----------
        self._parse_tasks.pop(document_id, None)
        self._page_cache.pop(document_id, None)
        logger.info("文档已删除 document=%s chunks=%d", document_id, len(chunk_ids))
