from __future__ import annotations

from pathlib import Path

import pytest

from retailops.rag import KnowledgeBase


def _write_corpus(tmp_path: Path) -> Path:
    directory = tmp_path / "kb"
    directory.mkdir()
    (directory / "accounting.md").write_text(
        "# 账务规则\n\n## 红字冲销\n\n取消交易会形成红字冲销，必须从正向发生额中扣除。\n",
        encoding="utf-8",
    )
    (directory / "returns.md").write_text(
        "# 售后规则\n\n## 退货政策\n\n如果客户退货，仓库签收后进入质检流程。\n",
        encoding="utf-8",
    )
    return directory


class _FakeEmbedder:
    model = "fake-bge"

    def __init__(self, *, broken: bool = False) -> None:
        self.broken = broken
        self.batches: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        if self.broken:
            raise RuntimeError("ollama unavailable")
        self.batches.append(texts)
        vectors = []
        for text in texts:
            if "撤单" in text or "冲销" in text:
                vectors.append([1.0, 0.0])
            else:
                vectors.append([0.0, 1.0])
        return vectors


def test_dense_finds_semantic_match_that_bm25_cannot_lexically_retrieve(tmp_path):
    directory = _write_corpus(tmp_path)
    embedder = _FakeEmbedder()
    bm25 = KnowledgeBase(directory, mode="bm25", embedder=embedder, cache_dir=tmp_path / "cache")
    dense = KnowledgeBase(directory, mode="dense", embedder=embedder, cache_dir=tmp_path / "cache")

    assert bm25.search("撤单如何记账？", top_k=2) == []
    dense_hits = dense.search("撤单如何记账？", top_k=2)
    assert dense_hits[0].id == "accounting:红字冲销"
    assert dense_hits[0].retrievers == ("dense",)
    assert embedder.batches[0] == [
        "账务规则\n红字冲销\n取消交易会形成红字冲销，必须从正向发生额中扣除。",
        "售后规则\n退货政策\n如果客户退货，仓库签收后进入质检流程。",
    ]


def test_hybrid_uses_rrf_fusion_and_marks_both_retrievers(tmp_path):
    directory = _write_corpus(tmp_path)
    embedder = _FakeEmbedder()
    hybrid = KnowledgeBase(
        directory, mode="hybrid", embedder=embedder, cache_dir=tmp_path / "cache"
    )
    hits = hybrid.search("退货怎么处理？", top_k=2)
    assert hits[0].id == "returns:退货政策"
    assert hits[0].retrievers == ("bm25", "dense")
    assert hits[0].score == pytest.approx(2 / 61, abs=1e-6)


@pytest.mark.parametrize("mode", ["dense", "hybrid"])
def test_dense_failure_falls_back_to_bm25(tmp_path, mode):
    directory = _write_corpus(tmp_path)
    kb = KnowledgeBase(
        directory,
        mode=mode,
        embedder=_FakeEmbedder(broken=True),
        cache_dir=tmp_path / "cache",
    )
    hits = kb.search("退货怎么处理？", top_k=1)
    assert hits
    assert hits[0].id == "returns:退货政策"
    assert hits[0].retrievers == ("bm25",)


def test_embedding_cache_reuses_corpus_vectors_but_embeds_each_query(tmp_path):
    directory = _write_corpus(tmp_path)
    cache_dir = tmp_path / "cache"
    first_embedder = _FakeEmbedder()
    first = KnowledgeBase(
        directory, mode="dense", embedder=first_embedder, cache_dir=cache_dir
    )
    first.search("撤单如何记账？", top_k=1)
    assert len(first_embedder.batches) == 2
    assert len(first_embedder.batches[0]) == 2

    second_embedder = _FakeEmbedder()
    second = KnowledgeBase(
        directory, mode="dense", embedder=second_embedder, cache_dir=cache_dir
    )
    second.search("撤单如何记账？", top_k=1)
    assert len(second_embedder.batches) == 1
    assert second_embedder.batches[0] == ["撤单如何记账？"]
    assert len(list(cache_dir.glob("fake-bge-*.json"))) == 1


def test_unknown_retrieval_mode_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        KnowledgeBase(_write_corpus(tmp_path), mode="magic")
