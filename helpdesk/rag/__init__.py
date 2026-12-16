"""Search dorm policies and provide the interface for cited answers."""

from helpdesk.contracts import Chunk, Context, Reply
from helpdesk.rag.retrieval import DEFAULT_NGRAM_SIZE, retrieve

STUB = True  # Keep the answer pipeline disabled until citation checking is ready.


def search(query: str, k: int = 3) -> list[Chunk]:
    """Return up to k matching policy sections, most relevant first."""
    return retrieve(query, k, ngram_size=DEFAULT_NGRAM_SIZE)


def check_citations(text: str, chunks: list[Chunk]) -> list[str]:
    """Placeholder for checking each sentence against the supplied chunk IDs."""
    return []


def answer(question: str, ctx: Context) -> Reply:
    """Defer to staff until the cited answer pipeline is available."""
    return Reply(text="", status="handoff", reason="Policy answers are not implemented yet")
