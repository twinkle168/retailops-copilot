from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx
import jieba

from ..config import KNOWLEDGE_DIR, ROOT_DIR


SYNONYMS = {
    "营业额": "净销售额 销售额 收入",
    "营收": "净销售额 销售额 收入",
    "gmv": "净销售额 销售额",
    "取消单": "取消订单 取消金额 取消率",
    "退单": "取消订单 退货",
    "客户分层": "rfm 客群 客户分群",
    "rfm": "输入范围与快照日 最近一次购买 去重有效订单数 有效销售额 天数",
    "高价值客户": "冠军客户 rfm 高贡献",
    "赚多少钱": "利润 成本 毛利 边界",
    "库存": "库存 缺货 边界 不存在",
    "利润": "利润 成本 毛利 边界 不存在",
    "预测": "预测 未来 边界",
}

ASCII_TOKEN = re.compile(r"[a-z0-9_]+")
CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")


def tokenize(text: str, expand: bool = False) -> list[str]:
    lowered = text.lower()
    expanded = lowered
    if expand:
        extra = [terms for phrase, terms in SYNONYMS.items() if phrase in lowered]
        if extra:
            expanded = lowered + " " + " ".join(extra)
    tokens: list[str] = []
    for token in jieba.lcut(expanded):
        token = token.strip()
        if len(token) > 1 and not re.fullmatch(r"[\W_]+", token):
            tokens.append(token)
    tokens.extend(ASCII_TOKEN.findall(expanded))
    # Character bigrams keep recall when a new business phrase is not in jieba's dictionary.
    for run in CJK_RUN.findall(expanded):
        tokens.extend(run[i : i + 2] for i in range(max(0, len(run) - 1)))
    return tokens


@dataclass(frozen=True)
class RetrievedPassage:
    id: str
    title: str
    source: str
    anchor: str
    content: str
    score: float
    retrievers: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class OllamaEmbedder:
    """Minimal Ollama embedding client used by the dense retriever."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 12.0,
    ) -> None:
        self.base_url = (
            base_url or os.getenv("RETAILOPS_OLLAMA_URL", "http://127.0.0.1:11434")
        ).rstrip("/")
        self.model = model or os.getenv("RETAILOPS_EMBED_MODEL", "bge-m3").strip()
        self.timeout = timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        response = httpx.post(
            f"{self.base_url}/api/embed",
            json={"model": self.model, "input": texts},
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        embeddings = payload.get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != len(texts):
            raise RuntimeError("Ollama 返回的 embeddings 数量与输入不一致")
        vectors: list[list[float]] = []
        dimension: int | None = None
        for raw in embeddings:
            if not isinstance(raw, list) or not raw:
                raise RuntimeError("Ollama 返回了空向量")
            if dimension is None:
                dimension = len(raw)
            elif len(raw) != dimension:
                raise RuntimeError("Ollama 返回的向量维度不一致")
            vector = [float(value) for value in raw]
            if not all(math.isfinite(value) for value in vector):
                raise RuntimeError("Ollama 返回了非有限浮点数")
            vectors.append(vector)
        return vectors


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if norm <= 1e-12:
        raise RuntimeError("embedding 向量范数为 0，无法计算余弦相似度")
    return [value / norm for value in vector]


def _dot(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        raise RuntimeError("查询向量与知识库向量维度不一致")
    return sum(a * b for a, b in zip(left, right))


class KnowledgeBase:
    """Markdown runbook retriever with BM25, bge-m3 dense and RRF hybrid modes."""

    def __init__(
        self,
        directory: Path | str | None = None,
        *,
        mode: str | None = None,
        embedder: Any | None = None,
        cache_dir: Path | str | None = None,
    ) -> None:
        self.directory = Path(directory) if directory else KNOWLEDGE_DIR
        self.mode = (
            mode or os.getenv("RETAILOPS_RETRIEVAL_MODE", "bm25")
        ).strip().lower()
        if self.mode not in {"bm25", "dense", "hybrid"}:
            raise ValueError("RETAILOPS_RETRIEVAL_MODE 只能是 bm25、dense 或 hybrid")
        self.embedder = embedder or OllamaEmbedder()
        configured_cache = os.getenv("RETAILOPS_EMBEDDING_CACHE_DIR")
        self.cache_dir = (
            Path(cache_dir)
            if cache_dir
            else (
                Path(configured_cache).expanduser()
                if configured_cache
                else ROOT_DIR / "data" / "cache" / "embeddings"
            )
        )
        self._passages: list[dict[str, Any]] = []
        self._idf: dict[str, float] = {}
        self._avgdl = 1.0
        self._loaded = False
        self._lock = threading.RLock()
        self._dense_vectors: list[list[float]] | None = None
        self._query_cache: dict[str, list[float]] = {}

    @staticmethod
    def _slug(title: str) -> str:
        return re.sub(r"\s+", "-", title.strip().lower())

    def _load(self) -> None:
        with self._lock:
            if self._loaded:
                return
            passages: list[dict[str, Any]] = []
            for path in sorted(self.directory.glob("*.md")):
                raw = path.read_text(encoding="utf-8")
                doc_title = next(
                    (line[2:].strip() for line in raw.splitlines() if line.startswith("# ")),
                    path.stem,
                )
                chunks = re.split(r"(?m)^##\s+", raw)
                for chunk in chunks[1:]:
                    heading, _, body = chunk.partition("\n")
                    title = heading.strip()
                    content = body.strip()
                    pid = f"{path.stem}:{self._slug(title)}"
                    dense_text = f"{doc_title}\n{title}\n{content}"
                    passages.append(
                        {
                            "id": pid,
                            "title": title,
                            "document": doc_title,
                            "source": f"knowledge_base/{path.name}",
                            "anchor": self._slug(title),
                            "content": content,
                            "tokens": tokenize(f"{doc_title} {title} {content}", expand=False),
                            "raw": f"{doc_title} {title} {content}".lower(),
                            "dense_text": dense_text,
                        }
                    )
            if not passages:
                raise RuntimeError(f"知识库为空：{self.directory}")
            document_frequency: Counter[str] = Counter()
            for passage in passages:
                document_frequency.update(set(passage["tokens"]))
            total = len(passages)
            self._idf = {
                token: math.log(1 + (total - frequency + 0.5) / (frequency + 0.5))
                for token, frequency in document_frequency.items()
            }
            self._avgdl = sum(len(item["tokens"]) for item in passages) / total
            self._passages = passages
            self._loaded = True

    def _corpus_hash(self) -> str:
        digest = hashlib.sha256()
        digest.update(str(getattr(self.embedder, "model", "")).encode("utf-8"))
        for passage in self._passages:
            digest.update(b"\0")
            digest.update(passage["id"].encode("utf-8"))
            digest.update(b"\0")
            digest.update(passage["dense_text"].encode("utf-8"))
        return digest.hexdigest()

    def _cache_path(self, corpus_hash: str) -> Path:
        model_name = re.sub(r"[^a-zA-Z0-9_.-]+", "-", str(getattr(self.embedder, "model", "embedding")))
        return self.cache_dir / f"{model_name}-{corpus_hash[:16]}.json"

    def _read_vector_cache(self, corpus_hash: str) -> list[list[float]] | None:
        path = self._cache_path(corpus_hash)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("corpus_hash") != corpus_hash:
                return None
            raw_vectors = payload.get("vectors")
            if not isinstance(raw_vectors, list) or len(raw_vectors) != len(self._passages):
                return None
            vectors = [_normalize([float(value) for value in row]) for row in raw_vectors]
            dimension = len(vectors[0])
            if any(len(row) != dimension for row in vectors):
                return None
            return vectors
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            return None

    def _write_vector_cache(self, corpus_hash: str, vectors: list[list[float]]) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path = self._cache_path(corpus_hash)
            temporary = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
            temporary.write_text(
                json.dumps(
                    {
                        "model": getattr(self.embedder, "model", ""),
                        "corpus_hash": corpus_hash,
                        "vectors": vectors,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            os.replace(temporary, path)
        except OSError:
            # The embedding cache is an optimization; retrieval still works in memory.
            return

    def _ensure_dense_vectors(self) -> list[list[float]]:
        self._load()
        if self._dense_vectors is not None:
            return self._dense_vectors
        with self._lock:
            if self._dense_vectors is not None:
                return self._dense_vectors
            corpus_hash = self._corpus_hash()
            cached = self._read_vector_cache(corpus_hash)
            if cached is not None:
                self._dense_vectors = cached
                return cached
            raw_vectors = self.embedder.embed(
                [passage["dense_text"] for passage in self._passages]
            )
            vectors = [_normalize(row) for row in raw_vectors]
            dimension = len(vectors[0]) if vectors else 0
            if len(vectors) != len(self._passages) or any(
                len(row) != dimension for row in vectors
            ):
                raise RuntimeError("知识库 embedding 数量或维度不一致")
            self._dense_vectors = vectors
            self._write_vector_cache(corpus_hash, vectors)
            return vectors

    def _query_vector(self, query: str) -> list[float]:
        cached = self._query_cache.get(query)
        if cached is not None:
            return cached
        vectors = self.embedder.embed([query])
        if len(vectors) != 1:
            raise RuntimeError("Ollama 查询 embedding 数量不正确")
        vector = _normalize(vectors[0])
        if len(self._query_cache) >= 256:
            self._query_cache.clear()
        self._query_cache[query] = vector
        return vector

    def _bm25_hits(self, query: str) -> list[tuple[float, dict[str, Any]]]:
        query_tokens = tokenize(query, expand=True)
        if not query_tokens:
            return []
        query_counts = Counter(query_tokens)
        query_lower = query.lower()
        scored: list[tuple[float, dict[str, Any]]] = []
        k1, b = 1.5, 0.75
        for passage in self._passages:
            counts = Counter(passage["tokens"])
            length = len(passage["tokens"])
            score = 0.0
            for token, query_frequency in query_counts.items():
                tf = counts.get(token, 0)
                if not tf:
                    continue
                idf = self._idf.get(token, 0.0)
                denominator = tf + k1 * (1 - b + b * length / self._avgdl)
                score += idf * (tf * (k1 + 1) / denominator) * (1 + math.log(query_frequency))
            title_lower = f"{passage['document']} {passage['title']}".lower()
            for phrase in SYNONYMS:
                if phrase in query_lower and phrase in title_lower:
                    score *= 1.25
            scored.append((score, passage))
        scored.sort(key=lambda item: (-item[0], item[1]["id"]))
        return scored

    def _bm25_search(
        self, query: str, top_k: int, min_score: float = 0.0
    ) -> list[RetrievedPassage]:
        scored = self._bm25_hits(query)
        scored = [(score, passage) for score, passage in scored if score > min_score]
        return [
            RetrievedPassage(
                id=item["id"],
                title=item["title"],
                source=item["source"],
                anchor=item["anchor"],
                content=item["content"],
                score=round(score, 4),
                retrievers=("bm25",),
            )
            for score, item in scored[:top_k]
        ]

    def _dense_hits(
        self, query: str, min_score: float = 0.0
    ) -> list[tuple[float, dict[str, Any]]]:
        vectors = self._ensure_dense_vectors()
        query_vector = self._query_vector(query)
        scored = [
            (_dot(query_vector, vector), passage)
            for vector, passage in zip(vectors, self._passages)
        ]
        scored = [(score, passage) for score, passage in scored if score > min_score]
        scored.sort(key=lambda item: (-item[0], item[1]["id"]))
        return scored

    def _dense_search(
        self, query: str, top_k: int, min_score: float = 0.0
    ) -> list[RetrievedPassage]:
        scored = self._dense_hits(query, min_score=min_score)
        return [
            RetrievedPassage(
                id=passage["id"],
                title=passage["title"],
                source=passage["source"],
                anchor=passage["anchor"],
                content=passage["content"],
                score=round(score, 6),
                retrievers=("dense",),
            )
            for score, passage in scored[:top_k]
        ]

    def _fallback_to_bm25(
        self, query: str, top_k: int, min_score: float
    ) -> list[RetrievedPassage]:
        hits = self._bm25_hits(query)
        hits = [(score, passage) for score, passage in hits if score > min_score]
        return [
            RetrievedPassage(
                id=passage["id"],
                title=passage["title"],
                source=passage["source"],
                anchor=passage["anchor"],
                content=passage["content"],
                score=round(score, 4),
                retrievers=("bm25",),
            )
            for score, passage in hits[:top_k]
        ]

    def _hybrid_search(
        self, query: str, top_k: int, min_score: float = 0.0
    ) -> list[RetrievedPassage]:
        bm25_hits = self._bm25_hits(query)
        dense_hits = self._dense_hits(query)
        rrf: dict[str, float] = {}
        by_id: dict[str, dict[str, Any]] = {}
        sources: dict[str, set[str]] = {}
        for label, ranked in (("bm25", bm25_hits), ("dense", dense_hits)):
            for rank, (_, passage) in enumerate(ranked, start=1):
                pid = passage["id"]
                by_id[pid] = passage
                sources.setdefault(pid, set()).add(label)
                rrf[pid] = rrf.get(pid, 0.0) + 1.0 / (60 + rank)
        ordered = sorted(rrf, key=lambda pid: (-rrf[pid], pid))
        return [
            RetrievedPassage(
                id=by_id[pid]["id"],
                title=by_id[pid]["title"],
                source=by_id[pid]["source"],
                anchor=by_id[pid]["anchor"],
                content=by_id[pid]["content"],
                score=round(rrf[pid], 6),
                retrievers=tuple(sorted(sources[pid])),
            )
            for pid in ordered
            if rrf[pid] > min_score
        ][:top_k]

    def search(self, query: str, top_k: int = 3, min_score: float = 0.0) -> list[RetrievedPassage]:
        self._load()
        if self.mode == "bm25":
            return self._bm25_search(query, top_k, min_score=min_score)
        try:
            if self.mode == "dense":
                return self._dense_search(query, top_k, min_score=min_score)
            return self._hybrid_search(query, top_k, min_score=min_score)
        except Exception:
            # Dense retrieval is an enhancement, never a single point of failure.
            return self._fallback_to_bm25(query, top_k, min_score)

    def documents(self) -> list[dict[str, Any]]:
        self._load()
        grouped: dict[str, dict[str, Any]] = {}
        for path in sorted(self.directory.glob("*.md")):
            raw = path.read_text(encoding="utf-8")
            title = next(
                (line[2:].strip() for line in raw.splitlines() if line.startswith("# ")),
                path.stem,
            )
            grouped[path.name] = {
                "filename": path.name,
                "title": title,
                "content": raw,
                "sections": sum(1 for line in raw.splitlines() if line.startswith("## ")),
            }
        return list(grouped.values())

