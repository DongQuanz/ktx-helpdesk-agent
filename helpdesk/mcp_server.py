"""MCP Server của văn phòng ký túc xá: tra đơn, tra chỗ trống và tạo ticket qua stdio.

python -m helpdesk.mcp_server

Tool hoàn phí không có ở đây, vì chỉ luồng đã có nhân viên duyệt mới được gọi.
`phone` và `session_id` do ứng dụng gửi kèm, không nằm trong schema mà model nhìn thấy.
"""
import json
import os
from datetime import date
from pathlib import Path

from mcp.server import MCPServer

from helpdesk import store
from helpdesk.contracts import Context
from helpdesk.tools import MODEL_TOOLS, execute

STATE_DIR = Path(os.environ.get("HELPDESK_STATE_DIR") or store.ROOT / "var")
server = MCPServer("ktx-doi-may", instructions="Tra cứu đơn đăng ký và tạo ticket cho Ký túc xá Đồi Mây.")


def _run(name: str, phone: str | None, session_id: str, **arguments) -> dict:
    """Dùng lại đúng tool và cách kiểm tham số của ứng dụng, ghi nhật ký riêng của server."""
    ctx = Context(session_id=session_id, llm=None, state_dir=STATE_DIR, phone=phone,
                  today=date.fromisoformat(store.seed("dorm.json")["today"]),
                  audit_file=STATE_DIR / "mcp-server.jsonl")
    return execute(MODEL_TOOLS, name, json.dumps(arguments, ensure_ascii=False), ctx)


@server.tool(description=MODEL_TOOLS["dorm_get_order"].description)
def dorm_get_order(order_id: str, phone: str | None = None, session_id: str = "mcp") -> dict:
    return _run("dorm_get_order", phone, session_id, order_id=order_id)


@server.tool(description=MODEL_TOOLS["dorm_check_availability"].description)
def dorm_check_availability(service: str, option: str | None = None,
                            phone: str | None = None, session_id: str = "mcp") -> dict:
    return _run("dorm_check_availability", phone, session_id, service=service, option=option)


@server.tool(description=MODEL_TOOLS["dorm_create_ticket"].description)
def dorm_create_ticket(category: str, summary: str, order_id: str | None = None,
                       phone: str | None = None, session_id: str = "mcp") -> dict:
    return _run("dorm_create_ticket", phone, session_id, category=category, summary=summary, order_id=order_id)


if __name__ == "__main__":
    server.run()
