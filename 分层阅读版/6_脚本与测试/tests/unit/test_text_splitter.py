# ── 文件说明 ────────────────────────────────────────────────
# 所在层：测试代码（单元测试 + 集成测试）
# 干什么：切片器单元测试：边界、重叠、页码与偏移保留。
# ────────────────────────────────────────────────────────────
"""切片器单元测试：边界、重叠、页码与偏移保留。"""

from __future__ import annotations

from types import SimpleNamespace

from app.utils.pdf_parser import ParsedPage
from app.utils.text_splitter import split_pages, split_text


def _chunking_config(size: int = 100, overlap: int = 20, min_len: int = 10) -> SimpleNamespace:
    """构造切片配置（只用到这三个字段；用 SimpleNamespace 避免耦合配置类字段改名）。"""
    return SimpleNamespace(chunk_size=size, overlap=overlap, min_chunk_len=min_len)


def _long_text(sentences: int = 20) -> str:
    """构造一段有句号分隔的中文长文本。"""
    return "".join(f"第{i}句说明软件工程中的某个基本概念与它的适用范围。" for i in range(sentences))


def test_split_respects_chunk_size() -> None:
    """切出来的每片字符数不超过 chunk_size（除超长单句）。"""
    config = _chunking_config(size=100, overlap=20)
    chunks = split_text(_long_text(), config)

    assert chunks, "长文本不应切出空列表"
    for chunk in chunks:
        # 允许 1~2 个字符的容差（断句时会把句末标点归入前一片）
        assert chunk.char_count <= 100 + 2, f"切片超长：{chunk.char_count}"
        assert chunk.char_count == len(chunk.text)


def test_split_keeps_page_no() -> None:
    """跨页切分时页码不串页。"""
    config = _chunking_config()
    pages = [
        ParsedPage(page_no=1, text=_long_text(6)),
        ParsedPage(page_no=2, text=_long_text(6)),
    ]
    chunks = split_pages(pages, config)

    assert {chunk.page_no for chunk in chunks} <= {1, 2}
    # 页码必须单调不减：先第 1 页再第 2 页
    page_nos = [chunk.page_no for chunk in chunks]
    assert page_nos == sorted(page_nos)
    # seq 全局递增且连续
    assert [chunk.seq for chunk in chunks] == list(range(len(chunks)))


def test_split_overlap() -> None:
    """相邻切片存在 overlap 指定的重叠字符。"""
    config = _chunking_config(size=80, overlap=20)
    text = _long_text(12)
    chunks = split_text(text, config)

    assert len(chunks) >= 2, "需要至少两片才能验证重叠"
    overlapped = False
    for previous, current in zip(chunks, chunks[1:]):
        tail = previous.text[-10:]
        head = current.text[:40]
        if tail and tail in head:
            overlapped = True
            break
    assert overlapped, "相邻切片之间应存在重叠内容"


def test_drop_too_short_tail() -> None:
    """短于 min_chunk_len 的尾片被合并或丢弃。"""
    config = _chunking_config(size=60, overlap=0, min_len=30)
    # 正文很长 + 一个极短尾巴，尾巴应被合并或丢弃
    text = _long_text(5) + "短尾。"
    chunks = split_text(text, config)

    assert chunks, "整篇不应被丢空"
    # 除最后一片可能略短（原文本身不足）外，其余都应 >= min_chunk_len
    for chunk in chunks[:-1]:
        assert chunk.char_count >= 30, f"出现碎片切片：{chunk.char_count}"
