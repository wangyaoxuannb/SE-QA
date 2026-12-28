# ── 文件说明 ────────────────────────────────────────────────
# 所在层：公共工具（PDF 解析、文本清洗、切片、锚点）
# 干什么：PDF 解析：逐页抽文本，保留页码与段落顺序。
# ────────────────────────────────────────────────────────────
"""【工具】PDF 解析：逐页抽文本，保留页码与段落顺序。

原型用 pypdf 纯文本抽取，不支持扫描件与表格还原（README 已标注）。
生产替换点：PyMuPDF（fitz）能给出字符坐标与表格结构，是本文件的等价替换实现。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from app.core.exceptions import InvalidFileError


@dataclass(slots=True)
class ParsedPage:
    """一页的解析结果。"""

    page_no: int
    text: str
    paragraphs: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ParsedDocument:
    """整份文档的解析结果。"""

    title: str
    page_count: int
    pages: list[ParsedPage] = field(default_factory=list)
    has_text_layer: bool = True


def parse_pdf(path: str) -> ParsedDocument:
    """解析 PDF 文件，返回按页组织的文本。

    :raises InvalidFileError: 文件损坏或没有文本层（扫描件）
    """
    if not path or not os.path.exists(path):
        raise InvalidFileError(f"PDF 文件不存在：{path}")
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # 依赖缺失要说清楚，别让调用方误判成文件坏
        raise InvalidFileError("pypdf 未安装，无法解析 PDF（pip install pypdf）") from exc

    try:
        reader = PdfReader(path)
        if getattr(reader, "is_encrypted", False):
            # 只尝试空密码解密：需要真实密码的加密课件直接拒绝，不做暴力尝试
            try:
                reader.decrypt("")
            except Exception as exc:
                raise InvalidFileError("PDF 已加密，无法解析") from exc
        pages: list[ParsedPage] = []
        for index, page in enumerate(reader.pages, start=1):
            raw = page.extract_text() or ""
            pages.append(ParsedPage(page_no=index, text=raw, paragraphs=[]))
    except InvalidFileError:
        raise
    except Exception as exc:
        # pypdf 对损坏文件抛的异常类型五花八门，统一归一成 InvalidFileError(400)
        raise InvalidFileError(f"PDF 解析失败：{exc}") from exc

    doc = ParsedDocument(
        title=os.path.splitext(os.path.basename(path))[0],
        page_count=len(pages),
        pages=pages,
        has_text_layer=True,
    )
    doc.has_text_layer = detect_text_layer(doc)
    if not doc.has_text_layer:
        raise InvalidFileError("PDF 没有可抽取的文本层（可能是扫描件），请提供文字版课件")
    doc.title = extract_title(doc, doc.title)
    return doc


def detect_text_layer(doc: ParsedDocument, min_chars_per_page: int = 50) -> bool:
    """判断是否为可抽取文本的 PDF（字符数/页低于阈值视为扫描件）。"""
    if not doc.pages:
        return False
    total = sum(len(re.sub(r"\s+", "", page.text or "")) for page in doc.pages)
    # 用"平均每页有效字符数"判断：单页封面空白不会误判整份为扫描件
    return (total / max(1, len(doc.pages))) >= min_chars_per_page


def extract_title(doc: ParsedDocument, fallback: str) -> str:
    """取首页首行作为标题，取不到则用文件名。"""
    if doc.pages:
        for line in (doc.pages[0].text or "").splitlines():
            candidate = line.strip()
            # 过滤纯页码、纯符号、过短行：课件封面常有「第 1 页」这类噪声
            if len(candidate) >= 4 and re.search(r"[\u4e00-\u9fffA-Za-z]", candidate):
                return candidate[:100]
    return (fallback or "未命名文档")[:100]
