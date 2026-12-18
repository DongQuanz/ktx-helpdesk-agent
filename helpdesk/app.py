"""Luồng chính: chặn injection -> phân loại -> nhớ khách -> rẽ nhánh -> kiểm câu trả lời -> gửi."""
import json
import os
import uuid
from datetime import date
from pathlib import Path

from helpdesk import audit, guard, loop, memory, rag, returns, reviewer, store
from helpdesk.contracts import Context, Reply
from helpdesk.intent import classify
from helpdesk.llm import LLMError, chat
from helpdesk.tools import MODEL_TOOLS, execute

STATE_DIR = store.ROOT / "var"
HISTORY_LIMIT = 12  # số tin nhắn gần nhất giữ trong context


def new_context(state_dir: Path = STATE_DIR, session_id: str | None = None, llm=chat, audit_file=None,
                use_mcp: bool | None = None) -> Context:
    if use_mcp is None:  # mặc định dùng MCP; đặt HELPDESK_MCP=0 để gọi hàm trực tiếp
        use_mcp = os.environ.get("HELPDESK_MCP", "1") != "0"
    # Ngày lấy từ dữ liệu mẫu, để hạn hoàn phí và kết quả eval không đổi theo ngày chạy.
    return Context(session_id=session_id or uuid.uuid4().hex[:8], llm=llm, state_dir=Path(state_dir),
                   today=date.fromisoformat(store.seed("dorm.json")["today"]), audit_file=audit_file, use_mcp=use_mcp)


def handle(message: str, ctx: Context) -> Reply:
    audit.log(ctx, "message", text=message)
    reply = _handle(message, ctx)
    memory.remember(ctx, message, reply)
    if reply.status != "blocked":  # tin bị chặn không được ở lại trong context
        ctx.history = [*ctx.history, {"role": "user", "content": message},
                       {"role": "assistant", "content": reply.text}][-HISTORY_LIMIT:]
    audit.log(ctx, "reply", **reply.model_dump())
    return reply


def _handle(message: str, ctx: Context) -> Reply:
    verdict = guard.check_input(message)
    audit.log(ctx, "guard", **verdict.model_dump())
    if verdict.blocked:
        return Reply(text="Mình không xử lý được yêu cầu này. Bạn cần tra đơn, hỏi quy định hay làm thủ tục hoàn phí thì nhắn mình nhé.",
                     status="blocked", reason=verdict.reason)
    try:
        request = classify(message, ctx.llm, ctx.history)
    except (LLMError, ValueError) as exc:
        return hand_off(ctx, "other", message, str(exc))
    audit.log(ctx, "classify", **request.model_dump())
    if request.phone and request.phone != ctx.phone:
        if ctx.phone:
            ctx.order_id, ctx.facts = None, []  # đổi sang khách khác thì quên khách cũ
        ctx.phone = request.phone
    if request.order_id:
        ctx.order_id = request.order_id
    memory.recall(ctx)
    if request.intent == "urgent":
        return _urgent(message, ctx)

    try:
        if request.intent == "policy_question":
            reply = rag.answer(message, ctx)
        elif request.intent == "return_refund":
            reply = returns.start(message, ctx)
        else:
            reply = _run_loop(message, ctx, request)
        reply.route = request.intent
        if reply.status == "done":
            review = reviewer.review(message, reply, ctx)
            audit.log(ctx, "review", **review.model_dump())
            if not review.ok:
                reply = Reply(text="", status="handoff", reason=f"reviewer: {review.reason}")
    except (LLMError, ValueError) as exc:  # ValueError gồm cả JSON sai schema từ model
        reply = Reply(text="", status="handoff", reason=f"{type(exc).__name__}: {exc}"[:300])
    if reply.status == "handoff" and not reply.text:
        reply = hand_off(ctx, request.intent, message, reply.reason)
    reply.route = request.intent
    return reply


def _run_loop(message: str, ctx: Context, request) -> Reply:
    known = {"intent": request.intent, "order_id": ctx.order_id, "da_co_so_dien_thoai": bool(ctx.phone)}
    system = f"{loop.SYSTEM}\n\nĐã biết: {json.dumps(known, ensure_ascii=False)}"
    if ctx.facts:
        system += f"\nKhách quen, các điều đã ghi nhớ:\n{memory.describe(ctx.facts)}"
    result = loop.run([{"role": "system", "content": system}, *ctx.history, {"role": "user", "content": message}], ctx)
    audit.log(ctx, "loop", status=result.status, steps=result.steps, tool_calls=result.tool_calls, reason=result.reason)
    if result.status != "done":
        return Reply(text="", status="handoff", reason=f"{result.status}: {result.reason}")
    return Reply(text=result.answer, status="done")


def _urgent(message: str, ctx: Context) -> Reply:
    """Chuyện an toàn thì đưa thẳng tới người thật bằng câu viết sẵn, không để model tư vấn."""
    ticket = hand_off(ctx, "urgent", message, "khẩn cấp")
    text = ("Mình lo cho bạn, và việc này cần người thật ở bên hỗ trợ ngay. Bạn hãy báo bảo vệ trực "
            "hoặc gọi cho một người bạn tin tưởng. Gọi 115 khi cần cấp cứu, 114 nếu có cháy.")
    if ticket.ticket_id:
        text += f" Mình đã báo văn phòng, mã ticket {ticket.ticket_id}."
    return Reply(text=text, status="handoff", route="urgent", ticket_id=ticket.ticket_id, reason="khẩn cấp")


CATEGORIES = {"order_status": "registration", "stock_check": "registration", "return_refund": "refund",
              "complaint": "facility", "policy_question": "other", "urgent": "urgent", "other": "other"}


def hand_off(ctx: Context, intent: str, message: str, reason: str) -> Reply:
    """Agent không làm được thì nói rõ và để lại ticket cho nhân viên thật."""
    arguments = json.dumps({"category": CATEGORIES[intent], "order_id": ctx.order_id,
                            "summary": f"Chuyển từ agent: {message}"[:500]}, ensure_ascii=False)
    result = execute(MODEL_TOOLS, "dorm_create_ticket", arguments, ctx)
    if result["ok"]:
        text = f"Mình chưa xử lý được yêu cầu này nên đã chuyển cho nhân viên, mã ticket {result['ticket_id']}. Văn phòng sẽ liên hệ lại bạn nhé."
    else:
        text = "Mình chưa xử lý được yêu cầu này. Bạn cho mình xin số điện thoại để nhân viên liên hệ lại nhé."
    return Reply(text=text, status="handoff", route=intent, ticket_id=result.get("ticket_id"), reason=reason)
