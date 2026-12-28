# ── 文件说明 ────────────────────────────────────────────────
# 所在层：公共工具（core）：只放纯函数，模型层与服务层都能依赖，不反向依赖业务
# 干什么：课件文本清洗（压掉 PPT 动画叠字）+ 选出「像正常句子」的原文句
# ────────────────────────────────────────────────────────────
"""【公共工具】课件文本清洗与选句。

为什么需要：
    PPT 转 PDF 后，动画元素会被 pypdf 重复抽出——同一页里
    「软件测试方法 / 软件测试概述 / 件测试方法 / 测试方法 …」
    这类残片会叠几十遍。直接拿它当「原文引用」，用户看到的就是一坨复读机。
    这里做两件事：
      1) dedupe_repeated_lines：同行或近似行只保留一次；
      2) best_sentence：从清洗后的正文里挑一句信息量最大的完整句子。

约束：
    纯函数、无副作用、不访问数据库与文件，方便单测；
    任何输入都返回字符串，绝不抛异常（清洗失败最多是「没洗干净」）。
"""

from __future__ import annotations

import re

# 句子切分：中文句读 + 换行；保留标点
_SENTENCE_SPLIT = re.compile(r"[^。！？；\n]+[。！？；]?")
# 归一化时去掉的字符：空白、全角空格、零宽、标点与符号
_NOISE = re.compile(r"[\s\u3000\xa0\u200b-\u200d\ufeff，。、；：？！“”‘’（）()\[\]【】<>《》\-—_/\\|·…]+")
# PDF 抽取常在两个字之间插空格（"动态测 试"），展示前把这些空格压掉
_CJK_GAP = re.compile(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])")


def _key(line: str) -> str:
    """把一行压成「去噪后的比较键」，用于判断两行是不是同一句话。"""
    return _NOISE.sub("", (line or "")).lower()


def dedupe_repeated_lines(text: str) -> str:
    """压掉重复行：完全相同或近似（长度差 ≤3 且互相包含）的行只留第一次。

    :param text: 原始片段文本（可含多行）
    :return: 单行拼接后的干净文本；输入为空时返回 ""
    """
    kept: list[str] = []
    keys: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        key = _key(line)
        if not key:
            continue
        duplicated = False
        for previous in keys:
            if key == previous:
                duplicated = True
                break
            # 「件测试方法」是「软件测试方法」掉字后的残片：长度接近且互相包含
            if abs(len(key) - len(previous)) <= 3 and (key in previous or previous in key):
                duplicated = True
                break
        if duplicated:
            continue
        keys.append(key)
        kept.append(line)
    # 最后把「中文 + 空格 + 中文」的抽取空格压掉，避免出现「动态测 试」这种断词
    return _CJK_GAP.sub("", " ".join(kept))


def body_quality(text: str) -> float:
    """估一段文本「像不像正文」，返回 0~1。

    用途：检索重排时给「PPT 目录页 / 动画叠字页」降权。
    这类页 pypdf 抽出来全是碎片词（没有一句超过 12 字），
    召回分却可能很高（关键词密度大），不压下去就会答非所问。

    口径：
        合格句 = 长度 12~300 字的句子；
        ratio  = 合格句占全部句子的比例；
        volume = 合格句总字数 / 120（封顶 1，代表「有一段够长的正文」）。
    两者相乘：只有既有句子数量、又有句子长度，才接近 1。
    """
    body = re.sub(r"\s+", " ", (text or "").strip())
    if not body:
        return 0.0
    sentences = [item.strip() for item in _SENTENCE_SPLIT.findall(body) if item.strip()]
    if not sentences:
        return 0.0
    good = [item for item in sentences if 12 <= len(item) <= 300]
    if not good:
        return 0.0
    ratio = len(good) / len(sentences)
    volume = min(1.0, sum(len(item) for item in good) / 120)
    return round(ratio * volume, 4)


def best_sentence(text: str, limit: int = 120, keywords: str = "") -> str:
    """从正文里挑一句最适合当「原文」的句子。

    评分规则（越简单越好解释）：
        1. 必须像一句话：长度 12~limit；
        2. 命中问题关键词越多越好（避免答非所问的页眉页脚）；
        3. 长度接近 60 字者优先（太短没信息量，太长像整段复制）。

    :param text: 已清洗的正文
    :param limit: 单句最大字数
    :param keywords: 用户问题（用于算关键词命中）
    :return: 选中的句子；无合格句时退回第一句或整段截断
    """
    body = re.sub(r"\s+", " ", (text or "").strip())
    if not body:
        return ""
    sentences = [item.strip() for item in _SENTENCE_SPLIT.findall(body) if item.strip()]
    if not sentences:
        return body[:limit]

    keyword_chars = {ch for ch in _NOISE.sub("", keywords or "")}
    best = ""
    best_score = float("-inf")
    for sentence in sentences:
        length = len(sentence)
        if length < 12 or length > max(limit, 12) * 2:
            continue
        hits = sum(1 for ch in keyword_chars if ch in sentence) if keyword_chars else 0
        score = hits * 10 - abs(length - 60) * 0.1
        if score > best_score:
            best, best_score = sentence, score
    if best:
        return best[:limit]
    # 整段都是标题碎片（封面页）：只好给第一句，但别超过 limit
    return sentences[0][:limit]
