import pytest

from helpdesk.intent import classify
from tests.fakes import ScriptedLLM, intent, say


def test_normalizes_order_id_and_phone():
    request = classify("đơn kt-1024, sđt +84 900 000 001", ScriptedLLM(intent("order_status", "kt-1024", "+84 900 000 001")))
    assert (request.order_id, request.phone) == ("KT1024", "0900000001")


def test_repairs_bad_output_within_two_retries():
    llm = ScriptedLLM(say("không phải json"), intent("refund_now"), intent("other"))
    assert classify("chào văn phòng", llm).intent == "other"
    assert len(llm.requests) == 3


def test_reports_an_error_after_two_retries():
    llm = ScriptedLLM(say("hỏng"))
    with pytest.raises(ValueError):
        classify("chào văn phòng", llm)
    assert len(llm.requests) == 3


@pytest.mark.parametrize("message", ["đơn 1024", "đơn KT10245", "sđt đuôi 0001"])
def test_rejects_values_that_are_not_in_the_message(message):
    with pytest.raises(ValueError, match="không có trong tin nhắn"):
        classify(message, ScriptedLLM(intent("order_status", "KT1024")))
