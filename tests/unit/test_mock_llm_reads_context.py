# -*- coding: utf-8 -*-
"""mock 模型「是否真的读了片段正文」的契约测试。

背景（真实 bug，2026-12-29 修）：
    retrieval_service.build_context 产出的片段是「头部一行 + 正文多行」：
        [c1] 文档4 · 第2页
        软件测试是为了发现错误而执行程序的过程……
    而 mock 早期用 `^\\[c(\\d+)\\]\\s*(.+)$` 只抓一行，
    结果只读到「文档4 · 第2页」这个头部，正文一个字没读，
    答案于是退化成「定义：文档4 · 第2页[1]」。
本测试把「提示词格式 ↔ mock 解析」这条隐式契约固定下来：
    以后谁改了 build_context 的格式、或者又改回单行正则，这里会立刻红。

运行：pytest tests/unit/test_mock_llm_reads_context.py -v
"""

from __future__ import annotations

import asyncio

from app.models.llm.base import ChatMessage
from app.models.llm.mock_llm import MockLLMProvider, _parse_fragments

# 与 retrieval_service.build_context + generation_service.build_prompt 完全一致的格式
PROMPT = """材料片段（编号即引用占位符，如 [c1] 对应 ${c1}）：
[c1] 文档4 · 第2页
软件测试是为了发现错误而执行程序的过程，是软件生命周期中的关键活动。
测试只能证明程序有错，不能证明程序无错。
[c2] 文档5 · 第7页
黑盒测试只关注输入与输出，不考虑程序内部结构；白盒测试则要检查内部逻辑路径。

问题：软件测试的目的是什么？

请严格按系统要求的结构与引用格式作答。"""


def test_parse_fragments_reads_whole_body() -> None:
    """片段正文必须包含正文句子，而不只是头部那一行。"""
    fragments = _parse_fragments(PROMPT)
    assert [index for index, _ in fragments] == [1, 2], "片段编号应按 [cN] 升序"
    first_body = fragments[0][1]
    assert "软件测试是为了发现错误而执行程序的过程" in first_body
    assert "文档4 · 第2页" in first_body, "头部行应保留在正文里（用于抽取定位）"
    assert "问题：" not in first_body, "最后一块要截掉「问题：」段落，不能混进片段"


def test_mock_answer_uses_real_sentence() -> None:
    """答案是抽取式的：必须出现片段里的真实句子，并带 ${cN} 占位符。"""
    provider = MockLLMProvider()
    result = asyncio.run(provider.chat([ChatMessage(role="user", content=PROMPT)]))
    text = result.text
    assert "软件测试是为了发现错误而执行程序的过程" in text, f"答案没有引用片段正文：{text[:120]}"
    assert "${c1}" in text, "必须保留 ${cN} 占位符，装配阶段才能换成 [N] 角标"
    # 反面断言：不能只剩「定义：文档4 · 第2页」这种头部回显
    assert text.count("第2页") <= 3, "答案里不应反复回显片段头部"


def test_mock_first_sentence_skips_page_noise() -> None:
    """页眉残片（如「3/42」「第 5 章」）不能被当成正文首句。"""
    provider = MockLLMProvider()
    prompt = """材料片段（编号即引用占位符，如 [c1] 对应 ${c1}）：
[c1] 文档8 · 第7页
3/42
第7章
进行黑盒测试，每种方法都力图能涵盖更多的任何情况。
问题：黑盒测试怎么做？
请严格按系统要求的结构与引用格式作答。"""
    result = asyncio.run(provider.chat([ChatMessage(role="user", content=prompt)]))
    assert "进行黑盒测试" in result.text
