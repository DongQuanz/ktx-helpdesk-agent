"""Kiểu dữ liệu dùng chung giữa các module.

Ai cũng import file này nên không tự sửa. Cần đổi thì mở issue gắn @DongQuanz.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Intent = Literal["order_status", "stock_check", "return_refund", "policy_question", "complaint", "urgent", "other"]
Action = Literal["refund", "exchange"]
ReasonCode = Literal["withdraw", "wrong_option", "defective", "duplicate_payment", "hardship"]


class CustomerRequest(BaseModel):
    """Kết quả phân loại một tin nhắn."""
    model_config = ConfigDict(extra="forbid")

    intent: Intent
    # Không đặt default: model phải trả đủ ba field, thiếu thông tin thì ghi null.
    order_id: str | None = Field(pattern=r"^KT[0-9]{4}$")
    phone: str | None = Field(pattern=r"^0[0-9]{9}$")

    @field_validator("order_id", mode="before")
    @classmethod
    def normalize_order_id(cls, value):
        return re.sub(r"[\s\-#]", "", value).upper() if isinstance(value, str) else value

    @field_validator("phone", mode="before")
    @classmethod
    def normalize_phone(cls, value):
        if not isinstance(value, str):
            return value
        return re.sub(r"^(\+84|84(?=\d{9}$))", "0", re.sub(r"[\s.\-()]", "", value))


class Reply(BaseModel):
    """Thứ mọi nhánh xử lý trả về cho app."""
    text: str
    status: Literal["done", "need_info", "pending_approval", "refused", "blocked", "handoff"]
    route: str = ""                                     # intent đã xử lý, app tự điền
    citations: list[str] = Field(default_factory=list)  # ví dụ ["rut-phong#2"]
    ticket_id: str | None = None
    thread_id: str | None = None                        # có khi status = pending_approval
    reason: str = ""                                    # ghi log, không gửi cho khách


class Chunk(BaseModel):
    """Một đoạn tài liệu trong kho kb/. id có dạng '<tên file>#<số thứ tự>'."""
    id: str = Field(pattern=r"^[a-z0-9-]+#[0-9]+$")
    title: str
    text: str


class GuardResult(BaseModel):
    blocked: bool
    reason: str = ""


class Review(BaseModel):
    ok: bool
    reason: str = ""


class Fact(BaseModel):
    """Một điều nhớ về khách. Không có nguồn và ngày thì không được lưu."""
    key: str
    value: str
    source: str
    date: str


class ReturnProposal(BaseModel):
    """Model chỉ đề xuất. Điều kiện và số tiền do code tính."""
    model_config = ConfigDict(extra="forbid")
    order_id: str | None
    action: Action
    reason_code: ReasonCode | None
    summary: str


class PendingItem(BaseModel):
    """Phiếu nhân viên thấy khi duyệt: đủ để quyết định mà không cần đọc lại hội thoại."""
    thread_id: str
    order_id: str
    item: str
    action: Action
    reason_code: ReasonCode
    amount_vnd: int
    explanation: str  # lấy từ rules.Quote
    summary: str


class RefundRecord(BaseModel):
    """Một dòng trong refunds.json."""
    refund_id: str
    order_id: str
    action: Action
    amount_vnd: int
    approved_by: str
    thread_id: str
    created_at: str


class Decision(BaseModel):
    """Quyết định của nhân viên tại điểm duyệt."""
    action: Literal["approve", "reject"]
    staff: str = Field(min_length=1)
    amount_vnd: int | None = Field(None, ge=0)  # bỏ trống: giữ số tiền đề xuất
    note: str = ""


@dataclass
class Context:
    """Trạng thái của một phiên chat, truyền vào mọi module."""
    session_id: str
    llm: Callable[..., Any]
    state_dir: Path
    today: date
    phone: str | None = None      # số khách đã cung cấp; tool đối chiếu với chủ đơn
    order_id: str | None = None   # đơn đang nói tới
    facts: list[Fact] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)  # {"role", "content"}
    audit_file: Path | None = None  # mặc định state_dir/audit.jsonl
    use_mcp: bool = False           # gọi tool mức 0 đến 2 qua MCP Server thay vì gọi hàm trực tiếp
