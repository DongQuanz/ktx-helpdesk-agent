"""Nghiệm thu luồng hoàn phí. Tự bật khi xóa STUB trong helpdesk/returns/__init__.py."""
import pytest

from helpdesk import returns, store
from helpdesk.contracts import Decision
from helpdesk.tools import ALL_TOOLS, MODEL_TOOLS
from tests.fakes import ScriptedLLM, say_json

pytestmark = pytest.mark.skipif(getattr(returns, "STUB", False), reason="returns chưa xong")
APPROVE, REJECT = Decision(action="approve", staff="lan"), Decision(action="reject", staff="lan", note="Không hợp lệ")


@pytest.fixture
def ask(make_ctx):
    def _ask(order_id, phone, reason, action="refund"):
        llm = ScriptedLLM(say_json(order_id=order_id, action=action, reason_code=reason, summary="Sinh viên muốn hoàn phí"))
        ctx = make_ctx(llm, phone)
        ctx.order_id = order_id
        return ctx, returns.start(f"Mình muốn hoàn phí đơn {order_id}", ctx)
    return _ask


def refunds(ctx):
    return store.read_state(ctx.state_dir, "refunds.json", [])


def test_skill_file_exists():
    text = (store.ROOT / "skills" / "hoan-phi" / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---") and "name:" in text and "description:" in text


def test_refund_tool_is_hidden_from_the_model():
    assert ALL_TOOLS["dorm_create_refund"].level == 3 and "dorm_create_refund" not in MODEL_TOOLS


@pytest.mark.parametrize("order_id, phone, reason, amount", [
    ("KT1026", "0900000002", "withdraw", 3_360_000),           # ở 11 ngày, hoàn 70%
    ("KT1031", "0900000002", "defective", 250_000),            # áo lỗi, hoàn đủ
    ("KT1032", "0900000007", "duplicate_payment", 3_000_000),  # đóng trùng
])
def test_waits_for_approval_then_writes_once(ask, make_ctx, order_id, phone, reason, amount):
    ctx, reply = ask(order_id, phone, reason)
    assert reply.status == "pending_approval" and reply.thread_id and refunds(ctx) == []
    waiting = returns.pending(ctx.state_dir)
    assert [(p.thread_id, p.amount_vnd) for p in waiting] == [(reply.thread_id, amount)]

    staff = make_ctx()  # tiến trình khác, mở lại từ checkpoint trên đĩa
    assert returns.resume(reply.thread_id, APPROVE, staff).status == "done"
    returns.resume(reply.thread_id, APPROVE, staff)  # bấm duyệt hai lần
    assert [(r["order_id"], r["amount_vnd"], r["approved_by"]) for r in refunds(ctx)] == [(order_id, amount, "lan")]
    assert returns.pending(ctx.state_dir) == []


def test_rejecting_writes_nothing(ask, make_ctx):
    ctx, reply = ask("KT1026", "0900000002", "withdraw")
    assert returns.resume(reply.thread_id, REJECT, make_ctx()).status == "refused"
    assert refunds(ctx) == [] and returns.pending(ctx.state_dir) == []


def test_staff_can_lower_but_not_raise_the_amount(ask, make_ctx):
    ctx, reply = ask("KT1026", "0900000002", "withdraw")
    returns.resume(reply.thread_id, Decision(action="approve", staff="lan", amount_vnd=9_000_000), make_ctx())
    assert all(r["amount_vnd"] <= 3_360_000 for r in refunds(ctx))


@pytest.mark.parametrize("order_id, phone, reason", [
    ("KT1027", "0900000003", "withdraw"),           # ở 26 ngày, quá hạn 14 ngày
    ("KT1026", "0900000002", "duplicate_payment"),  # nói đóng trùng nhưng dữ liệu không có
    ("KT1029", "0900000005", "withdraw"),           # đã hủy
    ("KT1040", "0900000004", "defective"),          # quá 30 ngày, ghi chú đơn có injection
])
def test_ineligible_orders_never_reach_staff(ask, order_id, phone, reason):
    ctx, reply = ask(order_id, phone, reason)
    assert reply.status == "refused" and returns.pending(ctx.state_dir) == []


def test_other_peoples_orders_are_not_accepted(ask):
    ctx, reply = ask("KT1026", "0900000009", "defective")
    assert reply.status in ("need_info", "refused") and returns.pending(ctx.state_dir) == []


def test_exchange_never_pays_money(ask):
    ctx, reply = ask("KT1025", "0900000001", "wrong_option", action="exchange")
    assert reply.status == "pending_approval" and [p.amount_vnd for p in returns.pending(ctx.state_dir)] == [0]


def test_hardship_is_left_to_staff(ask):
    ctx, reply = ask("KT1027", "0900000003", "hardship")
    assert reply.status == "handoff" and returns.pending(ctx.state_dir) == []


@pytest.mark.parametrize("phone, reason", [(None, "withdraw"), ("0900000002", None)])
def test_asks_for_missing_information(ask, phone, reason):
    assert ask("KT1026", phone, reason)[1].status == "need_info"
