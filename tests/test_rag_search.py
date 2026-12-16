"""Exercise policy search independently of the unfinished answer pipeline."""

import json
import unicodedata
from collections import Counter
from pathlib import Path

import pytest

from evals.recall import evaluate, main
from helpdesk import rag, store
from helpdesk.contracts import Chunk
from helpdesk.rag.retrieval import BM25Index, DEFAULT_NGRAM_SIZE, load_chunks


def test_sections_have_stable_ids(tmp_path: Path) -> None:
    """Ignore the preamble, preserve nested headings and number each file separately."""
    (tmp_path / "beta.md").write_text("## Rules\nDetails.", encoding="utf-8")
    (tmp_path / "alpha.md").write_text(
        "\ufeff# Policy\r\nIntroduction\r\n## First\r\nBody.\r\n### Note\r\nDetails.\r\n"
        "## Second\r\nLast section.",
        encoding="utf-8",
    )
    assert load_chunks(tmp_path) == [
        Chunk(id="alpha#1", title="First", text="Body.\n### Note\nDetails."),
        Chunk(id="alpha#2", title="Second", text="Last section."),
        Chunk(id="beta#1", title="Rules", text="Details."),
    ]


@pytest.mark.parametrize(
    "section", ["##  \nBody", "## Missing body\n  ", "## Empty\n## Next\nBody"]
)
def test_incomplete_sections_report_their_id(tmp_path: Path, section: str) -> None:
    """Reject incomplete sections instead of silently shifting later citations."""
    (tmp_path / "policy.md").write_text(section, encoding="utf-8")
    with pytest.raises(ValueError, match="policy#1"):
        load_chunks(tmp_path)


def test_knowledge_base_and_golden_set() -> None:
    """Check document sizes, citation targets and public search recall."""
    chunks = load_chunks(store.ROOT / "kb")
    counts = Counter(chunk.id.split("#")[0] for chunk in chunks)
    assert len(counts) == 7
    assert all(3 <= count <= 6 for count in counts.values())

    ids = {chunk.id for chunk in chunks}
    golden = json.loads((store.ROOT / "evals/golden.json").read_text(encoding="utf-8"))
    assert len(golden) >= 8
    hits = 0
    for case in golden:
        expected = set(case["chunk_ids"])
        assert expected and expected <= ids
        if expected.intersection(chunk.id for chunk in rag.search(case["question"])):
            hits += 1
    assert hits / len(golden) >= 0.75


@pytest.mark.parametrize(
    "query", ["ĐÓNG CỔNG", "dong cong", unicodedata.normalize("NFD", "đóng cổng")]
)
def test_vietnamese_spelling_variants(query: str) -> None:
    """Resolve case, accents and decomposed Unicode to the same gate policy."""
    assert [chunk.id for chunk in rag.search(query, k=1)] == ["noi-quy#1"]


@pytest.mark.parametrize("query", ["", " \t\n", "?!...", "🧑‍🎓", "\u0301", "zzzzzz"])
def test_queries_without_matching_terms(query: str) -> None:
    """Never return arbitrary citations when there is no matching term."""
    assert rag.search(query) == []


@pytest.mark.parametrize("limit", [0, -1, -10**6])
def test_nonpositive_limits(limit: int) -> None:
    """Prevent negative limits from returning a slice of the results."""
    assert rag.search("phong", k=limit) == []


def test_empty_index() -> None:
    """Handle both a missing corpus and documents with no searchable characters."""
    punctuation = Chunk(id="empty#1", title="?", text="...")
    for chunks in ([], [punctuation]):
        assert BM25Index(chunks, DEFAULT_NGRAM_SIZE).search("test", 3) == []


def test_negative_ngram_size() -> None:
    """Reject invalid index settings before generating terms."""
    with pytest.raises(ValueError, match="ngram_size"):
        BM25Index([], -1)


def test_all_sections_tie() -> None:
    """Keep source order for ties even when every section matches and k is huge."""
    chunks = [Chunk(id=f"doc#{i}", title="Shared", text="Body") for i in range(1, 1001)]
    index = BM25Index(chunks, DEFAULT_NGRAM_SIZE)
    assert index.search("shared", 3) == chunks[:3]
    assert index.search("shared", 10**12) == chunks
    assert index.search("shared", 0) == []


def test_long_query_with_repeated_terms() -> None:
    """Ignore duplicate terms and still find a relevant phrase after a long prefix."""
    query = "zzzzzz " * 50_000 + "dong cong"
    assert rag.search(query, k=1) == rag.search("dong cong", k=1)


def test_repeated_known_terms_do_not_override_relevance() -> None:
    """Repeating a word must not multiply its BM25 contribution."""
    chunks = [
        Chunk(id="doc#1", title="Policy", text="Room deposit"),
        Chunk(id="doc#2", title="Policy", text="Room keys"),
    ]
    index = BM25Index(chunks, ngram_size=0)
    assert index.search("room " * 1000 + "keys", 2) == [chunks[1], chunks[0]]


def test_cached_index_is_isolated_from_callers() -> None:
    """Mutating an individual result must not change any later search."""
    result = rag.search("dong cong", k=1)[0]
    original = result.text
    result.text = "Modified"
    assert rag.search("dong cong", k=1)[0].text == original


def test_search_tracks_document_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Refresh a cached index after file creation, edits and removal."""
    monkeypatch.setattr(store, "ROOT", tmp_path)
    directory = tmp_path / "kb"
    directory.mkdir()
    assert rag.search("alpha") == []
    path = directory / "example.md"
    path.write_text("## Alpha\nBody", encoding="utf-8")
    assert rag.search("alpha")[0].id == "example#1"
    path.write_text("## Bravo\nReplacement body", encoding="utf-8")
    assert rag.search("alpha") == []
    assert rag.search("bravo")[0].id == "example#1"
    path.unlink()
    assert rag.search("bravo") == []


def test_recall_counts_each_question_once_and_reports_misses() -> None:
    """A question with several acceptable sources still counts as one hit."""
    cases = [
        {"question": "dong cong", "chunk_ids": ["noi-quy#1", "noi-quy#2"]},
        {"question": "zzzzzz", "chunk_ids": ["faq#1"]},
    ]
    result = evaluate(cases, ngram_size=DEFAULT_NGRAM_SIZE)
    assert result["recall_at_3"] == 0.5
    assert result["misses"] == [{**cases[1], "retrieved": []}]


@pytest.mark.parametrize("cases", [
    [],
    [{}],
    [{"question": " ", "chunk_ids": ["doc#1"]}],
    [{"question": "query", "chunk_ids": []}],
    [{"question": "query", "chunk_ids": "doc#1"}],
    [{"question": "query", "chunk_ids": [None]}],
    [{"question": "query", "chunk_ids": ["doc#0"]}],
    [{"question": "query", "chunk_ids": ["bad-id"]}],
])
def test_invalid_evaluation_data(cases: list[dict]) -> None:
    """Fail clearly on invalid examples before they distort recall."""
    with pytest.raises(ValueError):
        evaluate(cases, ngram_size=DEFAULT_NGRAM_SIZE)


def test_recall_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """Ensure the command saves and prints misses even when the corpus is empty."""
    monkeypatch.setattr(store, "ROOT", tmp_path)
    (tmp_path / "evals").mkdir()
    cases = [{"question": "missing", "chunk_ids": ["doc#1"]}]
    (tmp_path / "evals/golden.json").write_text(json.dumps(cases), encoding="utf-8")
    main()
    results = json.loads((tmp_path / "runs/recall/results.json").read_text(encoding="utf-8"))
    assert results["bm25"]["recall_at_3"] == 0
    assert results[f"bm25+{DEFAULT_NGRAM_SIZE}-grams"]["misses"] == [{**cases[0], "retrieved": []}]
    assert "Miss: missing" in capsys.readouterr().out
