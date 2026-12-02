"""P5.5: compare parent modes with local BGE-M3, isolated SQLite and exact cosine search.

Run from backend with `uv run --locked python -m app.services.memory.evaluate`.
This command never downloads a model or reads/writes a daily database or Milvus collection.
"""

import argparse
import asyncio
import hashlib
import json
import os
import resource
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from importlib.metadata import version
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.session import dispose_engine, get_engine, session_scope
from app.integrations.embeddings import EmbeddingUnavailable, get_embedder
from app.integrations.vectorstore import close_vector_store, get_vector_store
from app.repositories import memory as repo
from app.services.memory.maintenance import reconcile
from app.services.memory.recall import recall_memory


@dataclass(frozen=True)
class Case:
    key: str
    parent: str
    title: str
    body: str
    query: str
    event_id: str | None = None


CASES = (
    Case("order", "output_pref", "结论先行", "先给结论和方向，再解释为什么。", "回答怎样安排先后顺序？先把最后的判断告诉我。"),
    Case("decimal", "output_pref", "十进制赔率", "赔率只显示欧洲盘小数，比如 1.90。", "不要用美式正负号，我平时想看哪种赔率格式？"),
    Case("tables", "output_pref", "两列对照表", "列出主队和客队的数据对照，最后用一句话总结。", "两支球队的数据怎么并排比较？"),
    Case("rest", "method_pref", "赛程密度", "关注背靠背与三天两赛，疲劳会影响防守。", "连续作战是否容易带来防守退步？"),
    Case("whole", "method_pref", "只看全场盘口", "分析全场让分和总分，不讨论首节和球员道具。", "不要第一节和球员数据，应该留哪些赛前玩法？"),
    Case("pace", "event_research", "转换进攻快慢", "本场看攻防转换快慢与回合数变化，影响大分。", "这场节奏加快可能让总分走势怎么变？", "eval-game"),
    Case("bench", "event_research", "轮换深度", "本场主力下场后关注替补阵容的得分落差。", "这场双方第二阵容上场后火力会掉多少？", "eval-game"),
    Case("spurs", "team_focus", "关注圣安东尼奥", "关注马刺年轻内线和对手的篮板保护。", "我长期关心文班亚马所在的球队及其内线对位吗？"),
    Case("closing", "review_notes", "收盘线复核", "回顾预测时对照发布的让分与最后关盘报价。", "赛后怎么检查预判有没有拿到更好的线？"),
    Case("passes", "review_notes", "保留放弃理由", "胜率不足时要保存观望依据，不能只统计出手。", "复盘时为什么还需要看没有选边的比赛？"),
)


def _prepare(rows: tuple[Case, ...]):
    Base.metadata.create_all(get_engine())  # Only the newly created temporary SQLite database.
    ids = {}
    with session_scope() as session:
        repo.seed_parents(session)
        for row in rows:
            parent = repo.get_parent_by_key(session, row.parent)
            event_id = row.event_id
            child = repo.insert_child(session, parent_id=parent.id, title=row.title, body=row.body,
                                      kind="observation", status="active", source_kind="maintenance",
                                      source_ref="recall-eval", source_label="固定评测", event_id=event_id,
                                      scope_kind="event" if event_id else "global", scope_key=event_id)
            ids[row.key] = child.id
    return ids


def _peak_mib() -> float:
    scale = 1024 * 1024 if sys.platform == "darwin" else 1024
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / scale, 1)


MODES = ("off", "boost", "filter")
MIN_HITS = 8
CONTROLS = {"translation": "凯尔特语的星期四怎么说？", "garden": "芍药如何分株？", "bread": "面团怎么判断发酵完成？"}


def _raw_scores(settings: Settings, ids: dict[str, str]) -> dict:
    # Positive matches and explicit unrelated controls before any recall filtering.
    queries = {**{row.key: row.query for row in CASES}, **CONTROLS}
    vectors = get_embedder(settings).embed_texts(list(queries.values()), timeout=60)
    store = get_vector_store()
    now = int(datetime.now(UTC).timestamp())
    results = {}
    for key, vector in zip(queries, vectors, strict=True):
        scores = dict(store.search_children(vector, len(ids), now_epoch=now))
        results[key] = {name: scores[id_] for name, id_ in ids.items()}
    return {
        "positive": {row.key: results[row.key][row.key] for row in CASES},
        "unrelated": {key: results[key] for key in CONTROLS},
    }


async def _evaluate(settings: Settings, ids: dict[str, str]) -> dict:
    result = {}
    for mode in MODES:
        current = settings.model_copy(update={"memory_parent_recall": mode})
        cases = []
        for row in CASES:
            recall = await recall_memory(current, row.query, row.event_id or "")
            found = next((rank for rank, note in enumerate(recall.notes, 1) if note.id == ids[row.key]), None)
            cases.append({"key": row.key, "rank": found, "ms": recall.elapsed_ms, "reason": recall.reason})
        ordered_ms = sorted(case["ms"] for case in cases)
        result[mode] = {"hits": sum(case["rank"] is not None for case in cases),
                        "p95_ms": ordered_ms[ceil(len(ordered_ms) * .95) - 1], "cases": cases}
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", choices=("cpu", "mps"), default="cpu")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="doghunt-recall-eval-") as folder:
        os.environ.update(DOGHUNT_DATABASE_URL=f"sqlite:///{Path(folder) / 'eval.sqlite'}",
                          DOGHUNT_VECTORSTORE_PROVIDER="fake", DOGHUNT_EMBEDDING_PROVIDER="local",
                          DOGHUNT_EMBEDDING_MODEL="BAAI/bge-m3", DOGHUNT_EMBEDDING_DEVICE=args.device,
                          DOGHUNT_EMBEDDING_DIM="1024", DOGHUNT_EMBEDDING_BATCH_SIZE="8",
                          DOGHUNT_EMBEDDING_MAX_TOKENS="512", DOGHUNT_MEMORY_MODE="on", DOGHUNT_MEMORY_WRITE="false",
                          DOGHUNT_MEMORY_TIMEOUT_MS="800", DOGHUNT_MEMORY_MIN_SCORE="0.35",
                          DOGHUNT_MEMORY_RECALL_TOP_K="8", DOGHUNT_MEMORY_BUDGET_CHARS="1500",
                          HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        get_settings.cache_clear()
        settings = get_settings()
        before_load = _peak_mib()
        started = perf_counter()
        try:
            get_embedder(settings).warmup()
        except EmbeddingUnavailable:
            print("P5.5 未运行：本机 BGE-M3 缓存权重或可选 Python 依赖不可用。未下载或改动日常库。", file=sys.stderr)
            return 2
        load_ms = round((perf_counter() - started) * 1000)
        loaded_mib = _peak_mib()
        try:
            ids = _prepare(CASES)
            indexed = reconcile(settings, full=True)
            if indexed.failed or indexed.indexed != len(CASES) + 5:
                print("P5.5 未运行：隔离评测索引构建不完整。", file=sys.stderr)
                return 2
            try:
                scores = _raw_scores(settings, ids)  # Outside the per-query latency measurement.
            except (EmbeddingUnavailable, KeyError):
                print("P5.5 未运行：评测嵌入或原始分数不完整。", file=sys.stderr)
                return 2
            modes = asyncio.run(_evaluate(settings, ids))
            eligible = [mode for mode in MODES if modes[mode]["hits"] >= MIN_HITS]
            # Prefer the simpler current default on ties. This is a recommendation, not a config change.
            recommended = max(eligible, key=lambda mode: modes[mode]["hits"], default=None)
            fixture = json.dumps({"cases": [asdict(case) for case in CASES], "controls": CONTROLS}, sort_keys=True)
            print(json.dumps({"model": settings.embedding_model, "device": args.device,
                              "versions": {package: version(package) for package in
                                           ("sentence-transformers", "torch", "transformers")},
                              "fixture_sha256": hashlib.sha256(fixture.encode()).hexdigest(),
                              "store": "isolated SQLite + exact cosine (not Milvus performance)",
                              "recall": {"min_score": settings.memory_min_score, "top_k": settings.memory_recall_top_k,
                                         "budget_chars": settings.memory_budget_chars, "timeout_ms": settings.memory_timeout_ms},
                              "load_ms": load_ms, "before_peak_mib": before_load, "loaded_peak_mib": loaded_mib,
                              "end_peak_mib": _peak_mib(), "scores": scores, "modes": modes,
                              "recommended_mode": recommended}, indent=2, ensure_ascii=False, allow_nan=False))
            return 0 if recommended is not None else 1
        finally:
            dispose_engine()
            close_vector_store()


if __name__ == "__main__":
    sys.exit(main())
