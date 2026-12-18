"""Kiểm thử tool ghi hoàn phí mức 3 và ranh giới ủy quyền của luồng duyệt."""
import json
from dataclasses import replace
from unittest.mock import patch

import pytest

from helpdesk import rules, store
from helpdesk.contracts import Decision, PendingItem, RefundRecord
from helpdesk.tools import ALL_TOOLS, MODEL_TOOLS, execute, refunds

TOOL_NAME = "dorm_create_refund"
APPROVE = Decision(action="approve", staff="lan")
ARGS = dict(order_id="KT1026", action="refund", amount_vnd=3_360_000,
            thread_id="hoan-phi-kt1026", approved_by="lan")


def run_refund(ctx, approval=APPROVE, **overrides):
    return execute(ALL_TOOLS, TOOL_NAME, json.dumps({**ARGS, **overrides}), ctx, approval=approval)


def approved(ctx, thread_id=ARGS["thread_id"], order_id="KT1026", reason="withdraw", decision=APPROVE):
    """Mô phỏng đầu vào của node ghi sau khi đã lưu và ghi nhật ký quyết định."""
    order = next(o for o in store.seed("orders.json") if o["order_id"] == order_id)
    quote = rules.quote(order, reason, "refund", ctx.today)
    assert quote.outcome == "eligible"
    item = PendingItem(thread_id=thread_id, order_id=order_id, action="refund", reason_code=reason,
                       item=order["item"]["name"], amount_vnd=quote.amount_vnd,
                       explanation=quote.explanation, summary="Yêu cầu hoàn phí")
    return refunds.authorized(ctx, item, decision, refunds.revision(order))


def test_unbound_runner_and_forged_dispatch_are_denied(make_ctx):
    ctx = make_ctx()
    decision = Decision(action="approve", staff="lan", amount_vnd=1)
    assert ALL_TOOLS[TOOL_NAME].run(ctx, **ARGS)["conflict"]
    assert run_refund(ctx, decision, amount_vnd=9_000_000, approved_by="minh")["conflict"]
    with approved(ctx, decision=decision) as args:
        args["amount_vnd"] = 2
        assert run_refund(ctx, decision, **args)["conflict"]
        assert run_refund(ctx, decision, amount_vnd=1, approved_by="minh")["conflict"]
    assert refunds.records(ctx.state_dir) == []


def test_only_exact_replay_returns_canonical_receipt(make_ctx):
    ctx = make_ctx()
    with approved(ctx), patch.object(store, "write_state", wraps=store.write_state) as write:
        first = run_refund(ctx)
        second = run_refund(make_ctx())
        for overrides in ({"thread_id": "phieu-khac"}, {"order_id": "KT1031"}, {"approved_by": "minh"},
                          {"action": "exchange"}, {"amount_vnd": 0}):
            assert not run_refund(ctx, **overrides)["ok"]
    assert first == {"ok": True, "refund_id": "HP0001", "amount_vnd": 3_360_000, "duplicate": False}
    assert second == first | {"duplicate": True}
    assert sum(call.args[1] == "refunds.json" for call in write.call_args_list) == 1
    assert refunds.records(ctx.state_dir) == [RefundRecord(refund_id="HP0001", created_at=ctx.today.isoformat(),
                                                           **ARGS).model_dump()]


@pytest.mark.parametrize("staff, amount", [("lan", 100), ("minh", 3_360_000)])
def test_conflicting_saved_receipt_is_never_replayed(make_ctx, staff, amount):
    ctx = make_ctx()
    with approved(ctx):
        assert run_refund(ctx)["ok"]
    before = (ctx.state_dir / "refunds.json").read_bytes()
    other = Decision(action="approve", staff=staff, amount_vnd=amount)
    with approved(ctx, decision=other):
        assert run_refund(ctx, other, approved_by=staff, amount_vnd=amount)["conflict"]
    assert (ctx.state_dir / "refunds.json").read_bytes() == before


def test_writer_scope_resets_on_exception(make_ctx):
    ctx = make_ctx()
    with pytest.raises(OSError), approved(ctx):
        raise OSError("Mất kết nối")
    assert not run_refund(ctx)["ok"]
    assert not (ctx.state_dir / "refunds.json").exists()


def test_zero_approval_and_state_directory_are_binding(make_ctx):
    ctx = make_ctx()
    other = replace(ctx, state_dir=ctx.state_dir / "khac")
    decision = Decision(action="approve", staff="lan", amount_vnd=0)
    with approved(ctx, decision=decision):
        assert not run_refund(other, decision, amount_vnd=0)["ok"]
        assert not run_refund(ctx, decision)["ok"]
        assert run_refund(ctx, decision, amount_vnd=0)["amount_vnd"] == 0
    assert [row["amount_vnd"] for row in refunds.records(ctx.state_dir)] == [0]
    assert not (other.state_dir / "refunds.json").exists()


@pytest.mark.parametrize("change", ["expired", "smaller"])
def test_recheck_quote_in_writer(make_ctx, monkeypatch, change):
    ctx = make_ctx()
    with approved(ctx):
        if change == "expired":
            ctx.today = ctx.today.replace(day=25)
        else:
            policy = store.policy() | {"room_withdraw_percent": 40}
            monkeypatch.setattr(store, "policy", lambda: policy)
        result = run_refund(ctx)
    assert not result["ok"] and result["stale"]
    assert refunds.records(ctx.state_dir) == []


def test_second_ticket_for_the_same_order_is_refused(make_ctx):
    ctx = make_ctx()
    with approved(ctx):
        assert run_refund(ctx)["ok"]
    with approved(ctx, thread_id="phieu-khac"):
        result = run_refund(make_ctx(), thread_id="phieu-khac")
    assert result["ok"] is False and result["refund_id"] == "HP0001" and "KT1026" in result["error"]
    assert [r["thread_id"] for r in refunds.records(ctx.state_dir)] == [ARGS["thread_id"]]


@pytest.mark.parametrize("gap", [False, True])
def test_different_orders_get_sequential_ids(make_ctx, gap):
    ctx = make_ctx()
    with approved(ctx):
        assert run_refund(ctx)["refund_id"] == "HP0001"
    if gap:
        row, = refunds.records(ctx.state_dir)
        store.write_state(ctx.state_dir, "refunds.json", [row | {"refund_id": "HP0002"}])
    with approved(ctx, "phieu-ao", "KT1031", "defective"):
        other = run_refund(ctx, order_id="KT1031", amount_vnd=250_000, thread_id="phieu-ao")
    expected = "HP0003" if gap else "HP0002"
    assert other == {"ok": True, "refund_id": expected, "amount_vnd": 250_000, "duplicate": False}


@pytest.mark.parametrize("change", [{"amount_vnd": -1}, {"amount_vnd": True}, {"action": "exchange"},
                                     {"refund_id": "bad"}, {"created_at": "bad"}, {"approved_by": " "}, None])
def test_corrupt_receipts_block_new_writes(make_ctx, change):
    ctx = make_ctx()
    row = ARGS | {"refund_id": "HP0001", "created_at": ctx.today.isoformat()}
    rows = [row, row] if change is None else [row | change]
    store.write_state(ctx.state_dir, "refunds.json", rows)
    with approved(ctx, "phieu-ao", "KT1031", "defective"):
        assert not run_refund(ctx, order_id="KT1031", amount_vnd=250_000, thread_id="phieu-ao")["ok"]
    assert store.read_state(ctx.state_dir, "refunds.json", []) == rows


@pytest.mark.parametrize("approval", [None, Decision(action="reject", staff="lan")])
def test_refund_requires_approval(make_ctx, approval):
    ctx = make_ctx()
    result = run_refund(ctx, approval=approval)
    assert result["ok"] is False and "cần nhân viên duyệt" in result["error"]
    assert not (ctx.state_dir / "refunds.json").exists()


@pytest.mark.parametrize("overrides", [{"order_id": "KT123"}, {"amount_vnd": -1}, {"amount_vnd": "100"},
                                       {"approved_by": " "}, {"thread_id": ""}, {"action": "cash"},
                                       {"approved_by": "lan\n"}, {"approved_by": "SĐT0900000002"},
                                       {"amount_vnd": True}, {"amount_vnd": 10**30}, {"authorized": True}])
def test_refund_rejects_invalid_args(make_ctx, overrides):
    ctx = make_ctx()
    result = run_refund(ctx, **overrides)
    assert result["ok"] is False and "Tham số không hợp lệ" in result["error"]
    assert not (ctx.state_dir / "refunds.json").exists()


def test_refund_is_hidden_from_model():
    tool = ALL_TOOLS[TOOL_NAME]
    assert tool.level == 3 and "Không dùng" in tool.description
    assert tool.args.model_validate_json(tool.example).model_dump() == ARGS
    assert TOOL_NAME not in MODEL_TOOLS


def test_refund_audit_records_approver(make_ctx):
    ctx = make_ctx()
    with approved(ctx):
        assert run_refund(ctx)["ok"]
    audit = json.loads((ctx.state_dir / "audit.jsonl").read_text(encoding="utf-8"))
    assert audit["tool"] == TOOL_NAME and audit["approved_by"] == "lan"
