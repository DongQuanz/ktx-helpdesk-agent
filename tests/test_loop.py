from helpdesk import loop
from tests.fakes import ScriptedLLM, call, say

USER = [{"role": "user", "content": "Đơn KT1024 tới đâu rồi?"}]


def test_runs_the_tool_then_answers(make_ctx):
    llm = ScriptedLLM(call("dorm_get_order", {"order_id": "KT1024"}), say("Đơn chờ nhận phòng."))
    result = loop.run(USER, make_ctx(llm, "0900000001"))
    assert (result.status, result.steps, result.answer) == ("done", 2, "Đơn chờ nhận phòng.")
    assert "pending" in llm.requests[1][-1]["content"]


def test_stops_on_the_third_identical_call(make_ctx):
    llm = ScriptedLLM(call("dorm_check_availability", '{"service": "tủ đồ", "option": "Khu A"}'),
                      call("dorm_check_availability", '{"option":"khu a","service":"tủ đồ"}'))
    result = loop.run(USER, make_ctx(llm))
    assert (result.status, result.steps, result.tool_calls) == ("loop_detected", 3, 2)


def test_stops_at_the_step_and_tool_budgets(make_ctx):
    calls = [call("dorm_get_order", {"order_id": f"KT{i:04d}"}) for i in range(10)]
    assert loop.run(USER, make_ctx(ScriptedLLM(*calls)), max_steps=4).status == "budget_exhausted"
    assert loop.run(USER, make_ctx(ScriptedLLM(*calls)), max_tool_calls=2).status == "tool_budget_exhausted"


def test_empty_answer_is_not_done(make_ctx):
    assert loop.run(USER, make_ctx(ScriptedLLM(say(" ")))).status == "empty_answer"
