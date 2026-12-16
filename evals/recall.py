"""Compare search configurations with python -m evals.recall."""

import json
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from helpdesk import store
from helpdesk.rag.retrieval import retrieve

ChunkId = Annotated[str, Field(pattern=r"^[a-z0-9-]+#[1-9][0-9]*$")]


class GoldenCase(BaseModel):
    """A question and the citation IDs accepted as relevant answers."""

    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=1)
    chunk_ids: list[ChunkId] = Field(min_length=1)


GOLDEN_SET = TypeAdapter(Annotated[list[GoldenCase], Field(min_length=1)])


def evaluate(golden: list[dict], *, ngram_size: int) -> dict:
    """Count one hit per question if any expected section appears in the top three."""
    cases = GOLDEN_SET.validate_python(golden)
    misses = []
    for case in cases:
        top = retrieve(case.question, 3, ngram_size=ngram_size)
        retrieved = [chunk.id for chunk in top]
        if set(retrieved).isdisjoint(case.chunk_ids):
            misses.append({**case.model_dump(), "retrieved": retrieved})

    total = len(cases)
    hits = total - len(misses)
    return {"hits": hits, "total": total, "recall_at_3": hits / total, "misses": misses}


def main() -> None:
    """Print misses and save reproducible scores for each retrieval configuration."""
    path = store.ROOT / "evals/golden.json"
    golden = json.loads(path.read_text(encoding="utf-8"))
    results = {}
    for size in (0, 3, 4, 5, 6):
        name = f"bm25+{size}-grams" if size else "bm25"
        result = evaluate(golden, ngram_size=size)
        results[name] = result
        fraction = f"{result['hits']}/{result['total']}"
        print(f"{name} Recall@3 = {result['recall_at_3']:.2%} ({fraction})")
        for miss in result["misses"]:
            print(f"  Miss: {miss['question']}")
            print(f"    Expected {miss['chunk_ids']}, got {miss['retrieved']}")
    store.write_state(store.ROOT / "runs/recall", "results.json", results)


if __name__ == "__main__":
    main()
