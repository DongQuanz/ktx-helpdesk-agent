"""Tìm kiếm cục bộ trên các mục Markdown trong kb/."""
import math
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path

from helpdesk import store
from helpdesk.contracts import Chunk


def load_chunks(directory: Path) -> list[Chunk]:
    chunks = []
    for path in sorted(directory.glob("*.md")):
        sections = re.split(r"^##[ \t]+", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
        for number, section in enumerate(sections[1:], start=1):
            title, _, body = section.partition("\n")
            chunks.append(Chunk(id=f"{path.stem}#{number}", title=title.strip(), text=body.strip()))
    return chunks


def _terms(text: str, n: int) -> list[str]:
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text.casefold()))
    if not n:
        return words
    # Giữ khoảng trắng để khớp cụm từ. Chữ đ không tự tách dấu khi dùng NFD.
    folded = unicodedata.normalize("NFD", " ".join(words).replace("đ", "d"))
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    # Tiền tố phân biệt cụm ký tự với từ đơn khi tính tần suất BM25.
    return folded.split() + ["#" + folded[i:i + n] for i in range(len(folded) - n + 1)]


class BM25:
    def __init__(self, chunks: list[Chunk], n: int):
        self.chunks = chunks
        self.counts = [Counter(_terms(f"{c.title} {c.text}", n)) for c in chunks]
        lengths = [sum(counts.values()) for counts in self.counts]
        size = len(chunks)
        average = sum(lengths) / size if size else 0
        self.k1, b = 1.5, 0.75
        self.norms = [self.k1 * (1 - b + b * length / (average or 1)) for length in lengths]
        df = Counter(term for counts in self.counts for term in counts)
        self.idf = {term: math.log1p((size - freq + 0.5) / (freq + 0.5)) for term, freq in df.items()}

    def top(self, query: list[str], k: int) -> list[Chunk]:
        terms = sorted(set(query).intersection(self.idf))
        ranked = []
        for chunk, counts, norm in zip(self.chunks, self.counts, self.norms):
            score = sum(self.idf[t] * counts[t] * (self.k1 + 1) / (counts[t] + norm)
                        for t in terms if t in counts)
            if score > 0:
                ranked.append((score, chunk))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        return [chunk.model_copy() for _, chunk in ranked[:k]]


@lru_cache(maxsize=8)
def _index(directory: Path, n: int) -> BM25:
    return BM25(load_chunks(directory), n)


def retrieve(query: str, k: int, *, n: int) -> list[Chunk]:
    """n = 0 dùng từ gốc, n > 0 dùng cả từ và cụm n ký tự sau khi bỏ dấu."""
    if k <= 0:
        return []
    return _index(store.ROOT / "kb", n).top(_terms(query, n), k)
