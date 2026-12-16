"""Tool ghi mức 2: tạo ticket cho nhân viên. Đây cũng là tool mẫu cho ai viết tool ghi mới."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from helpdesk import store
from helpdesk.tools.base import Tool, fail


class CreateTicketArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    category: Literal["registration", "facility", "refund", "urgent", "other"]
    summary: str = Field(min_length=10, max_length=500, description="Vấn đề của sinh viên, một đến hai câu")
    order_id: str | None = Field(None, pattern=r"^KT[0-9]{4}$", description="Bỏ trống nếu không liên quan đơn nào")


def create_ticket(ctx, category: str, summary: str, order_id: str | None = None) -> dict:
    if not ctx.phone:
        return fail("Chưa có số điện thoại để nhân viên liên hệ lại", "Hỏi khách số điện thoại rồi tạo ticket.")
    tickets = store.read_state(ctx.state_dir, "tickets.json", [])
    # Idempotency: cùng phiên, cùng loại, cùng đơn thì dùng lại ticket cũ thay vì tạo trùng.
    key = f"{ctx.session_id}:{category}:{order_id}"
    for ticket in tickets:
        if ticket["idempotency_key"] == key:
            return {"ok": True, "ticket_id": ticket["ticket_id"], "duplicate": True}
    ticket = {"ticket_id": f"TK{len(tickets) + 1:04d}", "category": category, "summary": summary,
              "order_id": order_id, "phone": ctx.phone, "status": "open",
              "created_at": ctx.today.isoformat(), "idempotency_key": key}
    store.write_state(ctx.state_dir, "tickets.json", [*tickets, ticket])
    return {"ok": True, "ticket_id": ticket["ticket_id"], "duplicate": False}


TOOLS = [
    Tool("dorm_create_ticket",
         "Tạo ticket để nhân viên liên hệ lại, dùng khi sinh viên khiếu nại, báo hỏng hoặc vấn đề vượt khả năng tra cứu. "
         "Không dùng cho câu hỏi đã trả lời được, không dùng để hoàn phí. Trả mã ticket; gọi lại không tạo trùng.",
         CreateTicketArgs,
         '{"category": "registration", "summary": "Thẻ từ quá hẹn 12/12 mà sinh viên chưa nhận được", "order_id": "KT1042"}',
         2, create_ticket),
]
