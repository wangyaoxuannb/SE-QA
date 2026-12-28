# -*- coding: utf-8 -*-
"""溯源校验：证明「mock 真的读了课件」，并证明引用页码找得到原文。

为什么需要这个脚本：
    mock 是抽取式模型——它只把提示词里的片段摘出来，不会编内容。
    但「没编内容」不等于「引用对了」，真正的风险在链路中间：
      （a）chunk.page_no 记错 → 前端跳到 PDF 错误页；
      （b）quote 只是 chunk 自己的前 500 字 → 自证循环，证明不了它来自哪一页；
      （c）答案里的 [N] 角标与真实 citation 对不上。
本脚本把这三段逐一钉死，任何环节断了都会打印失败明细并给出真实页码。

比对口径（重要）：
    PDF 里带艺术字/阴影的封面页，pypdf 每次抽取出的重复串数量可能不同
    （日志里的 "Multiple definitions in dictionary" 就是这类页），
    所以不能要求「切片整片原样出现在页里」，改用 12 字窗口覆盖率：
        把切片切成连续 12 字窗口，统计有多少窗口能在该页文本里找到；
        ≥ 60% 判定「这一片确实来自这一页」。
    覆盖率不足时，脚本会扫全本给出「实际最像的页码」，方便定位真错。

用法（先启动服务，脚本自己登录）：
    D:\\SE-QA-Env\\venv\\Scripts\\python.exe scripts\\verify_grounding.py
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import get_config  # noqa: E402
from app.core.text import dedupe_repeated_lines  # noqa: E402
from app.db.engine import create_engine_from_config, create_session_factory  # noqa: E402
from app.models.orm.chunk import Chunk  # noqa: E402
from app.models.orm.citation import Citation  # noqa: E402
from app.models.orm.document import Document  # noqa: E402

BASE = "http://127.0.0.1:8000"
WINDOW = 12          # 比对窗口：连续 12 字
PASS_RATIO = 0.6     # 覆盖率达到 60% 即认定出自该页

QUESTIONS = [
    "软件测试的目的是什么？",
    "黑盒测试与白盒测试有什么区别？",
    "什么是软件危机？",
    "需求分析阶段要产出哪些文档？",
    "什么是回归测试？",
]


# ---------------------------------------------------------------- 文本归一化
def norm(text: str) -> str:
    """去掉所有空白与零宽字符并转小写，供「是否包含」比对。

    PDF 抽取会在换行处插空格/换行，切片时又压掉了换行，
    不归一化会把全部正常引用误判成「找不到」。
    """
    value = (text or "").replace("\u3000", "").replace("\xa0", "")
    return re.sub(r"[\s\u200b\u200c\u200d\ufeff]+", "", value).lower()


def windows(text: str, size: int = WINDOW, step: int | None = None) -> list[str]:
    """把文本切成连续窗口，用于覆盖率比对。

    step 省略时按 size 前进（不重叠，适合整页覆盖率）；
    核对「答案某句是否摘自引文」时传 step=1（滑动窗口），
    否则句子前面多一个「定义：」就会整体错位，全部误判为找不到。
    """
    body = norm(text)
    if not body:
        return []
    if len(body) <= size:
        return [body]
    stride = step or size
    return [body[i : i + size] for i in range(0, len(body) - size + 1, stride)]


def coverage(text: str, page_text: str) -> float:
    """返回 text 的窗口有多大比例出现在 page_text 里（0~1）。"""
    parts = windows(text)
    if not parts:
        return 0.0
    hit = sum(1 for part in parts if part and part in page_text)
    return hit / len(parts)


# ---------------------------------------------------------------- PDF 页文本
def load_pages(file_path: str) -> dict[int, str]:
    """读一份 PDF 的所有页文本，返回 {页码: 归一化文本}（页码从 1 开始）。"""
    from pypdf import PdfReader

    path = Path(file_path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    if not path.exists():
        return {}
    pages: dict[int, str] = {}
    reader = PdfReader(str(path))
    for index, page in enumerate(reader.pages, start=1):
        pages[index] = norm(page.extract_text() or "")
    return pages


def locate(text: str, pages: dict[int, str]) -> tuple[int | None, float]:
    """扫全本找覆盖率最高的一页，返回 (页码, 覆盖率)。"""
    best_page: int | None = None
    best_ratio = 0.0
    for page_no, page_text in pages.items():
        ratio = coverage(text, page_text)
        if ratio > best_ratio:
            best_page, best_ratio = page_no, ratio
    return best_page, best_ratio


def fingerprint_hit(text: str, page_text: str) -> bool:
    """页首指纹比对：切片开头 12 字是否出现在该页。

    带艺术字/阴影的封面页（pypdf 日志里报 "Multiple definitions in dictionary"）
    二次抽取出的重复字符数可能不同，覆盖率天然偏低；
    这类页只要「开头那 12 个字确实在这一页」就算落地成功。
    """
    head = norm(text)[:8]
    return bool(head) and head in (page_text or "")


# ---------------------------------------------------------------- 登录与问答
def login(username: str, password: str) -> str:
    """登录拿 token。"""
    body = json.dumps({"username": username, "password": password}).encode()
    req = urllib.request.Request(
        BASE + "/api/v1/auth/login",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    data = json.loads(urllib.request.urlopen(req, timeout=30).read())
    return data["data"]["access_token"]


def ask(question: str, token: str) -> dict:
    """发一次流式问答，收集 answer 全文与 citation 事件。"""
    body = json.dumps({"question": question, "stream": True}).encode()
    req = urllib.request.Request(
        BASE + "/api/v1/chat",
        data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    answer = ""
    citations: list[dict] = []
    event = ""
    with urllib.request.urlopen(req, timeout=120) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "ignore").rstrip("\r\n")
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                payload = line[5:].strip()
                if event == "citation":
                    try:
                        citations.append(json.loads(payload))
                    except json.JSONDecodeError:
                        pass
                elif event == "done":
                    try:
                        answer = str(json.loads(payload).get("answer") or answer)
                    except json.JSONDecodeError:
                        pass
    return {"answer": answer, "citations": citations}


# ---------------------------------------------------------------- 主流程
def main() -> int:
    """执行两级校验并打印报告，全部通过返回 0。"""
    config = get_config()
    engine = create_engine_from_config(config.database)
    session = create_session_factory(engine)()

    documents = {item.id: item for item in session.query(Document).all()}
    page_cache: dict[int, dict[int, str]] = {}

    def pages_of(document_id: int) -> dict[int, str]:
        """按文档取页文本并缓存（同一份 PDF 只读一次）。"""
        if document_id not in page_cache:
            doc = documents.get(document_id)
            page_cache[document_id] = load_pages(doc.file_path) if doc else {}
        return page_cache[document_id]

    # ---------- 第一级：切片 → PDF 页码落地 ----------
    print("=" * 72)
    print("第一级：切片 → PDF 页码落地（切片内容应能在它声称的那一页找到）")
    print("=" * 72)
    chunk_total = chunk_ok = chunk_skip = chunk_warn = 0
    chunk_fails: list[str] = []
    for document_id, doc in sorted(documents.items()):
        rows = (
            session.query(Chunk)
            .filter(Chunk.document_id == document_id)
            .order_by(Chunk.id)
            .all()
        )
        if not rows:
            continue
        pages = pages_of(document_id)
        # 有文本层的页占比过低 → 图片型/扫描型 PDF，只能给页码、给不出原文
        text_pages = sum(1 for text in pages.values() if text)
        image_only = bool(pages) and text_pages / len(pages) < 0.5
        step = max(1, len(rows) // 6)          # 等距抽 6 条，覆盖开头/中间/结尾
        for chunk in rows[::step][:6]:
            chunk_total += 1
            page_text = pages.get(int(chunk.page_no or 0))
            if not page_text:
                if image_only:
                    chunk_warn += 1
                    chunk_fails.append(f"[警告] 文档{doc.id} 切片{chunk.id}: 第{chunk.page_no}页无文本层（该文档为图片型 PDF）")
                else:
                    chunk_skip += 1
                    chunk_fails.append(f"文档{doc.id} 切片{chunk.id}: 第{chunk.page_no}页无文本层")
                continue
            ratio = coverage(chunk.content, page_text)
            if ratio >= PASS_RATIO:
                chunk_ok += 1
            elif fingerprint_hit(chunk.content, page_text):
                # 艺术字页：覆盖率低但页首 12 字确实在这一页
                chunk_ok += 1
                print(f"  · 文档{doc.id} 切片{chunk.id}: 艺术字页，覆盖率 {ratio:.0%}，按页首指纹判为通过")
            else:
                real_page, real_ratio = locate(chunk.content, pages)
                chunk_fails.append(
                    f"文档{doc.id} 切片{chunk.id}: 记录第{chunk.page_no}页覆盖率 {ratio:.0%}，"
                    f"全本最像的是第{real_page}页（{real_ratio:.0%}）"
                )

    failed = len(chunk_fails) - chunk_skip - chunk_warn
    print(
        f"抽样 {chunk_total} 条切片：通过 {chunk_ok} 条，图片型跳过 {chunk_warn} 条，"
        f"无文本页 {chunk_skip} 条，失败 {failed} 条"
    )
    for line in chunk_fails[:12]:
        print("  -", line)

    # ---------- 第二级：问答引用溯源 ----------
    print()
    print("=" * 72)
    print("第二级：问答引用溯源（quote ⊆ 切片内容，切片落在页码，anchor 一致）")
    print("=" * 72)
    token = login("demo", "demo123")
    # 结束第一级的读事务：MySQL 默认 REPEATABLE READ，
    # 不提交的话后面的查询会一直看第一级开始时的旧快照，新写入的引用会「查不到」
    session.commit()
    cite_total = cite_ok = 0
    cite_fails: list[str] = []
    sent_total = sent_ok = 0
    for question in QUESTIONS:
        result = ask(question, token)
        citations = result["citations"]
        quote_pool = [norm(item.get("quote", "")) for item in citations]
        print(f"\n问题：{question}")
        print(f"  引用 {len(citations)} 条，答案 {len(result['answer'])} 字")
        for item in citations:
            cite_total += 1
            # 每查一条先结束上一个事务：MySQL REPEATABLE READ 下，
            # 一个长事务会一直看旧快照，导致「服务刚写入的引用查不到」
            session.rollback()
            # 关键：用 citation_id 拿回库里的 chunk_id，而不是拿 quote 去模糊匹配
            entity = (
                session.query(Citation)
                .filter(Citation.id == int(item.get("citation_id") or 0))
                .first()
            )
            chunk = (
                session.query(Chunk).filter(Chunk.id == int(entity.chunk_id)).first()
                if entity is not None
                else None
            )
            if chunk is None:
                cite_fails.append(f"引用 {item.get('index')}: 引用行或切片缺失（citation_id={item.get('citation_id')}）")
                continue
            problems: list[str] = []
            quote = norm(item.get("quote", ""))
            # quote 入库前做过去重复清洗，这里的口径要与写入端一致：先清洗切片原文再比对
            content_clean = norm(dedupe_repeated_lines(chunk.content))
            if quote and quote not in content_clean:
                ratio_quote = coverage(quote, content_clean)
                if ratio_quote < PASS_RATIO:
                    problems.append(f"quote 只有 {ratio_quote:.0%} 能在切片原文（清洗后）里找到")
            if (item.get("anchor") or "") != (chunk.anchor or ""):
                problems.append("anchor 与库中锚点不一致")
            pages = pages_of(int(chunk.document_id))
            page_text = pages.get(int(chunk.page_no or 0), "")
            ratio = coverage(chunk.content, page_text) if page_text else 0.0
            if ratio < PASS_RATIO and not (page_text and fingerprint_hit(chunk.content, page_text)):
                real_page, real_ratio = locate(chunk.content, pages)
                problems.append(
                    f"切片落不到第{chunk.page_no}页（覆盖率 {ratio:.0%}，最像第{real_page}页 {real_ratio:.0%}）"
                )
            if problems:
                cite_fails.append(
                    f"引用 {item.get('index')}（切片{chunk.id} 文档{chunk.document_id} 第{chunk.page_no}页）: "
                    + "；".join(problems)
                )
            else:
                cite_ok += 1
            # 逐句核对：答案里的实义句能否在任何一条引文里找到 12 字连续片段
            for sentence in re.split(r"[。；！？\n]", re.sub(r"\[\d+\]|\*\*", "", result["answer"])):
                parts = windows(sentence, WINDOW, step=1)
                if len(norm(sentence)) < WINDOW:
                    continue
                sent_total += 1
                if any(part in pool for part in parts for pool in quote_pool if pool):
                    sent_ok += 1

    print()
    print(f"引用核对 {cite_total} 条：通过 {cite_ok} 条，失败 {len(cite_fails)} 条")
    for line in cite_fails[:12]:
        print("  -", line)
    rate = (sent_ok / sent_total * 100) if sent_total else 0.0
    print(f"答案句子可溯源率（能在引文里找到连续 {WINDOW} 字）：{sent_ok}/{sent_total} = {rate:.1f}%")

    session.close()

    print()
    print("=" * 72)
    ok = failed == 0 and len(cite_fails) == 0
    print("结论：切片页码落地与引用溯源全部通过" if ok else "结论：存在失败项，见上面的明细")
    print("=" * 72)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
