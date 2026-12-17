"""Tool mức 3 chỉ ghi đúng lệnh được duyệt. Mỗi đơn và mỗi phiếu có tối đa một biên nhận."""
import hashlib
import json
import os
import sqlite3
import unicodedata
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from helpdesk import rules, store
from helpdesk.contracts import Action, Context, Decision, PendingItem, RefundRecord
from helpdesk.tools.base import Tool, fail

MAX_AMOUNT = (1 << 63) - 1
_SCOPE = ContextVar("refund_approval", default=None)


def validate_staff(name: str) -> str:
    name = unicodedata.normalize("NFC", name).strip(" ")
    if (not 1 <= len(name) <= 80 or not any(c.isalpha() for c in name)
            or sum(c.isdigit() for c in name) >= 9 or any(not c.isalnum() and c not in " ._'-" for c in name)):
        raise ValueError("Tên nhân viên không hợp lệ")
    return name


def revision(order: dict) -> str:
    return hashlib.sha256(json.dumps(order, sort_keys=True).encode()).hexdigest()


@contextmanager
def locked(path: Path):
    with closing(sqlite3.connect(path, timeout=3)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        yield


def durable_write(directory: Path, name: str, value) -> None:
    store.write_state(directory, name, value)
    with (directory / name).open("rb") as file:
        os.fsync(file.fileno())
    if hasattr(os, "O_DIRECTORY"):
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class CreateRefundArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    order_id: str = Field(pattern=r"^KT[0-9]{4}$")
    action: Action
    amount_vnd: int = Field(ge=0, le=MAX_AMOUNT)
    thread_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    approved_by: str = Field(min_length=1, max_length=80)

    @model_validator(mode="after")
    def check_values(self):
        if validate_staff(self.approved_by) != self.approved_by or (self.action == "exchange" and self.amount_vnd):
            raise ValueError("Tên nhân viên hoặc số tiền đổi đồ không hợp lệ")
        return self


class _Receipt(CreateRefundArgs):
    refund_id: str = Field(pattern=r"^HP[0-9]{4,18}$")
    created_at: str


def records(directory: Path) -> list[dict]:
    rows = store.read_state(directory, "refunds.json", [])
    if not isinstance(rows, list):
        raise ValueError("Sai dạng sổ hoàn phí")
    for row in rows:
        receipt = _Receipt.model_validate(row)
        number = int(receipt.refund_id[2:])
        if (not number or receipt.refund_id != f"HP{number:04d}"
                or receipt.created_at != date.fromisoformat(receipt.created_at).isoformat()):
            raise ValueError("Biên nhận không hợp lệ")
    for key in ("refund_id", "thread_id", "order_id"):
        if len({row[key] for row in rows}) != len(rows):
            raise ValueError("Trùng biên nhận")
    return rows


def effective(item: PendingItem, decision: Decision) -> int:
    if item.action == "exchange" or decision.action == "reject":
        return 0
    return item.amount_vnd if decision.amount_vnd is None else min(item.amount_vnd, decision.amount_vnd)


@contextmanager
def authorized(ctx: Context, item: PendingItem, decision: Decision, revision: str):
    """Chỉ cấp quyền cho đúng tham số trong lần gọi đồng bộ sau duyệt."""
    if decision.action != "approve" or (decision.amount_vnd is not None and decision.amount_vnd > MAX_AMOUNT):
        raise ValueError("Phiếu chưa được duyệt")
    args = CreateRefundArgs(order_id=item.order_id, action=item.action, amount_vnd=effective(item, decision),
                            thread_id=item.thread_id, approved_by=decision.staff).model_dump()
    token = _SCOPE.set((ctx.state_dir.resolve(), args.copy(), item.reason_code, revision))
    try:
        yield args
    finally:
        _SCOPE.reset(token)


def create_refund(ctx: Context, order_id: str, action: Action, amount_vnd: int,
                  thread_id: str, approved_by: str) -> dict:
    scope = _SCOPE.get()
    args = dict(order_id=order_id, action=action, amount_vnd=amount_vnd,
                thread_id=thread_id, approved_by=approved_by)
    conflict = fail("Lệnh không khớp quyết định hoặc biên nhận", "Kiểm tra lại phiếu.", conflict=True)
    if not scope:
        return conflict
    directory, expected, reason, version = scope
    if directory != ctx.state_dir.resolve() or type(amount_vnd) is not int or args != expected:
        return conflict

    with locked(ctx.state_dir / "refunds.lock"):
        rows = records(ctx.state_dir)
        # Biên nhận đã ghi vẫn có hiệu lực khi thử lại sau hạn.
        for row in rows:
            if row["thread_id"] == thread_id:
                if any(row[k] != v for k, v in args.items()):
                    return conflict
                return dict(ok=True, refund_id=row["refund_id"], amount_vnd=row["amount_vnd"], duplicate=True)
        for row in rows:
            if row["order_id"] == order_id:
                return fail(f"Đơn {order_id} đã xử lý", "Kiểm tra phiếu cũ.", refund_id=row["refund_id"])

        orders = [o for o in store.seed("orders.json") if o["order_id"] == order_id]
        if len(orders) != 1 or revision(orders[0]) != version:
            return fail("Đơn đã thay đổi", "Cần xác minh lại đơn.", stale=True)
        quote = rules.quote(orders[0], reason, action, ctx.today, refunded=False)
        if quote.outcome != "eligible" or amount_vnd > quote.amount_vnd:
            return fail("Điều kiện hoàn phí đã thay đổi", "Cần xét lại đề xuất.", stale=True)

        number = 1 + max((int(r["refund_id"][2:]) for r in rows), default=0)
        if number >= 10**18:
            return conflict
        record = RefundRecord(refund_id=f"HP{number:04d}", created_at=ctx.today.isoformat(), **args)
        durable_write(ctx.state_dir, "refunds.json", [*rows, record.model_dump()])
        return dict(ok=True, refund_id=record.refund_id, amount_vnd=record.amount_vnd, duplicate=False)


TOOLS = [Tool(
    "dorm_create_refund",
    "Ghi nhận hoàn phí hoặc đổi đồ đã được nhân viên duyệt. Không dùng trực tiếp từ mô hình.",
    CreateRefundArgs,
    '{"order_id": "KT1026", "action": "refund", "amount_vnd": 3360000, '
    '"thread_id": "hoan-phi-kt1026", "approved_by": "lan"}',
    3, create_refund,
)]
