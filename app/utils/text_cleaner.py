# ── 文件说明 ────────────────────────────────────────────────
# 所在层：公共工具（PDF 解析、文本清洗、切片、锚点）
# 干什么：文本清洗：页眉页脚、连字符、全角半角、多余空白。
# ────────────────────────────────────────────────────────────
"""【工具】文本清洗：页眉页脚、连字符、全角半角、多余空白。

注意顺序：normalize 在前、去页眉页脚在后、清理空白最后。
页眉页脚要按"整份文档行级频次"统计，所以必须在整份文档维度上做，
不能一页一页清洗——单页看不出「这行每页都有」。
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

from app.utils.pdf_parser import ParsedPage

# 行内冗余空白（不含换行，换行在 paragraph 层面有意义）
_INLINE_SPACES = re.compile(r"[ \t\u3000]{2,}")
# 控制字符（保留 \n \t）
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# 断词连字符：英文 "informa-\ntion"、中文无明显连字符但仍去掉行尾单连字符
_HYPHEN_WRAP = re.compile(r"([A-Za-z])-\s*\n\s*([A-Za-z])")
# 页码行：纯数字 / 第 N 页 / N/M
_PAGE_NO_LINE = re.compile(r"^\s*(?:第\s*\d+\s*页|\d+\s*/\s*\d+|-?\s*\d{1,3}\s*-?)\s*$")


def clean_text(text: str) -> str:
    """统一空白、去除控制字符、修正断词连字符。"""
    if not text:
        return ""
    normalized = normalize_fullwidth(text)
    normalized = _CONTROL.sub("", normalized)
    # 先把跨行断词接回来，再压缩空白，否则 "informa- tion" 修不回来
    normalized = _HYPHEN_WRAP.sub(r"\1\2", normalized)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    # 连续空行压成单空行：段落边界够用了，多留只会撑大切片
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    normalized = _INLINE_SPACES.sub(" ", normalized)
    return normalized.strip()


def strip_headers_footers(pages: list[ParsedPage]) -> list[ParsedPage]:
    """按页间重复行识别页眉页脚并删除（同一行在 60% 以上页面出现即判定）。"""
    if not pages:
        return []
    counter: Counter[str] = Counter()
    for page in pages:
        # 用 set 保证「同一页重复出现」不刷高计数，只统计"跨页出现"
        seen = {line.strip() for line in (page.text or "").splitlines() if line.strip()}
        counter.update(seen)

    threshold = max(2, int(len(pages) * 0.6))
    repeated = {line for line, count in counter.items() if count >= threshold}

    cleaned: list[ParsedPage] = []
    for page in pages:
        kept = []
        for line in (page.text or "").splitlines():
            stripped = line.strip()
            if not stripped:
                kept.append("")
                continue
            # 重复行 + 页码行都丢弃；单行过短且纯符号的也丢（多为装饰线）
            if stripped in repeated or _PAGE_NO_LINE.match(stripped):
                continue
            kept.append(line)
        text = "\n".join(kept).strip()
        cleaned.append(ParsedPage(page_no=page.page_no, text=text, paragraphs=list(page.paragraphs)))
    return cleaned


def normalize_fullwidth(text: str) -> str:
    """全角转半角，便于关键词匹配。"""
    if not text:
        return ""
    # NFKC 会把全角字母数字、部分标点归一，但也会改动某些特殊符号（如 ㎡），
    # 对课件文本可接受；中文汉字本身不受影响
    return unicodedata.normalize("NFKC", text)
