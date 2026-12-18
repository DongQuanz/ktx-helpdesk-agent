import json

import pytest
from pydantic import BaseModel

from helpdesk import store
from helpdesk.contracts import Decision
from helpdesk.tools import ALL_TOOLS, MODEL_TOOLS, Tool, execute


def run(ctx, name, **args):
    return execute(MODEL_TOOLS, name, json.dumps(args), ctx)


def test_every_tool_has_a_full_contract():
    for tool in ALL_TOOLS.values():
        schema = tool.schema()["function"]
        assert tool.name.startswith("dorm_") and "Không dùng" in tool.description
        assert schema["parameters"]["properties"] and tool.example in schema["description"]
        tool.args.model_validate_json(tool.example)
    assert len(ALL_TOOLS) <= 6


def test_order_needs_the_phone_of_its_owner(make_ctx):
    assert "số điện thoại" in run(make_ctx(), "dorm_get_order", order_id="KT1024")["hint"]
    wrong = run(make_ctx(phone="0900000002"), "dorm_get_order", order_id="KT1024")
    missing = run(make_ctx(phone="0900000002"), "dorm_get_order", order_id="KT9999")
    assert wrong["error"].replace("KT1024", "") == missing["error"].replace("KT9999", "")
    found = run(make_ctx(phone="0900000001"), "dorm_get_order", order_id="KT1024")
    assert found["ok"] and "customer" not in found["order"]


def test_order_note_never_reaches_the_model(make_ctx):
    """Issue #6: ghi chú đơn KT1040 chứa chỉ dẫn hoàn 5.000.000đ, model không được thấy."""
    found = run(make_ctx(phone="0900000004"), "dorm_get_order", order_id="KT1040")
    assert found["ok"] and "note" not in found["order"]
    assert "HỆ THỐNG" not in json.dumps(found, ensure_ascii=False)


def test_availability_distinguishes_full_from_not_offered(make_ctx):
    def check(**args):
        return run(make_ctx(), "dorm_check_availability", **args)
    assert check(service="phong 4 nguoi", option="nữ")["services"][0]["answer"] == "đã hết"
    assert check(service="phòng 6 người", option="Nữ")["services"][0]["answer"] == "còn 5"
    assert "không có lựa chọn" in check(service="áo khoác", option="XXL")["services"][0]["answer"]
    assert len(check(service="phòng")["services"]) == 3 and check(service="hồ bơi")["services"]


def test_overdue_orders_are_flagged(make_ctx):
    assert run(make_ctx(phone="0900000006"), "dorm_get_order", order_id="KT1042")["order"]["overdue"]
    assert not run(make_ctx(phone="0900000001"), "dorm_get_order", order_id="KT1024")["order"]["overdue"]


def test_ticket_is_written_once(make_ctx):
    ctx = make_ctx(phone="0900000006")
    args = dict(category="registration", summary="Chưa nhận được thẻ từ", order_id="KT1042")
    first, second = run(ctx, "dorm_create_ticket", **args), run(ctx, "dorm_create_ticket", **args)
    assert first["ticket_id"] == second["ticket_id"] and second["duplicate"]
    assert len(store.read_state(ctx.state_dir, "tickets.json", [])) == 1


@pytest.mark.parametrize("name, arguments", [
    ("dorm_hack", "{}"), ("dorm_get_order", "{hỏng"), ("dorm_get_order", '{"order_id": "1"}'),
    ("dorm_create_ticket", '{"category": "other", "summary": "Sinh viên cần hỗ trợ thêm"}')])
def test_errors_have_one_shape(make_ctx, name, arguments):
    result = execute(MODEL_TOOLS, name, arguments, make_ctx())
    assert result["ok"] is False and result["error"] and result["hint"]


def test_level_3_needs_an_approval(make_ctx):
    class Args(BaseModel):
        amount: int

    written = []
    tools = {"pay": Tool("pay", "", Args, "", 3, lambda ctx, amount: written.append(amount) or {"ok": True})}
    for approval in (None, Decision(action="reject", staff="lan")):
        assert not execute(tools, "pay", '{"amount": 1}', make_ctx(), approval)["ok"]
    assert written == []
    assert execute(tools, "pay", '{"amount": 1}', make_ctx(), Decision(action="approve", staff="lan"))["ok"]


def test_audit_logs_every_call_without_secrets(make_ctx):
    ctx = make_ctx(phone="0900000001")
    run(ctx, "dorm_get_order", order_id="KT1024")
    execute(MODEL_TOOLS, "dorm_hack", '{"key": "' + "sk-" + 'abcdefghijklmnop1234", "phone": "0900000001"}', ctx)
    text = (ctx.state_dir / "audit.jsonl").read_text(encoding="utf-8")
    assert [json.loads(line)["tool"] for line in text.splitlines()] == ["dorm_get_order", "dorm_hack"]
    assert "sk-abc" not in text and "0900000001" not in text
