# ── 文件说明 ────────────────────────────────────────────────
# 所在层：公共工具（PDF 解析、文本清洗、切片、锚点）
# 干什么：中文友好切片：优先在句号/分号/换行处断开，保留页码与偏移。
# ────────────────────────────────────────────────────────────
"""【工具】中文友好切片：优先在句号/分号/换行处断开，保留页码与偏移。

约束（配置项 chunking.*）：
- chunk_size 目标字符数，overlap 重叠字符数；
- 短于 min_chunk_len 的碎片丢弃（多为页眉页脚残留）；
- 每片必须带 page_no 与 start_offset/end_offset，供引用定位。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.config import ChunkingSection
from app.utils.pdf_parser import ParsedPage

# 分隔符优先级：段落 > 句末 > 分句 > 短语 > 硬切。
# 中文句号常与引号连用（"……。"），所以句末字符后允许跟收尾引号/括号。
_SEPARATORS: tuple[str, ...] = ("\n\n", "\n", "。", "！", "？", "；", "，", "、", " ")


@dataclass(slots=True)
class TextChunk:
    """切片结果（尚未落库）。"""

    page_no: int
    seq: int
    text: str
    start_offset: int
    end_offset: int
    char_count: int


def split_text(text: str, config: ChunkingSection, *, page_no: int = 0, start_seq: int = 0) -> list[TextChunk]:
    """按分隔符优先级递归切分单页文本。"""
    source = (text or "").strip()
    if not source:
        return []

    size = max(50, int(config.chunk_size))
    overlap = max(0, min(int(config.overlap), size // 2))
    min_len = max(0, int(config.min_chunk_len))

    chunks: list[TextChunk] = []
    cursor = 0
    seq = start_seq
    length = len(source)

    while cursor < length:
        # 1. 先按目标长度取窗口
        hard_end = min(cursor + size, length)
        window = source[cursor:hard_end]

        # 2. 未到文末时，向前找最近的语义分隔符，避免把句子劈成两半。
        #    只在窗口后半段（> 50%）找，否则会切出过短片段。
        cut = len(window)
        if hard_end < length:
            search_start = int(len(window) * 0.5)
            best = -1
            for separator in _SEPARATORS:
                position = window.rfind(separator, search_start)
                if position > best:
                    best = position
            if best > 0:
                # 分隔符本身归前一片，保留可读性并修正偏移
                cut = best + len(_longest_match(window, best))

        piece = window[:cut]
        start_offset = cursor
        # 用真实文本长度（去尾部空白）计算 end_offset，防止把空白算进引用范围
        piece_rstripped = piece.rstrip()
        end_offset = start_offset + len(piece_rstripped)

        if len(piece_rstripped) >= min_len or hard_end >= length:
            if piece_rstripped:
                chunks.append(
                    TextChunk(
                        page_no=page_no,
                        seq=seq,
                        text=piece_rstripped,
                        start_offset=start_offset,
                        end_offset=end_offset,
                        char_count=len(piece_rstripped),
                    )
                )
                seq += 1

        if hard_end >= length:
            break

        # 3. 下一片回退 overlap 个字符。若回退后没有前进（cut 太小），
        #    强制至少前进 1 个字符，避免死循环。
        next_cursor = cursor + cut - overlap
        cursor = next_cursor if next_cursor > cursor else cursor + max(1, cut)

    return chunks


def split_pages(pages: list[ParsedPage], config: ChunkingSection) -> list[TextChunk]:
    """跨页切片：保持页码连续、seq 全局递增。"""
    all_chunks: list[TextChunk] = []
    seq = 0
    for page in pages or []:
        page_chunks = split_text(page.text, config, page_no=page.page_no, start_seq=seq)
        if not page_chunks:
            continue
        all_chunks.extend(page_chunks)
        # seq 接着下一页继续：全文档唯一，便于「第 N 片」的稳定引用
        seq = page_chunks[-1].seq + 1

    # 尾片合并放在全局做完，再统一按 min_chunk_len 兜底过滤
    return merge_short_tail(all_chunks, int(config.min_chunk_len))


def merge_short_tail(chunks: list[TextChunk], min_len: int) -> list[TextChunk]:
    """把过短的尾片合并到前一片，避免碎片化。"""
    if not chunks:
        return []
    merged: list[TextChunk] = []
    for chunk in chunks:
        if not merged:
            merged.append(chunk)
            continue
        previous = merged[-1]
        # 只在「同一页」内合并：跨页合并会让 page_no / offset 语义失真
        same_page = previous.page_no == chunk.page_no
        if same_page and chunk.char_count < min_len:
            previous.text = f"{previous.text}\n{chunk.text}".strip()
            previous.end_offset = chunk.end_offset
            previous.char_count = len(previous.text)
            continue
        merged.append(chunk)

    # 合并后仍可能是独苗短片段（整页只有一行页眉），这类碎片直接丢弃
    result = [item for item in merged if item.char_count >= min_len]
    # 若全部被过滤掉（超短课件），至少保留最长的一片，别让文档变"空文档"
    if not result and merged:
        result = [max(merged, key=lambda item: item.char_count)]
    # 重新编号：合并/过滤后 seq 会出现空洞，重排保证连续
    for index, item in enumerate(result):
        item.seq = index
    return result


def _longest_match(window: str, position: int) -> str:
    """返回 position 处匹配到的分隔符原文（'\n\n' 比 '\n' 长，偏移要按实际长度加）。"""
    for separator in sorted(_SEPARATORS, key=len, reverse=True):
        if window.startswith(separator, position):
            return separator
    # rfind 找到的一定是某个分隔符本身；兜底返回单字符避免偏移算错
    return window[position : position + 1] or ""
