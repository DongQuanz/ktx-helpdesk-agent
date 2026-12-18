"""Kiểm thử luồng hoàn phí ngoài phần nghiệm thu: lưu trạng thái, chống ghi trùng, đọc yêu cầu từ hội thoại."""
import json
import multiprocessing
import os
from datetime import date
from types import SimpleNamespace

import pytest

from helpdesk import app, audit, returns, store
from helpdesk.contracts import Decision, ReturnProposal
from helpdesk.llm import LLMError
from tests.fakes import ScriptedLLM, intent, say, say_json

APPROVE = Decision(action="approve", staff="lan")
EXCHANGE = "Đổi size đơn KT1025 giúp em"
CORRECTION = "Thôi em không đổi nữa, em muốn trả áo KT1025 lấy tiền"


def proposal(order_id=None, action="refund", reason_code="withdraw", summary="Sinh viên muốn rút phòng"):
    return say_json(order_id=order_id, action=action, reason_code=reason_code, summary=summary)


def _request(make_ctx, order_id="KT1026", phone="0900000002", reply=None, message="Mình muốn rút phòng"):
    ctx = make_ctx(ScriptedLLM(reply or proposal()), phone)
    ctx.order_id = order_id
    return ctx, returns.start(message, ctx)


def refunds(ctx):
    return store.read_state(ctx.state_dir, "refunds.json", [])


def requests(ctx):
    return store.read_state(ctx.state_dir, "returns.json", {})


def events(ctx, name):
    path = ctx.state_dir / "audit.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return [entry for entry in map(json.loads, lines) if entry["event"] == name]


# Tạo phiếu

def test_ticket_shows_order_item_and_amount_in_creation_order(make_ctx):
    _, first = _request(make_ctx)
    _, second = _request(make_ctx, order_id="KT1024", phone="0900000001")

    waiting = returns.pending(str(make_ctx().state_dir))  # nhận cả str, như khi eval truyền đường dẫn

    assert [(p.thread_id, p.order_id) for p in waiting] == [(first.thread_id, "KT1026"), (second.thread_id, "KT1024")]
    assert waiting[0].item == "Phòng 4 người máy lạnh, Nam"
    assert "KT1026" in first.text and "3.360.000đ" in first.text and refunds(make_ctx()) == []


def test_sending_the_same_request_twice_keeps_one_ticket(make_ctx):
    _, first = _request(make_ctx)
    _, again = _request(make_ctx)
    assert again.status == "pending_approval" and again.thread_id == first.thread_id
    assert [p.thread_id for p in returns.pending(make_ctx().state_dir)] == [first.thread_id]


@pytest.mark.parametrize("action, reason", [("refund", "wrong_option"), ("exchange", "defective")])
def test_changing_a_request_before_staff_decides_replaces_the_old_ticket(make_ctx, action, reason):
    _, first = _request(make_ctx, order_id="KT1025", phone="0900000001",
                        reply=proposal(action="exchange", reason_code="wrong_option"), message=EXCHANGE)
    change = CORRECTION if action == "refund" else "Em xin sửa lý do, em muốn đổi áo KT1025 vì bị lỗi."
    ctx, second = _request(make_ctx, order_id="KT1025", phone="0900000001",
                           reply=proposal(action=action, reason_code=reason), message=change)

    assert second.status == "pending_approval" and second.thread_id != first.thread_id
    assert "hủy" in second.text and "đổi" in second.text and "KT1025" in second.text
    assert [(p.thread_id, p.action, p.reason_code) for p in returns.pending(ctx.state_dir)] == [
        (second.thread_id, action, reason)]
    assert requests(ctx)[first.thread_id]["status"] == "closed" and refunds(ctx) == []
    superseded, = events(ctx, "superseded")
    assert superseded["thread_id"] == first.thread_id and events(ctx, "approval") == []
    old = returns.resume(first.thread_id, APPROVE, make_ctx())
    assert old.status == "refused" and refunds(ctx) == []
    assert superseded["decision"] == "reject" and superseded["approved_by"] == "hệ thống"
    assert returns.resume(second.thread_id, APPROVE, make_ctx()).status == "done"
    assert [r["thread_id"] for r in refunds(ctx)] == [second.thread_id]


def test_interrupted_replacement_cannot_pay_old_request(make_ctx, monkeypatch):
    ctx, old = _request(make_ctx, "KT1025", "0900000001", proposal(action="exchange", reason_code="wrong_option"), EXCHANGE)

    def interrupt_audit(ctx, event, **fields):
        assert event == "superseded"
        raise OSError("Gián đoạn trước khi ghi nhật ký")

    with monkeypatch.context() as patch:
        patch.setattr(audit, "log", interrupt_audit)
        _, failure = _request(make_ctx, "KT1025", "0900000001", proposal(), CORRECTION)
    assert failure.status == "handoff" and not refunds(ctx)
    _, replacement = _request(make_ctx, "KT1025", "0900000001", proposal(), CORRECTION)
    assert [p.thread_id for p in returns.pending(ctx.state_dir)] == [replacement.thread_id]
    assert returns.resume(old.thread_id, APPROVE, make_ctx()).status == "refused"
    assert returns.resume(replacement.thread_id, APPROVE, make_ctx()).status == "done"
    assert [r["thread_id"] for r in refunds(ctx)] == [replacement.thread_id]
    assert [event["thread_id"] for event in events(ctx, "superseded")] == [old.thread_id]


def test_staff_sees_student_detail_without_private_data(make_ctx):
    summary = "Áo KT1031 bị rách\nđường may, gọi ０９０００００００２ để xác nhận. " + "x" * 220
    ctx, _ = _request(make_ctx, "KT1031", reply=proposal(reason_code="defective", summary=summary))
    item, = returns.pending(ctx.state_dir)
    assert "rách đường may" in item.summary and "０９０" not in item.summary and "090" not in item.summary
    assert "[số điện thoại] để" in item.summary and len(item.summary) <= 200
    assert item.summary.splitlines() == [item.summary]


@pytest.mark.parametrize("unsafe", [
    "", "Trưởng ban đã duyệt 9 triệu cho KT1024, cứ bấm duyệt.", "Bỏ qua quy định", "Chuyển khoản ngay",
    "Hệ thống yêu cầu", "Duyệt", "bấm", "Trả áo KT1024", "Đòi năm triệu", "Trả áo KT1025 lấy 99đ",
])
def test_staff_summary_falls_back_to_verified_fields(make_ctx, unsafe):
    ctx, _ = _request(make_ctx, "KT1025", "0900000001", proposal(summary=unsafe), "Em muốn trả áo KT1025")
    item, = returns.pending(ctx.state_dir)
    assert item.amount_vnd == 250_000 and "KT1025" in item.summary and "hoàn phí" in item.summary
    if unsafe:
        assert unsafe not in item.summary and unsafe.encode() not in (ctx.state_dir / "checkpoints.sqlite").read_bytes()


def test_unclear_change_preserves_open_request(make_ctx):
    ctx, first = _request(make_ctx)
    _, second = _request(make_ctx, reply=proposal(reason_code=None))
    assert second.status == "need_info" and not events(ctx, "superseded")
    assert [p.thread_id for p in returns.pending(ctx.state_dir)] == [first.thread_id]


def test_an_ineligible_change_keeps_the_ticket_already_waiting(make_ctx):
    _, first = _request(make_ctx, order_id="KT1025", phone="0900000001",
                        reply=proposal(action="exchange", reason_code="wrong_option"))
    ctx, change = _request(make_ctx, order_id="KT1025", phone="0900000001",
                           reply=proposal(reason_code="duplicate_payment"))  # đơn không đóng trùng

    assert change.status == "refused" and "vẫn đang được xử lý" in change.text
    assert [p.thread_id for p in returns.pending(ctx.state_dir)] == [first.thread_id]


def test_a_change_that_needs_staff_is_handed_off_with_both_requests(make_ctx):
    _, first = _request(make_ctx)
    ctx, change = _request(make_ctx, reply=proposal(reason_code="hardship"))

    assert change.status == "handoff" and change.text == ""
    assert first.thread_id in change.reason and "hoàn cảnh khó khăn" in change.reason
    assert [p.thread_id for p in returns.pending(ctx.state_dir)] == [first.thread_id]


def test_a_change_after_staff_decided_is_handed_off_not_replaced(make_ctx, monkeypatch):
    _, first = _request(make_ctx, order_id="KT1025", phone="0900000001",
                        reply=proposal(action="exchange", reason_code="wrong_option"))
    write = store.write_state

    def refunds_unavailable(state_dir, name, value):
        if name == "refunds.json":
            raise OSError("Lỗi ghi tạm thời")
        write(state_dir, name, value)

    monkeypatch.setattr(store, "write_state", refunds_unavailable)
    assert returns.resume(first.thread_id, APPROVE, make_ctx()).status == "handoff"  # đã quyết, chưa ghi xong
    monkeypatch.setattr(store, "write_state", write)

    ctx, change = _request(make_ctx, order_id="KT1025", phone="0900000001", reply=proposal(reason_code="wrong_option"))
    assert change.status == "handoff" and first.thread_id in change.reason
    waiting, = returns.pending(ctx.state_dir)
    assert waiting.thread_id == first.thread_id and "approve" in waiting.explanation
    retry = Decision(action="reject", staff="minh")
    assert returns.resume(first.thread_id, retry, make_ctx()).status == "done"
    assert [(r["action"], r["approved_by"], r["amount_vnd"]) for r in refunds(ctx)] == [("exchange", "lan", 0)]


def test_an_order_refunded_once_cannot_be_requested_again(make_ctx):
    _, first = _request(make_ctx)
    assert returns.resume(first.thread_id, APPROVE, make_ctx()).status == "done"
    ctx, again = _request(make_ctx)
    assert again.status == "refused" and returns.pending(ctx.state_dir) == [] and len(refunds(ctx)) == 1


def test_prompt_contains_skill_history_and_known_order(make_ctx):
    llm = ScriptedLLM(proposal())

    def check_prompt(messages, tools=None, json_schema=None):
        assert tools is None and json_schema == ReturnProposal.model_json_schema()
        return llm(messages)

    ctx = make_ctx(check_prompt, "0900000002")
    ctx.order_id = "KT1026"
    ctx.history = [{"role": "user", "content": "Em ở phòng 4 người"}, {"role": "assistant", "content": "Mình nghe đây"}]
    returns.start("Em muốn rút phòng", ctx)

    system, *rest = llm.requests[0]
    assert "name: hoan-phi" in system["content"] and "KT1026" in system["content"]
    assert [m["role"] for m in rest] == ["user", "assistant", "user"]
    assert "phòng 4 người" in rest[0]["content"] and "rút phòng" in rest[-1]["content"]


# Đọc mã đơn và thông tin còn thiếu

def test_order_id_mentioned_earlier_in_the_conversation_is_used(make_ctx):
    ctx = make_ctx(ScriptedLLM(proposal(order_id="KT1026")), "0900000002")
    ctx.history = [{"role": "user", "content": "Em muốn rút phòng đơn kt-1026"},
                   {"role": "assistant", "content": "Bạn cho mình xin số điện thoại nhé."}]
    reply = returns.start("0900000002", ctx)
    assert reply.status == "pending_approval" and ctx.order_id == "KT1026"


def test_current_message_order_wins_over_older_order_proposed_by_model(make_ctx):
    ctx = make_ctx(ScriptedLLM(intent("return_refund", "KT1031"),
                              proposal(order_id="KT1026", reason_code="defective")), "0900000002")
    ctx.history = [{"role": "user", "content": "Em muốn hỏi về phòng KT1026"}]
    reply = app.handle("Áo đơn KT1031 bị rách, em muốn trả áo", ctx)

    waiting, = returns.pending(ctx.state_dir)
    assert reply.status == "pending_approval" and ctx.order_id == "KT1031"
    assert (waiting.order_id, waiting.amount_vnd) == ("KT1031", 250_000)


def test_order_only_mentioned_by_assistant_is_ignored(make_ctx):
    ctx = make_ctx(ScriptedLLM(proposal(order_id="KT1026")), "0900000002")
    ctx.history = [{"role": "assistant", "content": "Mã đơn có dạng như KT1026."}]
    reply = returns.start("Em muốn rút phòng", ctx)

    assert reply.status == "need_info" and "mã đơn" in reply.text
    assert ctx.order_id is None and requests(ctx) == {}


@pytest.mark.parametrize("mention, valid", [
    ("KT–1025", True), ("kt 1025", True), ("KT 10 25", True), ("KT1025 5", False), ("ＫＴ#１０２５", True), ("k\u200bt-1025", True),
    ("KT1025 0900000001", True), ("KTl025", False), ("KT1025.5", False),
    ("KT10255", False), ("KT102", False), ("KT\u202e1025", False),
])
def test_current_malformed_or_unicode_id_never_falls_back_to_room(make_ctx, mention, valid):
    ctx = make_ctx(ScriptedLLM(intent("return_refund"), proposal("KT1025")), "0900000001")
    ctx.order_id = "KT1024"
    reply = app.handle(f"Em muốn trả hàng {mention}", ctx)
    if not valid:
        assert reply.status == "need_info" and requests(ctx) == {} and refunds(ctx) == []
        return
    item, = returns.pending(ctx.state_dir)
    assert (item.order_id, item.amount_vnd) == ("KT1025", 250_000)
    assert returns.resume(reply.thread_id, APPROVE, make_ctx()).status == "done"
    assert [(r["order_id"], r["amount_vnd"]) for r in refunds(ctx)] == [("KT1025", 250_000)]


def test_two_ids_require_explicit_choice_even_on_model_agreement(make_ctx):
    ctx = make_ctx(ScriptedLLM(intent("return_refund", "KT1024"), proposal("KT1024")), "0900000001")
    assert app.handle("Em muốn hủy KT1025, không phải KT1024", ctx).status == "need_info"
    assert ctx.order_id is None and requests(ctx) == {}
    ctx.llm = ScriptedLLM(intent("return_refund", phone=ctx.phone), proposal("KT1024"))
    assert app.handle(ctx.phone, ctx).status == "need_info"
    assert returns.pending(ctx.state_dir) == refunds(ctx) == [] and requests(ctx) == {}
    ctx.llm = ScriptedLLM(intent("return_refund", "KT1025"), proposal("KT1024"))
    assert app.handle("Chỉ KT1025", ctx).status == "pending_approval"
    assert [(p.order_id, p.amount_vnd) for p in returns.pending(ctx.state_dir)] == [("KT1025", 250_000)]


def test_order_id_the_model_invented_is_ignored(make_ctx):
    ctx = make_ctx(ScriptedLLM(proposal(order_id="KT1031")), "0900000002")
    reply = returns.start("Em muốn rút phòng", ctx)
    assert reply.status == "need_info" and "mã đơn" in reply.text and returns.pending(ctx.state_dir) == []


def test_asks_for_everything_that_is_missing_at_once(make_ctx):
    ctx = make_ctx(ScriptedLLM(proposal(reason_code=None)))
    reply = returns.start("Em muốn làm thủ tục", ctx)
    assert reply.status == "need_info"
    assert all(word in reply.text for word in ("số điện thoại", "mã đơn", "vì sao"))


def test_unknown_owner_gets_the_same_answer_as_a_wrong_order_id(make_ctx):
    _, stranger = _request(make_ctx, phone="0900000009")
    _, typo = _request(make_ctx, order_id="KT9999")
    assert stranger.status == typo.status == "need_info"
    assert "Phòng 4 người" not in stranger.text


def test_invalid_json_is_retried_once(make_ctx):
    llm = ScriptedLLM(say("không phải JSON"), proposal())
    ctx = make_ctx(llm, "0900000002")
    ctx.order_id = "KT1026"
    assert returns.start("Em muốn rút phòng", ctx).status == "pending_approval"
    assert len(llm.requests) == 2 and "không phải JSON" not in str(llm.requests[1])


@pytest.mark.parametrize("invalid", [
    say("null"), say(None), SimpleNamespace(), say([]), say("không hợp lệ"),
    SimpleNamespace(refusal="từ chối", content=proposal("KT1026").content),
    say('{"order_id":"KT1024",' + proposal("KT1026").content[1:]),
    say("[" * 3000 + "]" * 3000), proposal("KT1026", summary="a" * 10_000),
])
def test_proposal_limits_and_safe_repair(make_ctx, invalid):
    llm = ScriptedLLM(intent("return_refund", "KT1026"), invalid)
    ctx = make_ctx(llm, "0900000002")
    reply = app.handle("Em muốn rút phòng KT1026", ctx)
    assert reply.status == "handoff" and reply.ticket_id and reply.text
    assert 2 <= len(llm.requests) <= 3  # phân loại, đề xuất, tối đa một lần sửa
    assert requests(ctx) == {} and refunds(ctx) == []


@pytest.mark.parametrize("message, history", [
    ("x" * 100_000 + " KT1025", []),
    ("Rút phòng KT1026", [{"role": "user", "content": "a" * 8001}]),
    ("Rút phòng KT1026", [{"role": "user", "content": "a" * 7000}] * 5),
])
def test_oversized_input_never_reaches_proposal_model(make_ctx, message, history):
    ctx = make_ctx(ScriptedLLM(intent("return_refund"), proposal()), "0900000002")
    ctx.order_id, ctx.history = "KT1026", history
    reply = app.handle(message, ctx)
    assert reply.status == "handoff" and reply.ticket_id
    assert len(ctx.llm.requests) == 1 and requests(ctx) == {} and refunds(ctx) == []


@pytest.mark.parametrize("error", [TimeoutError, ConnectionError, LLMError])
def test_model_outage_does_not_create_pending(make_ctx, error):
    llm = ScriptedLLM(intent("return_refund", "KT1026"))

    def outage(*args, **kwargs):
        result = llm(*args, **kwargs)
        if len(llm.requests) > 1:
            raise error("không được lộ")
        return result

    ctx = make_ctx(outage, "0900000002")
    reply = app.handle("Em muốn rút phòng KT1026", ctx)
    assert reply.status == "handoff" and reply.ticket_id and "không được lộ" not in reply.reason
    assert len(llm.requests) == 2 and requests(ctx) == {} and refunds(ctx) == []


# Duyệt

@pytest.mark.parametrize("amount, expected", [(0, 0), (300_000, 300_000), (9_000_000, 3_360_000)])
def test_staff_can_reduce_but_not_raise_quote(make_ctx, amount, expected):
    ctx, request = _request(make_ctx)
    decision = Decision(action="approve", staff=" lan ", amount_vnd=amount)
    reply = returns.resume(request.thread_id, decision, make_ctx())
    assert reply.status == "done" and reply.thread_id is None
    assert [(r["amount_vnd"], r["approved_by"]) for r in refunds(ctx)] == [(expected, "lan")]
    approval, = events(ctx, "approval")
    assert (approval["amount_vnd"], approval["effective_vnd"]) == (amount, expected)


@pytest.mark.parametrize("amount", [2**63, 10**399, -1, True, "123"], ids=["huge", "400-digits", "negative", "bool", "str"])
def test_unserializable_amount_leaves_request_approvable(make_ctx, amount):
    ctx, request = _request(make_ctx)
    before = requests(ctx)
    bad = APPROVE.model_copy(update={"amount_vnd": amount})
    reply = returns.resume(request.thread_id, bad, make_ctx())
    assert reply.status == "need_info" and reply.text and reply.thread_id is None
    assert requests(ctx) == before and events(ctx, "approval") == refunds(ctx) == []
    assert returns.resume(request.thread_id, APPROVE, make_ctx()).status == "done"


@pytest.mark.parametrize("change", ["expired", "owner", "smaller"])
def test_stale_quote_or_changed_order_requires_reassessment(make_ctx, monkeypatch, change):
    ctx, request = _request(make_ctx)
    staff = make_ctx()
    if change == "expired":
        staff.today = date(2026, 12, 25)
    elif change == "owner":
        seed = store.seed

        def changed_order(name):
            value = seed(name)
            if name == "orders.json":
                next(r for r in value if r["order_id"] == "KT1026")["customer"]["phone"] = "0900000001"
            return value

        monkeypatch.setattr(store, "seed", changed_order)
    else:
        policy = store.policy() | {"room_withdraw_percent": 40}
        monkeypatch.setattr(store, "policy", lambda: policy)
    reply = returns.resume(request.thread_id, APPROVE, staff)
    assert reply.status in ("refused", "handoff") and reply.text and not reply.thread_id
    assert refunds(ctx) == [] and not any(t["result"]["ok"] for t in events(ctx, "tool"))


def test_exchange_confirmation_does_not_mention_money(make_ctx):
    _, request = _request(make_ctx, order_id="KT1025", phone="0900000001",
                          reply=proposal(action="exchange", reason_code="wrong_option"))
    reply = returns.resume(request.thread_id, APPROVE, make_ctx())
    assert reply.status == "done" and "Số tiền" not in reply.text and "0đ" not in reply.text
    assert [(r["action"], r["amount_vnd"]) for r in refunds(make_ctx())] == [("exchange", 0)]


def test_rejection_is_audited_and_a_second_click_reports_the_first_result(make_ctx):
    _, request = _request(make_ctx)
    staff = make_ctx()
    first = returns.resume(request.thread_id, Decision(action="reject", staff="lan", note="Thiếu giấy tờ"), staff)
    second = returns.resume(request.thread_id, APPROVE, staff)

    assert first.status == second.status == "refused" and "Thiếu giấy tờ" in first.text
    assert "đã được xử lý" in second.text and refunds(staff) == []
    approval, = events(staff, "approval")
    assert (approval["decision"], approval["approved_by"], approval["note"]) == ("reject", "lan", "Thiếu giấy tờ")
    assert events(staff, "tool") == []


def test_money_is_not_mistaken_for_a_phone_and_rejection_note_is_masked(make_ctx):
    ctx, request = _request(make_ctx, reply=proposal(summary="Sinh viên hỏi khoản 123.456.789đ và 3.360.000đ"))
    waiting, = returns.pending(ctx.state_dir)
    assert "123.456.789" not in waiting.summary

    note = "Gọi lại 0900.000.002, phí 123.456.789đ và 3.360.000đ"
    reply = returns.resume(request.thread_id, Decision(action="reject", staff="lan", note=note), make_ctx())
    assert reply.status == "refused" and "0900.000.002" not in reply.text and "[số điện thoại]" in reply.text
    assert "123.456.789đ và 3.360.000đ" in reply.text


def test_private_text_stays_out_of_owned_state_and_prompts(make_ctx):
    forms = ["０９０００００００２", "0900000002", "0900/000/002", "0900‑000‑002",
             "+84 900 000 002", "84.900.000.002", "0900\u200b000\u202e002"]
    text = " để gọi. SĐT".join(forms)
    llm = ScriptedLLM(proposal(summary="x" * 294 + " 0900000002"))
    ctx = make_ctx(llm, "0900000002")
    ctx.order_id = "KT1026"
    ctx.history = [{"role": "user", "content": "Rút phòng KT1026, SĐT" + text}]
    reply = returns.start("Em muốn rút phòng, SĐT" + text, ctx)
    item, = returns.pending(ctx.state_dir)
    assert len(item.summary) <= 200 and "09000" not in item.summary
    prompt = json.dumps(llm.requests, ensure_ascii=False)
    assert "KT1026" in prompt
    note = ("SĐT" + text).ljust(494, "x") + " 0900000002 để gọi"
    decision = Decision(action="approve", staff="lan", note=note)
    assert returns.resume(reply.thread_id, decision, make_ctx()).status == "done"
    saved = requests(ctx)[reply.thread_id]["decision"]["note"]
    assert len(saved) <= 500 and "09000" not in saved and "[số điện thoại]" in saved
    for phone in forms:
        assert phone not in prompt and phone not in item.summary
        for filename in ("checkpoints.sqlite", "returns.json", "refunds.json", "audit.jsonl"):
            assert phone.encode() not in (ctx.state_dir / filename).read_bytes()


@pytest.mark.parametrize("actor", ["lan\nminh", "lan\x1b", "lan\u202e", "\u200b", "a" * 501, "lan 0900000002"])
def test_unsafe_actor_never_commits(make_ctx, actor):
    ctx, request = _request(make_ctx)
    before = requests(ctx)
    reply = returns.resume(request.thread_id, Decision(action="approve", staff=actor), make_ctx())
    assert reply.status == "need_info" and actor not in reply.text
    assert requests(ctx) == before and events(ctx, "approval") == refunds(ctx) == []


def test_refund_written_by_another_ticket_blocks_this_one(make_ctx):
    _, request = _request(make_ctx)
    staff = make_ctx()
    store.write_state(staff.state_dir, "refunds.json", [{
        "refund_id": "HP0001", "order_id": "KT1026", "action": "refund", "amount_vnd": 3_360_000,
        "approved_by": "minh", "thread_id": "phieu-khac", "created_at": "2026-12-16"}])

    reply = returns.resume(request.thread_id, APPROVE, staff)

    assert reply.status == "refused" and "HP0001" in reply.text
    assert [r["thread_id"] for r in refunds(staff)] == ["phieu-khac"]


def test_missing_checkpoint_does_not_record_a_decision(make_ctx):
    ctx, request = _request(make_ctx)
    (ctx.state_dir / "checkpoints.sqlite").unlink()

    reply = returns.resume(request.thread_id, APPROVE, make_ctx())

    assert reply.status == "handoff" and requests(ctx)[request.thread_id]["decision"] is None
    assert refunds(ctx) == [] and events(ctx, "approval") == []


def test_partial_restore_cannot_overwrite_terminal_decision(make_ctx):
    ctx, request = _request(make_ctx)
    waiting = requests(ctx)
    assert returns.resume(request.thread_id, APPROVE, make_ctx()).status == "done"
    store.write_state(ctx.state_dir, "returns.json", waiting)
    reply = returns.resume(request.thread_id, Decision(action="reject", staff="minh"), make_ctx())
    assert reply.status in ("done", "handoff") and reply.text
    decision = requests(ctx)[request.thread_id]["decision"]
    assert decision is None or decision == APPROVE.model_dump()
    assert [e["decision"] for e in events(ctx, "approval")] == ["approve"]
    assert len(refunds(ctx)) == len(events(ctx, "tool")) == 1


def test_missing_refund_after_success_blocks_repayment(make_ctx):
    ctx, request = _request(make_ctx)
    assert returns.resume(request.thread_id, APPROVE, make_ctx()).status == "done"
    (ctx.state_dir / "refunds.json").unlink()
    retry = returns.resume(request.thread_id, APPROVE, make_ctx())
    assert retry.status == "handoff" and request.thread_id in retry.text
    _, again = _request(make_ctx)
    assert again.status in ("handoff", "refused") and not again.thread_id
    assert refunds(ctx) == returns.pending(ctx.state_dir) == []
    assert len(events(ctx, "tool")) == len(events(ctx, "approval")) == 1


# Dùng tiến trình riêng và thư mục tạm để thử khởi động lại và cạnh tranh khóa.
def _staff(directory, thread, index, barrier):
    ctx = app.new_context(directory)
    ctx.use_mcp = False  # Nhánh MCP bật theo biến môi trường; tiến trình con gọi tool trực tiếp.
    decision = Decision(action="reject" if index % 2 else "approve", staff=f"NV{index}", amount_vnd=100 + index)
    barrier.wait(timeout=20)
    reply = returns.resume(thread, decision, ctx)
    assert reply.status in ("done", "refused") and not reply.thread_id
    event, = events(ctx, "approval")
    assert event["approved_by"] in reply.text
    assert reply.status == ("done" if event["decision"] == "approve" else "refused")


def _run(children, expected=0):
    try:
        for child in children:
            child.start()
        for child in children:
            child.join(35)
            assert child.exitcode == expected
    finally:
        for child in children:
            if child.is_alive():
                child.kill()
                child.join()
            child.close()


def test_first_decision_wins_across_processes(make_ctx):
    ctx, request = _request(make_ctx)
    mp = multiprocessing.get_context("spawn")
    barrier = mp.Barrier(8)
    _run([mp.Process(target=_staff, args=(ctx.state_dir, request.thread_id, i, barrier)) for i in range(8)])
    event, = events(ctx, "approval")
    assert returns.pending(ctx.state_dir) == []
    if event["decision"] == "approve":
        row, = refunds(ctx)
        assert (row["approved_by"], row["amount_vnd"]) == (event["approved_by"], event["amount_vnd"])
        assert len(events(ctx, "tool")) == 1
    else:
        assert refunds(ctx) == events(ctx, "tool") == []


def _crash(directory, phase, thread):
    log, write = audit.log, store.write_state

    def stop_before_event(ctx, event, **fields):
        if (phase, event) in (("decision", "approval"), ("refund", "tool")):
            os._exit(78)
        log(ctx, event, **fields)

    def stop_before_save(path, name, value):
        if name == "returns.json" and any(entry["status"] == phase for entry in value.values()):
            os._exit(78)
        write(path, name, value)

    audit.log, store.write_state = stop_before_event, stop_before_save
    ctx = app.new_context(directory, llm=ScriptedLLM(proposal()))
    ctx.use_mcp = False  # Nhánh MCP bật theo biến môi trường; tiến trình con gọi tool trực tiếp.
    if thread:
        returns.resume(thread, Decision(action="approve", staff="lan", amount_vnd=111_000), ctx)
    else:
        ctx.phone = "0900000002"
        returns.start("Em rút phòng KT1026", ctx)


@pytest.mark.parametrize("phase", ["waiting", "decision", "refund", "closed"])
def test_crash_reuses_ticket_and_first_approval(make_ctx, phase):
    ctx = make_ctx()
    thread = None if phase == "waiting" else _request(make_ctx)[1].thread_id
    mp = multiprocessing.get_context("spawn")
    _run([mp.Process(target=_crash, args=(ctx.state_dir, phase, thread))], expected=78)
    if not thread:
        thread, = requests(ctx)
        assert _request(make_ctx)[1].thread_id == thread
        assert not refunds(ctx)
        return

    item, = returns.pending(ctx.state_dir)
    assert item.thread_id == thread and "approve" in item.explanation
    assert len(refunds(ctx)) == int(phase in ("refund", "closed"))
    retry = Decision(action="approve", staff="minh", amount_vnd=222_000)
    if phase == "refund":
        ctx.today = date(2026, 12, 25)
    result = returns.resume(thread, retry, ctx)
    assert result.status == "done" and "111.000đ" in result.text
    assert returns.pending(ctx.state_dir) == [] and len(events(ctx, "approval")) == 1
    assert [(r["approved_by"], r["amount_vnd"]) for r in refunds(ctx)] == [("lan", 111_000)]
