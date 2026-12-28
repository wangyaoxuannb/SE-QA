# ── 文件说明 ────────────────────────────────────────────────
# 所在层：公共工具（PDF 解析、文本清洗、切片、锚点）
# 干什么：锚点生成：页码 + 段落序号 + 文本指纹（设计说明书 1.5 节定义）。
# ────────────────────────────────────────────────────────────
"""【工具】锚点生成：页码 + 段落序号 + 文本指纹（设计说明书 1.5 节定义）。

锚点的作用是让「跳转原文」不漂移：课件重新解析后，只要指纹一致仍能定位。

格式约定：`p{页码}-s{序号}-{指纹8位}`，总长不超过 64（与表字段一致）。
容错约定：纯函数、不抛异常——解析侧拿不到页码时传 0，仍要能生成锚点，
因为「有锚点但粗」远好于「没有锚点」（发布闸门会直接拦掉空锚点）。
"""

from __future__ import annotations

import hashlib
import re

_ANCHOR_PATTERN = re.compile(r"^p(\d+)-s(\d+)-([0-9a-f]{8})$")


def build_anchor(page_no: int, para_index: int, text: str) -> str:
    """生成锚点字符串，如 p12-3-a1b2c3d4。"""
    # 页码/序号做负数与 None 防护：解析器偶尔会给出 -1 表示"未知页码"
    page = max(0, int(page_no or 0))
    index = max(0, int(para_index or 0))
    return f"p{page}-s{index}-{fingerprint(text)}"


def fingerprint(text: str, length: int = 8) -> str:
    """文本指纹：去空白后取 SHA-1 前 8 位。"""
    # 去掉所有空白（含全角空格），否则跨行折行会让同一段落算出不同指纹
    normalized = re.sub(r"\s+", "", str(text or ""))
    digest = hashlib.sha1(normalized.encode("utf-8")).hexdigest()
    return digest[: max(1, int(length))]


def verify_anchor(anchor: str, page_no: int, para_index: int, text: str) -> bool:
    """校验锚点是否仍指向原文（课件更新后的一致性检查）。"""
    if not anchor:
        return False
    match = _ANCHOR_PATTERN.match(str(anchor).strip())
    if not match:
        # 格式不认识：视为失效，交由上层把引用标"依据不足"
        return False
    page, index, digest = match.groups()
    if int(page) != max(0, int(page_no or 0)) or int(index) != max(0, int(para_index or 0)):
        return False
    return digest == fingerprint(text)
