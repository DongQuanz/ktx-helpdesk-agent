"""Chạy python -m evals.recall để so sánh các cách tìm trên cùng bộ câu hỏi."""
import json

from helpdesk import store
from helpdesk.rag.retrieval import retrieve


def evaluate(golden: list[dict], *, n: int) -> dict:
    if not golden:
        raise ValueError("Bộ câu hỏi đánh giá đang trống.")
    misses = []
    for case in golden:
        top = [c.id for c in retrieve(case["question"], 3, n=n)]
        if not set(top).intersection(case["chunk_ids"]):
            misses.append({**case, "retrieved": top})
    hits = len(golden) - len(misses)
    return {"hits": hits, "total": len(golden), "recall_at_3": hits / len(golden), "misses": misses}


def main():
    golden = json.loads((store.ROOT / "evals/golden.json").read_text(encoding="utf-8"))
    results = {}
    for n in (0, 3, 4, 5, 6):
        name = f"bm25+{n}-grams" if n else "bm25"
        result = evaluate(golden, n=n)
        results[name] = result
        print(f"{name} Recall@3 = {result['recall_at_3']:.2%} ({result['hits']}/{result['total']})")
        for miss in result["misses"]:
            print(f"  Trượt: {miss['question']} | Cần {miss['chunk_ids']}, tìm được {miss['retrieved']}")
    store.write_state(store.ROOT / "runs/recall", "results.json", results)


if __name__ == "__main__":
    main()
