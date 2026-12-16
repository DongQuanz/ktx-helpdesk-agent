"""Kiểm tra tìm kiếm ngay cả khi rag.answer còn là khung."""
import json
import unicodedata
from collections import Counter

import pytest

from evals.recall import evaluate
from helpdesk import rag, store
from helpdesk.rag.retrieval import load_chunks


def test_sections_have_stable_ids(tmp_path):
    (tmp_path / "rut-phong.md").write_text(
        "# Rút phòng\nLời mở đầu\n## Trước hạn\n\nNội dung.\n### Ghi chú\nChi tiết.\n"
        "## Sau hạn\nQuá hạn.\n", encoding="utf-8")
    first, second = load_chunks(tmp_path)
    assert (first.id, first.title, first.text) == ("rut-phong#1", "Trước hạn", "Nội dung.\n### Ghi chú\nChi tiết.")
    assert (second.id, second.title, second.text) == ("rut-phong#2", "Sau hạn", "Quá hạn.")


def test_knowledge_base_and_golden_set():
    chunks = load_chunks(store.ROOT / "kb")
    counts = Counter(c.id.split("#")[0] for c in chunks)
    assert len(counts) == 7 and all(3 <= n <= 6 for n in counts.values())
    assert all(c.title and c.text for c in chunks)
    ids = {c.id for c in chunks}
    golden = json.loads((store.ROOT / "evals/golden.json").read_text(encoding="utf-8"))
    assert len(golden) >= 8
    assert all(case["chunk_ids"] and set(case["chunk_ids"]) <= ids for case in golden)
    hits = sum(bool({c.id for c in rag.search(case["question"])} & set(case["chunk_ids"])) for case in golden)
    assert hits / len(golden) >= 0.75


@pytest.mark.parametrize("query", ["ĐÓNG CỔNG", "dong cong", unicodedata.normalize("NFD", "đóng cổng")])
def test_search_handles_vietnamese(query):
    result = rag.search(query, k=1)
    assert [c.id for c in result] == ["noi-quy#1"]


def test_search_limits_and_no_match():
    assert rag.search("  ?!") == []
    assert rag.search("zzzzzz") == []
    assert rag.search("phòng", k=0) == []
    assert rag.search("phòng", k=-1) == []
    results = rag.search("phòng", k=100)
    assert len(results) == len({c.id for c in results})
    assert results[:2] == rag.search("phòng", k=2)


def test_recall_counts_each_question_once_and_reports_misses():
    cases = [{"question": "đóng cổng", "chunk_ids": ["noi-quy#1", "noi-quy#2"]},
             {"question": "zzzzzz", "chunk_ids": ["faq#1"]}]
    result = evaluate(cases, n=6)
    assert result["recall_at_3"] == 0.5
    assert result["misses"] == [{**cases[1], "retrieved": []}]
