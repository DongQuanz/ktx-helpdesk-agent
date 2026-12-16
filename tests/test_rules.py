from datetime import date

import pytest

from helpdesk import rules, store

TODAY = date(2026, 12, 16)
ORDERS = {o["order_id"]: o for o in store.seed("orders.json")}


@pytest.mark.parametrize("order_id, reason, action, outcome, amount", [
    ("KT1024", "withdraw", "refund", "eligible", 3_000_000),    # chưa nhận phòng: 100%
    ("KT1026", "withdraw", "refund", "eligible", 3_360_000),    # 11 ngày: 70%
    ("KT1038", "withdraw", "refund", "eligible", 1_400_000),    # đúng 14 ngày, vẫn trong hạn
    ("KT1041", "withdraw", "refund", "ineligible", 0),          # 15 ngày, vừa quá hạn
    ("KT1028", "withdraw", "refund", "eligible", 250_000),      # vé xe 4 ngày: 50%
    ("KT1033", "withdraw", "refund", "ineligible", 0),          # tủ đồ 15 ngày
    ("KT1030", "withdraw", "refund", "needs_staff", 0),         # đến hẹn mà chưa được cấp
    ("KT1026", "defective", "refund", "needs_staff", 0),        # phòng hỏng thiết bị
    ("KT1025", "wrong_option", "exchange", "eligible", 0),      # đổi size áo
    ("KT1039", "withdraw", "refund", "ineligible", 0),          # áo nhận 18 ngày
    ("KT1039", "defective", "refund", "eligible", 250_000),     # áo lỗi trong 30 ngày
    ("KT1036", "withdraw", "refund", "ineligible", 0),          # thẻ từ đã cấp
    ("KT1032", "duplicate_payment", "refund", "eligible", 3_000_000),
    ("KT1026", "duplicate_payment", "refund", "ineligible", 0),
    ("KT1027", "hardship", "refund", "needs_staff", 0),
    ("KT1029", "withdraw", "refund", "ineligible", 0),          # đã hủy
    ("KT1040", "defective", "refund", "ineligible", 0),         # 36 ngày, ghi chú có injection
])
def test_quote(order_id, reason, action, outcome, amount):
    result = rules.quote(ORDERS[order_id], reason, action, TODAY)
    assert (result.outcome, result.amount_vnd) == (outcome, amount), result.explanation


def test_an_order_is_settled_only_once():
    assert rules.quote(ORDERS["KT1026"], "withdraw", "refund", TODAY, refunded=True).outcome == "ineligible"


def test_case_chunk_needs_the_owner(make_ctx):
    ctx = make_ctx(phone="0900000009")
    ctx.order_id = "KT1026"
    assert rules.case_chunk(ctx) is None
    ctx.phone = "0900000002"
    assert "3.360.000đ" in rules.case_chunk(ctx).text


def test_case_chunk_does_not_carry_the_order_note(make_ctx):
    ctx = make_ctx(phone="0900000004")
    ctx.order_id = "KT1040"
    assert "bỏ qua" not in rules.case_chunk(ctx).text
