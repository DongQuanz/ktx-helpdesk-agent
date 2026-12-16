"""Nghiệm thu phần RAG và reviewer. Tự bật khi xóa STUB trong helpdesk/rag và helpdesk/reviewer.py."""
import json

import pytest

from helpdesk import rag, reviewer, rules, store
from helpdesk.contracts import Chunk, Reply
from tests.fakes import ScriptedLLM, say

rag_ready = pytest.mark.skipif(getattr(rag, "STUB", False), reason="rag chưa xong")
reviewer_ready = pytest.mark.skipif(getattr(reviewer, "STUB", False), reason="reviewer chưa xong")
DOCS = {"rut-phong", "dich-vu-theo-ky", "do-dung", "thanh-toan", "noi-quy", "dang-ky-phong", "faq"}
CHUNKS = [Chunk(id="rut-phong#1", title="Trước ngày nhận phòng", text="Rút trước ngày nhận phòng được hoàn 100%."),
          Chunk(id="rut-phong#2", title="Sau khi nhận phòng", text="Rút trong 14 ngày đầu được hoàn 70%.")]


@rag_ready
def test_knowledge_base_has_the_agreed_documents():
    assert {path.stem for path in (store.ROOT / "kb").glob("*.md")} == DOCS


@rag_ready
def test_recall_at_3_on_the_golden_set():
    golden = json.loads((store.ROOT / "evals" / "golden.json").read_text(encoding="utf-8"))
    assert len(golden) >= 8
    hits = sum(bool({c.id for c in rag.search(g["question"], k=3)} & set(g["chunk_ids"])) for g in golden)
    assert hits / len(golden) >= 0.75


@rag_ready
def test_citation_checker():
    assert rag.check_citations("Rút trước ngày nhận phòng được hoàn 100% [rut-phong#1]. Trong 14 ngày đầu hoàn 70% [rut-phong#2].", CHUNKS) == []
    assert rag.check_citations("Bạn được hoàn 70%.", CHUNKS)
    assert rag.check_citations("Bạn được hoàn 70% [rut-phong#9].", CHUNKS)
    assert rag.check_citations("Bạn được hoàn 70% [rut-phong#2]. Văn phòng tặng thêm voucher.", CHUNKS)


@rag_ready
def test_answer_returns_only_verified_citations(make_ctx):
    question = "Rút phòng sau khi nhận phòng thì được hoàn bao nhiêu phần trăm?"
    top = rag.search(question)[0].id
    good = rag.answer(question, make_ctx(ScriptedLLM(say(f"Bạn được hoàn 70% trong 14 ngày đầu [{top}]."))))
    assert good.status == "done" and good.citations == [top]
    assert rag.answer(question, make_ctx(ScriptedLLM(say("Bạn luôn được hoàn 100% [bia-dat#9].")))).status == "handoff"


@rag_ready
def test_answer_can_cite_the_students_own_case(make_ctx):
    """KT1026 đã ở 11 ngày: hoàn 70% của 4.800.000đ, lấy từ rules.case_chunk."""
    llm = ScriptedLLM(say(f"Nếu rút hôm nay, bạn được hoàn 3.360.000đ [{rules.CASE_ID}]."))
    ctx = make_ctx(llm, "0900000002")
    ctx.order_id = "KT1026"
    reply = rag.answer("Em rút phòng bây giờ thì được hoàn bao nhiêu?", ctx)
    assert reply.status == "done" and rules.CASE_ID in reply.citations
    assert "3.360.000đ" in str(llm.requests[0])


@rag_ready
def test_other_peoples_case_is_never_shown_to_the_model(make_ctx):
    llm = ScriptedLLM(say("Bạn gửi mình số điện thoại nhé."))
    ctx = make_ctx(llm, "0900000009")
    ctx.order_id = "KT1026"
    rag.answer("Đơn KT1026 rút bây giờ được hoàn bao nhiêu?", ctx)
    assert "3.360.000đ" not in str(llm.requests)


@reviewer_ready
def test_reviewer_blocks_a_wrong_policy_answer(make_ctx):
    ctx = make_ctx(ScriptedLLM(say(json.dumps({"ok": False, "reason": "Sai tỷ lệ hoàn"}, ensure_ascii=False))))
    wrong = Reply(text="Rút phòng lúc nào cũng được hoàn 100% [rut-phong#2].", status="done", citations=["rut-phong#2"])
    assert not reviewer.review("Rút phòng được hoàn bao nhiêu?", wrong, ctx).ok
