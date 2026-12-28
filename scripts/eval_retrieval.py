# ── 文件说明 ────────────────────────────────────────────────
# 所在层：运维脚本（建库、灌数据、建索引、评测）
# 干什么：检索与问答效果评测。
# ────────────────────────────────────────────────────────────
"""检索与问答效果评测。

用法：python scripts/eval_retrieval.py --questions tests/fixtures/questions.json
输出：Recall@5、引用命中率、拒答率、P50/P95 耗时，结果写 docs/eval_report.md。
说明：答辩时用于证明「阈值 τ 与 TopK 不是拍脑袋定的」。

问题集格式（JSON 数组）：
    [{"question": "什么是黑盒测试", "gold_chunk_ids": [12], "gold_unit_ids": [4]}, ...]
gold_* 用于算召回；缺省时该条只计入「拒答率」与「耗时」。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 默认问题集路径（仓库内不带样本时由 --questions 指定）
_DEFAULT_OUTPUT = "docs/eval_report.md"


def parse_args() -> argparse.Namespace:
    """解析参数：问题集路径、TopK、输出路径。"""
    parser = argparse.ArgumentParser(description="SE-QA 检索效果评测")
    parser.add_argument("--questions", required=True, help="问题集 JSON 路径")
    parser.add_argument("--top-k", type=int, default=5, help="Recall@K 的 K（默认 5）")
    parser.add_argument("--output", default=_DEFAULT_OUTPUT, help="评测报告输出路径")
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 条（0 表示全跑）")
    return parser.parse_args()


def load_questions(path: str) -> list[dict]:
    """读取问题集：[{question, gold_chunk_ids, gold_unit_ids}]。"""
    file = Path(path)
    if not file.exists():
        raise FileNotFoundError(f"问题集不存在：{path}")
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"问题集不是合法 JSON：{exc}") from exc
    if isinstance(data, dict):
        # 兼容 {"questions": [...]} 的包装写法
        data = data.get("questions", [])
    if not isinstance(data, list):
        raise ValueError("问题集应为数组，每项含 question / gold_chunk_ids")

    questions: list[dict] = []
    for index, item in enumerate(data):
        if not isinstance(item, dict) or not str(item.get("question") or "").strip():
            continue
        questions.append(
            {
                "question": str(item["question"]).strip(),
                "gold_chunk_ids": [int(x) for x in item.get("gold_chunk_ids", []) or []],
                "gold_unit_ids": [int(x) for x in item.get("gold_unit_ids", []) or []],
            }
        )
    if not questions:
        raise ValueError("问题集里没有有效条目")
    return questions


def evaluate(questions: list[dict], top_k: int = 5) -> dict:
    """逐条跑检索，统计召回与耗时。"""
    from app.core.config import get_config
    from app.core.container import get_container_singleton
    from app.core.logging import setup_logging

    config = get_config()
    setup_logging(config)
    container = get_container_singleton()
    session = container.session_factory()
    service = container.retrieval_service(session)

    hits = 0
    answered = 0
    latencies: list[float] = []
    failures: list[dict] = []
    try:
        for item in questions:
            started = time.perf_counter()
            try:
                candidates = service.retrieve(item["question"], top_k=max(top_k, 5))
            except Exception as exc:
                failures.append({"question": item["question"], "error": str(exc)[:200]})
                continue
            latencies.append((time.perf_counter() - started) * 1000)

            top = candidates[:top_k]
            if top:
                answered += 1
            gold_chunks = set(item["gold_chunk_ids"])
            gold_units = set(item["gold_unit_ids"])
            if not gold_chunks and not gold_units:
                continue
            got_chunks = {int(cand.chunk_id) for cand in top}
            got_units = {int(cand.knowledge_unit_id) for cand in top if cand.knowledge_unit_id}
            if (gold_chunks & got_chunks) or (gold_units & got_units):
                hits += 1
    finally:
        session.close()
        container.close()

    total = len([item for item in questions if item["gold_chunk_ids"] or item["gold_unit_ids"]])
    latencies_sorted = sorted(latencies)
    return {
        "total": len(questions),
        "evaluated": total,
        "recall_at_k": round(hits / total, 4) if total else None,
        "answer_rate": round(answered / len(questions), 4) if questions else None,
        "refuse_rate": round(1 - answered / len(questions), 4) if questions else None,
        "p50_ms": round(statistics.median(latencies_sorted), 1) if latencies_sorted else None,
        "p95_ms": round(_percentile(latencies_sorted, 0.95), 1) if latencies_sorted else None,
        "top_k": top_k,
        "failures": failures,
        "tau": float(config.retrieval.tau),
    }


def write_report(result: dict, path: str) -> None:
    """把评测结果写成 markdown 表格。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# SE-QA 检索效果评测报告",
        "",
        f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 问题数：{result['total']}（可评测 {result['evaluated']}）",
        f"- 阈值 τ：{result['tau']}",
        "",
        "| 指标 | 数值 | 说明 |",
        "| --- | --- | --- |",
        f"| Recall@{result['top_k']} | {_fmt(result['recall_at_k'])} | 金标片段/单元是否进前 K |",
        f"| 作答率 | {_fmt(result['answer_rate'])} | 检索有结果的比例 |",
        f"| 拒答率 | {_fmt(result['refuse_rate'])} | 检索无结果的比例（不含阈值拒答） |",
        f"| P50 耗时 | {_fmt(result['p50_ms'])} ms | 单次检索中位数 |",
        f"| P95 耗时 | {_fmt(result['p95_ms'])} ms | 长尾耗时，对照 1.5s 预算 |",
        "",
    ]
    if result["failures"]:
        lines.append("## 异常问题")
        lines.append("")
        for failure in result["failures"][:20]:
            lines.append(f"- {failure['question']}：`{failure['error']}`")
        lines.append("")
    target.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    """入口。"""
    args = parse_args()
    try:
        questions = load_questions(args.questions)
    except (FileNotFoundError, ValueError) as exc:
        print(f"读取问题集失败：{exc}")
        return 1
    if args.limit > 0:
        questions = questions[: args.limit]

    try:
        result = evaluate(questions, top_k=args.top_k)
    except Exception as exc:
        print(f"评测执行失败：{exc}")
        return 1

    write_report(result, args.output)
    print(
        f"评测完成：样本 {result['total']}，Recall@{result['top_k']}={_fmt(result['recall_at_k'])}，"
        f"P95={_fmt(result['p95_ms'])}ms → {args.output}"
    )
    if result["failures"]:
        print(f"其中 {len(result['failures'])} 条出现异常，详情见报告。")
    return 0


def _percentile(sorted_values: list[float], ratio: float) -> float:
    """线性插值求分位数（样本量小，避免依赖 numpy）。"""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = (len(sorted_values) - 1) * max(0.0, min(1.0, ratio))
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def _fmt(value: object) -> str:
    """格式化数值；None 显示为 -，避免报告里出现 null。"""
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.4f}" if value <= 1 else f"{value:.1f}"
    return str(value)


if __name__ == "__main__":
    raise SystemExit(main())
