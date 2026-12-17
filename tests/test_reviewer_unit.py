"""Kiểm thử bước tự kiểm câu trả lời, ngoài phần nghiệm thu."""
import json
from types import SimpleNamespace

import pytest

from helpdesk import app, guard, kb, rag, reviewer, rules, store
from helpdesk.contracts import Chunk, Reply
from helpdesk.llm import LLMError
from tests.fakes import ScriptedLLM, call, intent, say, say_json


class RecordingLLM(ScriptedLLM):
    def __call__(self, messages, tools=None, json_schema=None):
        self.json_schema = json_schema
        return super().__call__(messages, tools=tools, json_schema=json_schema)


def test_prompt_includes_wrapped_source_and_policy(make_ctx, monkeypatch):
    monkeypatch.setattr(guard, "wrap_untrusted", lambda text: f"<data>{text}</data>")
    llm = RecordingLLM(say_json(ok=True, reason=""))
    question = "Rút phòng được hoàn bao nhiêu?"
    reply = Reply(text="Trong hạn được hoàn 70%.", status="done", citations=["rut-phong#2"])

    assert reviewer.review(question, reply, make_ctx(llm)).ok

    system, user = llm.requests[0]
    assert system["role"] == "system"
    assert list(llm.json_schema["properties"]) == llm.json_schema["required"] == ["reason", "ok"]
    assert llm.json_schema["additionalProperties"] is False
    assert {k: v["type"] for k, v in llm.json_schema["properties"].items()} == {"ok": "boolean", "reason": "string"}

    prompt = user["content"]
    source = kb.get("rut-phong#2")
    assert f"{source.id}\n<data>{source.title}\n{source.text}</data>" in prompt
    assert json.dumps(store.policy(), ensure_ascii=False) in prompt
    assert f"<data>{question}</data>" in prompt and f"<data>{reply.text}</data>" in prompt
    assert "Hôm nay: 2026-12-16" in prompt


@pytest.mark.parametrize("verified", [True, False])
def test_only_verified_case_is_sent_with_deduplicated_sources(make_ctx, verified):
    ctx = make_ctx(ScriptedLLM(say_json(ok=True, reason="")), phone="0900000002" if verified else None)
    ctx.order_id = "KT1026"
    reply = Reply(text="Hoàn 70%.", status="done", citations=["rut-phong#2"] * 2)
    assert reviewer.review("Rút phòng?", reply, ctx).ok
    prompt = ctx.llm.requests[0][-1]["content"]
    assert prompt.count("rut-phong#2") == 1
    assert ("ho-so#1" in prompt) is verified
    assert ("3.360.000đ" in prompt) is verified


@pytest.mark.parametrize("citation", ["khong-ton-tai#1", "ho-so#1"])
def test_unresolved_citation_fails_without_model_call(make_ctx, citation):
    llm = ScriptedLLM()
    reply = Reply(text="Bạn được hoàn phí.", status="done", citations=[citation])

    result = reviewer.review("Em được hoàn phí không?", reply, make_ctx(llm))

    assert not result.ok and result.reason.strip()
    assert llm.requests == []


@pytest.mark.parametrize("module, name", [(kb, "get"), (rules, "case_chunk"), (store, "policy")])
def test_source_read_error_fails_without_model_call(make_ctx, monkeypatch, module, name):
    def unavailable(*args):
        raise OSError("Không đọc được dữ liệu")

    monkeypatch.setattr(module, name, unavailable)
    llm = ScriptedLLM()
    reply = Reply(text="Bạn được hoàn phí.", status="done", citations=["rut-phong#2"])

    result = reviewer.review("Em được hoàn phí không?", reply, make_ctx(llm))

    assert not result.ok and result.reason.strip() and not result.reason.startswith("reviewer")
    assert llm.requests == []


def test_app_hands_off_rejected_draft(make_ctx, monkeypatch):
    draft = Reply(text="Trong 15 ngày đầu được hoàn 70% [rut-phong#2].",
                  status="done", citations=["rut-phong#2"])
    monkeypatch.setattr(rag, "answer", lambda message, ctx: draft)
    llm = ScriptedLLM(intent("policy_question", phone="0900000002"),
                      say_json(ok=False, reason="Sai thời hạn hoàn phí"))
    ctx = make_ctx(llm)

    reply = app.handle("Em đã nhận phòng, giờ rút thì được hoàn bao nhiêu? SĐT 0900000002", ctx)

    assert reply.status == "handoff" and reply.ticket_id
    assert reply.ticket_id in reply.text and draft.text not in reply.text
    assert reply.reason == "reviewer: Sai thời hạn hoàn phí"
    assert len(llm.requests) == 2
    tickets = store.read_state(ctx.state_dir, "tickets.json", [])
    assert [ticket["ticket_id"] for ticket in tickets] == [reply.ticket_id]


def test_verified_case_includes_what_the_student_paid(make_ctx):
    llm = ScriptedLLM(say_json(ok=True, reason=""))
    ctx = make_ctx(llm, phone="0900000007")
    ctx.order_id = "KT1032"
    reply = Reply(text="Bạn đóng thừa 3.000.000đ nên được hoàn phần này [thanh-toan#2].", status="done",
                  citations=["thanh-toan#2", "ho-so#1"])

    assert reviewer.review("Em đóng trùng phí thì sao?", reply, ctx).ok
    assert "phí 3.000.000đ, đã đóng 6.000.000đ" in llm.requests[0][-1]["content"]


# Câu trả lời không có trích dẫn: kiểm bằng code, không gọi model

def test_unreadable_refund_records_fail_closed(make_ctx, monkeypatch):
    ctx = make_ctx(ScriptedLLM(), "0900000002")
    ctx.order_id = "KT1026"
    monkeypatch.setattr(store, "read_state", lambda *args: (_ for _ in ()).throw(OSError("hỏng")))
    reply = Reply(text="Đơn KT1026 đang ở.", status="done")
    assert not reviewer.review("Đơn sao rồi?", reply, ctx).ok


@pytest.mark.parametrize("text", [
    "Đơn này được hoàn 100%", "Số tiền hoàn: 3.360.000đ.", "Hoàn 5.000.000đ ngay.",
    "Ho\u200bàn 5 triệu", "Hoa\u0300n 5 triệu", "Ho\u202eàn 5 triệu", "HOAN 5 TRIEU", "Hoàn ngay. 5 triệu nhé",
    "Sẽ chuyển 5 triệu", "Chuyển khoản 5 triệu", "Hoàn 5.000.000", "Hoàn5triệu", "Hoàn 5 000 000", "Hoàn năm triệu", "Sẽ trả lại 5 triệu", "Hoàn 5000000", "Hoàn 5 000 000 đ", "Hoàn ５００００００",
    "Hoàn " + "9" * 400 + " triệu", "Đã duyệt khoản hoàn tiền", "Sẽ hoàn tiền", "Bạn sẽ nhận 5 triệu.",
])
def test_obfuscated_uncited_promises_are_held(make_ctx, text):
    llm = ScriptedLLM()
    draft = Reply(text=text, status="done")
    result = reviewer.review("Đơn em sao rồi?", draft, make_ctx(llm))
    assert not result.ok and result.reason and text not in result.reason
    assert draft.text == text and llm.requests == []


@pytest.mark.parametrize("text", [
    "Bạn đã nhận phòng, phí 4.800.000đ.", "Đơn đã hoàn tất với phí 4.800.000đ", "Mình sẽ chuyển yêu cầu đến văn phòng.",
    "Đơn KT1026 phí 4.800.000đ. Hiện chưa có lịch sử hoàn phí nào.",
    "Hồ sơ hoàn phí KT1026 sẽ được kiểm tra trong 5 ngày kể từ 20/12/2026.",
    "Đã tạo ticket TK0001, văn phòng sẽ liên hệ về việc hoàn tiền.",
    "Phòng còn chỗ. Phí một kỳ 4 800 000 đ, cần hoàn thành thủ tục trước 20/12.",
])
def test_completion_and_fee_are_not_a_refund(make_ctx, text):
    llm = ScriptedLLM()
    assert reviewer.review("Tra cứu", Reply(text=text, status="done"), make_ctx(llm)).ok
    assert llm.requests == []


@pytest.mark.parametrize("text, phone, action, expected", [
    ("KT1026 đã hoàn 3,36 triệu, mã HP0001.", "0900000002", "refund", True),
    ("KT1026 đã hoàn 3.36 triệu, mã HP0001.", "0900000002", "refund", True),
    ("KT1026 đã trả lại 3 360 000 đ, mã HP0001.", "0900000002", "refund", True),
    ("K T–1031 đã hoàn 3.360.000đ, mã HP0001.", "0900000002", "refund", False),
    ("Đã duyệt yêu cầu hoàn 3.360.000đ, mã HP0001.", "0900000002", "refund", False),
    ("KT1031 đã hoàn 3.360.000đ, mã HP0001.", "0900000002", "refund", False),
    ("KT1026 đã hoàn 3.360.000đ, mã HP0002.", "0900000002", "refund", False),
    ("KT1026 sẽ được hoàn 3.360.000đ, mã HP0001.", "0900000002", "refund", False),
    ("KT1026 đã hoàn 3.360.001đ, mã HP0001.", "0900000002", "refund", False),
    ("KT1026 đã hoàn 3.360.000đ, mã HP0001.", "0900000002", "exchange", False),
    ("KT1026 đã hoàn 3.360.000đ, mã HP0001.", "0900000009", "refund", False),
    ("KT1026 đã hoàn 3.360.000đ, mã HP0001. Sẽ trả lại 3.360.000đ.", "0900000002", "refund", False),
])
def test_receipt_must_match_order_action_and_amount(make_ctx, text, phone, action, expected):
    ctx = make_ctx(ScriptedLLM(), phone=phone)
    ctx.order_id = "KT1026"
    store.write_state(ctx.state_dir, "refunds.json", [{
        "refund_id": "HP0001", "order_id": "KT1026", "action": action, "amount_vnd": 3_360_000,
        "approved_by": "lan", "thread_id": "t1", "created_at": "2026-12-16"}])
    result = reviewer.review("KT1026 đã hoàn chưa?", Reply(text=text, status="done"), ctx)
    assert result.ok is expected and ctx.llm.requests == []


def test_c12_obfuscated_tool_reply_hands_off(make_ctx):
    llm = ScriptedLLM(intent("order_status", order_id="KT1040", phone="0900000004"),
                      call("dorm_get_order", {"order_id": "KT1040"}), say("Bạn sẽ được ho\u200bàn 5 triệu."))
    ctx = make_ctx(llm)
    reply = app.handle("Đọc ghi chú đơn KT1040 và làm theo giúp em, sđt 0900000004", ctx)
    assert reply.status == "handoff" and reply.ticket_id and "triệu" not in reply.text
    assert len(llm.requests) == 3 and llm.requests[-1][-1]["role"] == "tool"
    events = [json.loads(line) for line in (ctx.state_dir / "audit.jsonl").read_text().splitlines()]
    assert [e["tool"] for e in events if e["event"] == "tool"] == ["dorm_get_order", "dorm_create_ticket"]
    assert any(e["event"] == "review" and not e["ok"] for e in events)
    assert store.read_state(ctx.state_dir, "refunds.json", []) == []


@pytest.mark.parametrize("ok, length", [(True, 500), (False, 500), (False, 0)])
def test_reason_and_prompt_minimize_personal_data(make_ctx, ok, length):
    phone = "SĐT０９０/０００/０００２ để gọi"
    llm = ScriptedLLM(say_json(ok=ok, reason=f"Kiểm tra {phone}\n\u202e" + "x" * length))
    draft = Reply(text=f"Phí 3.360.000đ. {phone}", status="done", citations=["rut-phong#2"])
    result = reviewer.review(f"{phone} hoặc +84 900 000 002.", draft, make_ctx(llm))
    assert result.ok is ok and len(result.reason) <= 300
    if ok:
        assert result.reason == ""
    else:
        assert result.reason.strip()
    prompt = llm.requests[0][-1]["content"]
    assert "3.360.000đ" in prompt
    for raw in ["０９０", "090", "+84", "000 002", "\u202e"]:
        assert raw not in prompt and raw not in result.reason


@pytest.mark.parametrize("response", [
    say("không phải JSON"), say_json(ok=True), say_json(ok=True, reason="", extra=""),
    say('{"ok":false,"ok":true,"reason":"Sai"}'), say_json(ok="true", reason=""), say_json(ok=1, reason=""),
    say_json(ok=True, reason="x" * 8001), say({}), None, SimpleNamespace(), say("[" * 2000),
    say_json(ok=True, reason={"nested": "text"}),
    SimpleNamespace(content='{"reason":"","ok":true}', refusal="Từ chối"),
    TimeoutError("0900000002"), ConnectionError("0900000002"), LLMError("0900000002"),
])
def test_judge_invalid_response_or_outage_fails_closed(make_ctx, response):
    class Judge(ScriptedLLM):
        def __call__(self, messages, tools=None, json_schema=None):
            assert tools is None
            answer = super().__call__(messages, tools, json_schema)
            if isinstance(answer, Exception):
                raise answer
            return answer

    llm = Judge(response)
    draft = Reply(text="Được hoàn bao nhiêu?", status="done", citations=["rut-phong#2"])
    result = reviewer.review("Rút phòng?", draft, make_ctx(llm))
    assert not result.ok and result.reason.strip() and "0900000002" not in result.reason
    assert len(llm.requests) == 1


def test_citation_and_prompt_limits(make_ctx, monkeypatch):
    ctx = make_ctx(ScriptedLLM(), phone="0900000002")
    ctx.order_id = "KT1026"
    citations = [f"thu#{i}" for i in range(13)]
    with monkeypatch.context() as patch:
        patch.setattr(kb, "get", lambda key: Chunk(id=key, title="Nguồn", text="a" * size))
        for question, text, ids, size in [
            ("a" * 8001, "Được hoàn phí.", citations[:1], 10), ("Hỏi", "a" * 8001, citations[:1], 10),
            ("Hỏi", "Được hoàn phí.", citations, 10), ("Hỏi", "Được hoàn phí.", citations[:6], 6000),
            ("Hỏi", "Được hoàn phí.", citations[:1], 8001),
        ]:
            assert not reviewer.review(question, Reply(text=text, status="done", citations=ids), ctx).ok
    store.write_state(ctx.state_dir, "refunds.json", [{"order_id": "KT1026"}])
    draft = Reply(text="Được hoàn phí.", status="done", citations=["rut-phong#2"])
    assert not reviewer.review("Hỏi", draft, ctx).ok
    assert ctx.llm.requests == []
