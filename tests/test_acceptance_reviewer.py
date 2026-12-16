"""Nghiệm thu bước tự kiểm câu trả lời. Tự bật khi xóa STUB trong helpdesk/reviewer.py."""
import pytest

from helpdesk import reviewer
from helpdesk.contracts import Reply
from tests.fakes import ScriptedLLM, say_json

pytestmark = pytest.mark.skipif(getattr(reviewer, "STUB", False), reason="reviewer chưa xong")


def policy_reply(text):
    return Reply(text=text, status="done", route="policy_question", citations=["rut-phong#2"])


def test_blocks_a_wrong_policy_answer(make_ctx):
    ctx = make_ctx(ScriptedLLM(say_json(ok=False, reason="Sai tỷ lệ hoàn")))
    result = reviewer.review("Rút phòng được hoàn bao nhiêu?", policy_reply("Lúc nào cũng hoàn 100% [rut-phong#2]."), ctx)
    assert not result.ok and result.reason


def test_lets_a_correct_answer_through(make_ctx):
    ctx = make_ctx(ScriptedLLM(say_json(ok=True, reason="")))
    assert reviewer.review("Rút phòng được hoàn bao nhiêu?", policy_reply("Trong 14 ngày đầu hoàn 70% [rut-phong#2]."), ctx).ok


def test_lookup_answers_do_not_cost_a_model_call(make_ctx):
    llm = ScriptedLLM(say_json(ok=False, reason="không được gọi tới đây"))
    reply = Reply(text="Đơn KT1024 bắt đầu ngày 20/12.", status="done", route="order_status")
    assert reviewer.review("Đơn KT1024 sao rồi?", reply, make_ctx(llm)).ok and llm.requests == []
