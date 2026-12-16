import pytest

from helpdesk import reviewer, store
from helpdesk.app import handle
from helpdesk.contracts import Review
from helpdesk.llm import LLMError
from tests.fakes import ScriptedLLM, call, intent, say


@pytest.fixture(autouse=True)
def reviewer_off(monkeypatch):
    """Test luồng chính không phụ thuộc cách reviewer gọi model."""
    monkeypatch.setattr(reviewer, "review", lambda *args: Review(ok=True))


def test_second_session_uses_the_order_from_the_first(make_ctx):
    first = make_ctx(ScriptedLLM(intent("order_status", "KT1024"), say("Cho mình xin số điện thoại."),
                                 intent("order_status", phone="0900000001"), say("Đơn chờ nhận phòng.")))
    handle("Đơn KT1024 tới đâu rồi?", first)
    handle("0900000001", first)

    llm = ScriptedLLM(intent("order_status", phone="0900000001"), say("Đơn KT1024 chờ nhận phòng."))
    second = make_ctx(llm)
    handle("Mình là 0900000001, đơn hôm trước sao rồi?", second)
    assert second.session_id != first.session_id and second.order_id == "KT1024"
    system = llm.requests[-1][0]["content"]
    assert f"last_order_id: KT1024 (nguồn: phiên {first.session_id}, ngày 2026-12-16)" in system


def test_switching_customer_forgets_the_previous_one(make_ctx):
    ctx = make_ctx(ScriptedLLM(intent("order_status", "KT1024", "0900000001"), say("Chờ nhận phòng."),
                               intent("other", phone="0900000009"), say("Chào bạn.")))
    handle("Đơn KT1024, sđt 0900000001", ctx)
    handle("Giờ mình hỏi giúp bạn mình, số 0900000009", ctx)
    assert ctx.order_id is None and ctx.facts[0].value == "other"


def test_failures_become_a_ticket(make_ctx):
    stuck = make_ctx(ScriptedLLM(intent("order_status", "KT1024", "0900000001"),
                                 call("dorm_get_order", {"order_id": "KT1024"})))
    reply = handle("Đơn KT1024, sđt 0900000001", stuck)
    assert (reply.status, reply.ticket_id) == ("handoff", "TK0001") and "loop_detected" in reply.reason
    assert len(store.read_state(stuck.state_dir, "tickets.json", [])) == 1


def test_llm_outage_is_reported_not_raised(make_ctx):
    def down(*args, **kwargs):
        raise LLMError("Lỗi API (HTTP 429).")
    assert handle("chào văn phòng", make_ctx(down)).status == "handoff"


def test_rejected_answer_is_not_sent(make_ctx, monkeypatch):
    monkeypatch.setattr(reviewer, "review", lambda *args: Review(ok=False, reason="sai số ngày"))
    reply = handle("chào văn phòng", make_ctx(ScriptedLLM(intent("other"), say("Bạn được đổi trong 90 ngày."))))
    assert reply.status == "handoff" and "90 ngày" not in reply.text


def test_broken_reviewer_output_goes_to_a_human(make_ctx, monkeypatch):
    monkeypatch.setattr(reviewer, "review", lambda *args: Review.model_validate_json("hỏng"))
    assert handle("chào văn phòng", make_ctx(ScriptedLLM(intent("other"), say("Chào bạn.")))).status == "handoff"


def test_urgent_messages_skip_the_model_and_reach_a_human(make_ctx):
    llm = ScriptedLLM(intent("urgent", phone="0900000001"))
    reply = handle("Bạn cùng phòng mình bị ngã chảy máu nhiều, sđt 0900000001", make_ctx(llm))
    assert reply.status == "handoff" and "115" in reply.text and reply.ticket_id
    assert len(llm.requests) == 1  # chỉ phân loại, không nhờ model soạn lời khuyên
