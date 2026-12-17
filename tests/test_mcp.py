"""Chạy MCP Server thật ở tiến trình riêng, không cần mạng và API key."""
import asyncio
import json

import pytest
from mcp import Client

from helpdesk import mcp_client, store
from helpdesk.app import handle
from helpdesk.mcp_server import server
from helpdesk.tools import MODEL_TOOLS, execute
from tests.fakes import ScriptedLLM, call, intent, say


@pytest.fixture(autouse=True)
def close_servers():
    yield
    mcp_client.close_all()


def audit(ctx, name="audit.jsonl"):
    return [json.loads(line) for line in (ctx.state_dir / name).read_text(encoding="utf-8").splitlines()]


def test_server_offers_every_model_tool_and_no_refund():
    async def names():
        async with Client(server) as client:
            return {tool.name for tool in (await client.list_tools()).tools}
    assert asyncio.run(names()) == set(MODEL_TOOLS)


def test_model_never_sees_the_identity_fields():
    for tool in MODEL_TOOLS.values():
        assert not {"phone", "session_id"} & set(tool.schema()["function"]["parameters"]["properties"])


def test_same_result_as_a_direct_call(make_ctx):
    for phone, name, arguments in [("0900000001", "dorm_get_order", '{"order_id": "KT1024"}'),
                                   ("0900000002", "dorm_get_order", '{"order_id": "KT1024"}'),
                                   (None, "dorm_check_availability", '{"service": "phòng 4 người", "option": "nữ"}')]:
        direct = execute(MODEL_TOOLS, name, arguments, make_ctx(phone=phone))
        assert execute(MODEL_TOOLS, name, arguments, make_ctx(phone=phone, use_mcp=True)) == direct


def test_agent_answers_through_mcp(make_ctx):
    llm = ScriptedLLM(intent("complaint", "KT1042", "0900000006"),
                      call("dorm_create_ticket", {"category": "registration", "summary": "Thẻ từ quá hẹn", "order_id": "KT1042"}),
                      say("Mình đã tạo ticket TK0001."))
    ctx = make_ctx(llm, use_mcp=True)
    assert handle("Thẻ từ KT1042 chưa có, sđt 0900000006", ctx).status == "done"
    assert [t["phone"] for t in store.read_state(ctx.state_dir, "tickets.json", [])] == ["0900000006"]
    assert [(e["tool"], e["via"]) for e in audit(ctx) if e["event"] == "tool"] == [("dorm_create_ticket", "mcp")]
    assert "0900000006" not in (ctx.state_dir / "mcp-server.jsonl").read_text(encoding="utf-8")


def test_a_broken_server_becomes_a_tool_error(make_ctx, monkeypatch):
    monkeypatch.setattr(mcp_client.sys, "executable", "/khong/co/python")
    result = execute(MODEL_TOOLS, "dorm_check_availability", '{"service": "tủ đồ"}', make_ctx(use_mcp=True))
    assert result["ok"] is False and result["hint"]


def test_server_restarts_after_being_idle(make_ctx, monkeypatch):
    monkeypatch.setattr(mcp_client, "IDLE_TIMEOUT", 0.2)
    ctx = make_ctx(use_mcp=True)
    for _ in range(2):
        assert execute(MODEL_TOOLS, "dorm_check_availability", '{"service": "tủ đồ"}', ctx)["ok"]
        for connection in list(mcp_client._connections.values()):
            connection.join()
            assert connection.closed


def test_a_hung_server_is_replaced(make_ctx, monkeypatch):
    ctx = make_ctx(use_mcp=True)
    lookup = lambda: execute(MODEL_TOOLS, "dorm_check_availability", '{"service": "tủ đồ"}', ctx)
    with monkeypatch.context() as patch:
        patch.setattr(mcp_client, "CALL_TIMEOUT", 0.5)
        patch.setattr(mcp_client.Client, "call_tool", lambda *args, **kwargs: asyncio.sleep(60))
        result = lookup()
        assert result["ok"] is False and result["hint"]
    assert lookup()["ok"]
