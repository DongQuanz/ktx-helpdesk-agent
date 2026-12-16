"""Rank Markdown policy sections with BM25 over words and character n-grams."""

import math
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterator
from functools import lru_cache
from heapq import nsmallest
from pathlib import Path

from helpdesk import kb, store
from helpdesk.contracts import Chunk

DEFAULT_NGRAM_SIZE = 6
WORD = re.compile(r"[^\W_]+")
K1 = 1.5  # Term frequency saturation.
B = 0.75  # Document length normalization.
Revision = tuple[tuple[str, int, int], ...]


def _terms(text: str, ngram_size: int) -> Iterator[str]:
    """Yield original words for the baseline or folded words and overlapping n-grams."""
    text = unicodedata.normalize("NFC", text.casefold())
    if ngram_size == 0:
        for match in WORD.finditer(text):
            yield match.group()
        return

    # Vietnamese đ does not decompose into a base letter and a combining mark.
    text = unicodedata.normalize("NFD", text.replace("đ", "d"))
    folded = "".join(char for char in text if not unicodedata.combining(char))
    words = WORD.findall(folded)
    yield from words

    # Preserve word boundaries and keep n-grams distinct from whole words.
    phrase = " ".join(words)
    for start in range(len(phrase) - ngram_size + 1):
        yield "#" + phrase[start:start + ngram_size]


class BM25Index:
    """Store each term's score only for the sections that contain it."""

    def __init__(self, chunks: list[Chunk], ngram_size: int) -> None:
        """Precompute BM25 weights once for a snapshot of the knowledge base."""
        if ngram_size < 0:
            raise ValueError("ngram_size must be non-negative")
        self.chunks = chunks
        self.ngram_size = ngram_size
        self.postings: dict[str, list[tuple[int, float]]] = defaultdict(list)
        if not chunks:
            return

        counts = [Counter(_terms(f"{c.title} {c.text}", ngram_size)) for c in chunks]
        average_length = sum(doc.total() for doc in counts) / len(chunks)
        if average_length == 0:
            return

        document_frequency = Counter(term for doc in counts for term in doc)
        for index, doc in enumerate(counts):
            length_penalty = K1 * (1 - B + B * doc.total() / average_length)
            for term, frequency in doc.items():
                matches = document_frequency[term]
                idf = math.log1p((len(chunks) - matches + 0.5) / (matches + 0.5))
                weight = idf * frequency * (K1 + 1) / (frequency + length_penalty)
                self.postings[term].append((index, weight))

    def search(self, query: str, k: int) -> list[Chunk]:
        """Score each known term once and break ties by file and section order."""
        if k <= 0 or not self.postings:
            return []

        terms = {term for term in _terms(query, self.ngram_size) if term in self.postings}
        scores: dict[int, float] = defaultdict(float)
        for term in sorted(terms):
            for index, weight in self.postings[term]:
                scores[index] += weight

        best = nsmallest(k, scores, key=lambda index: (-scores[index], index))
        return [self.chunks[index].model_copy() for index in best]


def _revision(directory: Path) -> Revision:
    """Track file changes without reading every document on each query."""
    files = []
    for path in sorted(directory.glob("*.md")):
        stat = path.stat()
        files.append((path.name, stat.st_size, stat.st_mtime_ns))
    return tuple(files)


@lru_cache(maxsize=8)
def _index(directory: Path, ngram_size: int, revision: Revision) -> BM25Index:
    """Reuse an index until a Markdown file is added, edited, or removed."""
    chunks = kb.load(directory)
    for chunk in chunks:
        if not chunk.title or not chunk.text:
            raise ValueError(f"Missing title or body in {chunk.id}")
    return BM25Index(chunks, ngram_size)


def retrieve(query: str, k: int, *, ngram_size: int) -> list[Chunk]:
    """Search the current policy files using the requested tokenization."""
    if k <= 0 or not query.strip():
        return []
    directory = store.ROOT / "kb"
    return _index(directory, ngram_size, _revision(directory)).search(query, k)
