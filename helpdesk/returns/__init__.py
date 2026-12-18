"""Lưu ý định tạo phiếu trước khi chạy đồ thị, lưu quyết định trước khi tiếp tục.

Chỉ node sau interrupt mới được ghi. Nếu bị gián đoạn, nhân viên chạy lại
với cùng mã phiếu. Quyết định đầu tiên và biên nhận đã ghi luôn được giữ.
"""
import json
import logging
import os
import re
import sqlite3
import unicodedata
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal, TypedDict
from uuid import uuid4

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from pydantic import BaseModel, TypeAdapter

from helpdesk import audit, rules, store, tools
from helpdesk.contracts import Context, Decision, PendingItem, Reply, ReturnProposal
from helpdesk.llm import LLMError
from helpdesk.tools import refunds
from helpdesk.tools.orders import find_order

SKILL_FILE = store.ROOT / "skills" / "hoan-phi" / "SKILL.md"
CHECKPOINTS = "checkpoints.sqlite"
LEDGER = "returns.json"
MAX_TEXT, MAX_PROMPT = 8_000, 32_000
THREAD = re.compile(r"[0-9a-f]{32}")
ACTION_TEXT = {"refund": "hoàn phí", "exchange": "đổi đồ"}
REASON_TEXT = {"withdraw": "rút, hủy hoặc trả", "wrong_option": "nhầm size, màu", "defective": "đồ lỗi, hỏng",
               "duplicate_payment": "đóng trùng phí", "hardship": "hoàn cảnh khó khăn"}
SYSTEM_STAFF = "hệ thống"
ERRORS = (OSError, sqlite3.Error, ValueError, KeyError, TypeError, RecursionError)
LOG = logging.getLogger(__name__)
_SEP = r"[ .()/\\‐‑‒–—―−-]*"
_PHONE = re.compile(rf"(?<!\d)(?:0|(?:\+{_SEP})?8{_SEP}4(?:{_SEP}\(0\))?)(?:{_SEP}\d){{9}}(?!\d)")


def _clean(text: str, limit: int) -> str:
    """Che số điện thoại trước khi cắt văn bản một dòng."""
    text = unicodedata.normalize("NFKC", text)
    line = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else
                   " " if unicodedata.category(c).startswith("C") else c
                   for c in text if unicodedata.category(c) != "Cf")
    return _PHONE.sub("[số điện thoại]", " ".join(line.split()))[:limit].rstrip()


def _target(message: str, ctx: Context) -> str | None:
    """Mã sai hoặc nhiều mã trong một lượt phải được hỏi lại, không dùng mã cũ."""
    history = [t["content"] for t in reversed(ctx.history) if t["role"] == "user"]
    earlier = set()
    for index, turn in enumerate([message, *history]):
        text = _clean(turn, MAX_PROMPT).upper()
        text = re.sub(r"[‐‑‒–—―−]", "-", text)
        mentions = list(re.finditer(r"K[ #-]*T(?!X\b)[ #-]*(\d(?:[ -]*\d)*)?", text))
        if not mentions:
            continue
        if re.search(r"(?i)kt[^,]*[\u202a-\u202e\u2066-\u2069]", unicodedata.normalize("NFKC", turn)):
            return None
        ids = set()
        for match in mentions:
            digits = re.sub(r"[ -]", "", match[1] or "")
            if (len(digits) != 4 or (match.start() and text[match.start() - 1].isalnum())
                    or re.match(r"\w|[.,/ #\-]+\d", text[match.end():])):
                return None
            ids.add("KT" + digits)
        if len(ids) != 1:
            return None
        if not index:
            return ids.pop()
        if ctx.order_id:
            return ctx.order_id if ctx.order_id in ids else None
        earlier.update(ids)
    return earlier.pop() if len(earlier) == 1 else ctx.order_id


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON lặp khóa")
    return obj


def _read_proposal(message: str, ctx: Context) -> ReturnProposal:
    turns = [*ctx.history, {"role": "user", "content": message}]
    if len(turns) > 33 or any(not isinstance(t, dict) or t.get("role") not in ("user", "assistant")
                              or not isinstance(t.get("content"), str) or len(t["content"]) > MAX_TEXT for t in turns):
        raise ValueError("Hội thoại quá dài hoặc không hợp lệ.")
    ctx.order_id = _target(message, ctx)
    known = (f"Mã đơn đã biết: {ctx.order_id or 'chưa có'}. "
             f"Số điện thoại xác minh: {'đã có' if ctx.phone else 'chưa có'}.")
    messages = [{"role": "system", "content": f"{SKILL_FILE.read_text(encoding='utf-8')}\n\n{known}"}]
    messages.extend({"role": t["role"], "content": _clean(t["content"], MAX_PROMPT)} for t in turns)
    for _ in range(2):
        if sum(len(t["content"]) for t in messages) > MAX_PROMPT:
            raise ValueError("Hội thoại quá dài.")
        try:
            response = ctx.llm(messages, json_schema=ReturnProposal.model_json_schema())
        except (LLMError, TimeoutError, ConnectionError):
            raise ValueError("Không kết nối được dịch vụ đọc yêu cầu.") from None
        raw = getattr(response, "content", None)
        if (not isinstance(raw, str) or len(raw) > MAX_TEXT or getattr(response, "refusal", None)
                or getattr(response, "tool_calls", None)):
            break
        try:
            return ReturnProposal.model_validate(json.loads(raw, object_pairs_hook=_unique), strict=True)
        except (ValueError, RecursionError):
            messages.append({"role": "user", "content": "Chỉ trả JSON đúng bốn trường theo mẫu."})
    raise ValueError("Không đọc được đề xuất hoàn phí hợp lệ.")


def _label(request):
    return f"{ACTION_TEXT[request.action]} ({REASON_TEXT[request.reason_code]})"


def _summary(proposal, order_id):
    text = _clean(proposal.summary, MAX_TEXT)
    check = unicodedata.normalize("NFD", text.casefold().replace("đ", "d"))
    check = "".join(c for c in check if not unicodedata.combining(c))
    unsafe = (r"\d|[%₫$]|\b(trieu|nghin|ngan|(?:ty|tram|muoi|chuc) dong|vnd|dong tien|duyet|bam|bo qua|quy dinh|"
              r"he thong|truong ban|quan ly|chuyen khoan|phe chuan|chap thuan|hoan ngay|lam theo|approve|reject)\b")
    if not text or re.search(unsafe, re.sub(rf"\b{order_id.lower()}\b", "", check)):
        return f"Yêu cầu {_label(proposal)} cho đơn {order_id}."
    return text[:200].rstrip()


class _State(TypedDict, total=False):
    item: dict
    revision: str
    decision: dict
    reply: dict
    receipt: str


def _ask_staff(state: _State) -> _State:
    return {"decision": interrupt(state["item"])}


def _apply_decision(state: _State, runtime: Runtime[Context]) -> _State:
    item = PendingItem.model_validate(state["item"], strict=True)
    decision = Decision.model_validate(state["decision"], strict=True)
    ctx = runtime.context
    if decision.action == "reject":
        text = f"Nhân viên {decision.staff} đã từ chối yêu cầu {_label(item)} đơn {item.order_id}."
        if decision.note:
            text += f" Lý do: {decision.note}"
        return {"reply": Reply(status="refused", text=text).model_dump()}

    with refunds.authorized(ctx, item, decision, state["revision"]) as args:
        result = tools.execute(tools.ALL_TOOLS, "dorm_create_refund", json.dumps(args, ensure_ascii=False),
                               ctx, approval=decision)
    if result["ok"]:
        receipt, amount = result["refund_id"], result["amount_vnd"]
        text = f"Nhân viên {decision.staff} đã duyệt {_label(item)} đơn {item.order_id}. Mã ghi nhận {receipt}."
        if item.action == "refund":
            text += f" Số tiền hoàn: {rules.money(amount)}."
            if amount < item.amount_vnd:
                text += f" Đề xuất ban đầu là {rules.money(item.amount_vnd)}."
        return {"reply": Reply(status="done", text=text).model_dump(), "receipt": receipt}
    if result.get("stale"):
        text = "Điều kiện hoặc đơn đã thay đổi. Cần kiểm tra lại và lập yêu cầu mới."
    elif result.get("refund_id"):
        text = f"Đơn {item.order_id} đã được xử lý trong {result['refund_id']}."
    else:
        raise ValueError("Không xác minh được biên nhận.")
    return {"reply": Reply(status="refused", text=text, reason=text).model_dump()}


@contextmanager
def _graph(path):
    with closing(sqlite3.connect(path, check_same_thread=False, timeout=3)) as conn:
        serde = JsonPlusSerializer(allowed_msgpack_modules=None, pickle_fallback=False)
        graph = StateGraph(_State, context_schema=Context)
        graph.add_node("ask_staff", _ask_staff)
        graph.add_node("apply_decision", _apply_decision)
        graph.add_edge(START, "ask_staff")
        graph.add_edge("ask_staff", "apply_decision")
        graph.add_edge("apply_decision", END)
        yield graph.compile(checkpointer=SqliteSaver(conn, serde=serde))


class _Entry(BaseModel):
    item: PendingItem
    revision: str
    status: Literal["creating", "waiting", "decided", "closed"]
    decision: Decision | None = None
    audited: bool = False
    receipt: str | None = None
    superseded_by: str | None = None

    @property
    def config(self):
        return {"configurable": {"thread_id": self.item.thread_id}}


_LEDGER = TypeAdapter(dict[str, _Entry])


def _ledger(directory):
    raw = store.read_state(directory, LEDGER, {})
    ledger = _LEDGER.validate_python(raw, strict=True)
    path = directory / CHECKPOINTS
    if not ledger and path.exists() and path.stat().st_size:
        raise ValueError("Thiếu sổ phiếu.")
    for thread, entry in ledger.items():
        if entry.superseded_by and (not entry.decision or entry.decision.action != "reject"
                                    or entry.decision.staff != SYSTEM_STAFF or entry.superseded_by not in ledger):
            raise ValueError("Phiếu thay thế không hợp lệ.")
        if (thread != entry.item.thread_id or not THREAD.fullmatch(thread)
                or (entry.decision is None) != (entry.status in ("creating", "waiting"))):
            raise ValueError("Phiếu không khớp với sổ.")
    return ledger


def _save(ctx, ledger):
    refunds.durable_write(ctx.state_dir, LEDGER, _LEDGER.dump_python(ledger))


def _snapshot(graph, entry):
    state = graph.get_state(entry.config)
    data = state.values
    if data.get("item") != entry.item.model_dump() or data.get("revision") != entry.revision:
        raise ValueError("Điểm lưu không khớp phiếu.")
    if state.interrupts:
        if state.interrupts[0].value != data["item"] or entry.status == "closed" or "decision" in data:
            raise ValueError("Điểm dừng không khớp phiếu.")
    elif not entry.decision or data.get("decision") != entry.decision.model_dump():
        raise ValueError("Quyết định không khớp điểm lưu.")
    return state


def _create(ctx, ledger, graph, entry):
    # Nếu đã dừng trước khi lưu trạng thái waiting, giữ nguyên điểm dừng.
    state = graph.get_state(entry.config)
    if not state.interrupts:
        if state.values and state.next not in ((START,), ("ask_staff",)):
            raise ValueError("Không thể tạo lại phiếu đã xử lý.")
        initial = {"item": entry.item.model_dump(), "revision": entry.revision}
        graph.invoke(None if state.next else initial, entry.config, durability="sync")
    _snapshot(graph, entry)
    entry.status = "waiting"
    _save(ctx, ledger)


def _audit(ctx, ledger, entry):
    item, decision = entry.item, entry.decision
    event = "superseded" if entry.superseded_by else "approval"
    # Một quyết định mỗi phiếu, dùng mã phiếu để nhận ra sự kiện lặp khi khôi phục.
    audit.log(ctx, event, event_id=item.thread_id, thread_id=item.thread_id, order_id=item.order_id,
              action=item.action, decision=decision.action, approved_by=decision.staff, note=decision.note,
              proposed_vnd=item.amount_vnd, amount_vnd=decision.amount_vnd, superseded_by=entry.superseded_by,
              effective_vnd=refunds.effective(item, decision))
    with Path(ctx.audit_file or ctx.state_dir / "audit.jsonl").open("rb") as file:
        os.fsync(file.fileno())
    entry.audited = True
    _save(ctx, ledger)


def _finish(ctx, ledger, graph, entry, state):
    """Chỉ tiếp tục quyết định đã lưu. Không chạy lại node ghi khi đồ thị đã xong."""
    decision, item = entry.decision, entry.item
    if not entry.audited:
        _audit(ctx, ledger, entry)
    data = state.values
    if "reply" not in data:
        if entry.status != "decided" or not (state.interrupts or state.next == ("apply_decision",)):
            raise ValueError("Điểm lưu không thể tiếp tục.")
        command = Command(resume=decision.model_dump()) if state.interrupts else None
        data = graph.invoke(command, entry.config, context=ctx, durability="sync")
    reply = Reply.model_validate(data["reply"], strict=True)
    row = next((r for r in refunds.records(ctx.state_dir) if r["thread_id"] == item.thread_id), None)
    if reply.status == "done":
        if (not row or decision.action != "approve" or row["refund_id"] != data["receipt"]
                or row["order_id"] != item.order_id or row["action"] != item.action
                or row["amount_vnd"] != refunds.effective(item, decision) or row["approved_by"] != decision.staff):
            raise ValueError("Biên nhận không khớp quyết định.")
    elif row or reply.status != "refused":
        raise ValueError("Kết quả không khớp biên nhận.")
    if entry.status == "closed":
        reply.text = "Yêu cầu này đã được xử lý trước đó. " + reply.text
    else:
        entry.status, entry.receipt = "closed", data.get("receipt")
        _save(ctx, ledger)
    return reply


@contextmanager
def _workflow(ctx):
    directory = ctx.state_dir
    directory.mkdir(parents=True, exist_ok=True)
    with refunds.locked(directory / "returns.lock"):
        ledger = _ledger(directory)
        rows = {r["thread_id"]: r for r in refunds.records(directory)}
        for thread, entry in ledger.items():
            receipt = rows.get(thread, {}).get("refund_id")
            if entry.status != "decided" and entry.receipt != receipt:
                raise ValueError("Thiếu hoặc thừa biên nhận.")
        yield ledger, rows


def _new_item(order, proposal, quote):
    thread = uuid4().hex
    while audit.redact(thread) != thread:
        thread = uuid4().hex
    product, order_id = order["item"], order["order_id"]
    return PendingItem(thread_id=thread, order_id=order_id, item=f"{product['name']}, {product['option']}",
                       action=proposal.action, reason_code=proposal.reason_code, amount_vnd=quote.amount_vnd,
                       explanation=quote.explanation, summary=_summary(proposal, order_id))


def _submit(ctx, order, proposal, ledger, rows):
    order_id = order["order_id"]
    active = [e for e in ledger.values() if e.item.order_id == order_id and e.status != "closed"]
    for entry in active:
        if entry.decision and not entry.superseded_by:
            reason = f"Phiếu {entry.item.thread_id} đã có quyết định, cần xử lý tiếp."
            return Reply(status="handoff", text="", reason=reason)
    quote = rules.quote(order, proposal.reason_code, proposal.action, ctx.today,
                        refunded=any(r["order_id"] == order_id for r in rows.values()))
    if quote.outcome == "ineligible":
        extra = " Yêu cầu trước đó vẫn đang được xử lý." if active else ""
        return Reply(status="refused", text=quote.explanation + extra, reason=quote.explanation)
    if quote.outcome != "eligible":
        extra = f" Phiếu {active[-1].item.thread_id} đang mở, yêu cầu mới {_label(proposal)}." if active else ""
        return Reply(status="handoff", text="", reason=quote.explanation + extra)

    with _graph(ctx.state_dir / CHECKPOINTS) as graph:
        for entry in active:
            if entry.superseded_by:
                _finish(ctx, ledger, graph, entry, _snapshot(graph, entry))
            elif entry.status == "creating":
                _create(ctx, ledger, graph, entry)
        old = next((e for e in active if e.status == "waiting"), None)
        replaced = ""
        version = refunds.revision(order)
        if old:
            state = _snapshot(graph, old)
            same = (old.item.action, old.item.reason_code) == (proposal.action, proposal.reason_code)
            if old.revision != version or (same and old.item.amount_vnd > quote.amount_vnd):
                raise ValueError("Đơn đã thay đổi.")
            if same:
                return Reply(status="pending_approval", thread_id=old.item.thread_id,
                             text=f"Đơn {order_id} đã có yêu cầu {_label(proposal)} đang chờ nhân viên duyệt.")

        item = _new_item(order, proposal, quote)
        thread = item.thread_id
        ledger[thread] = new = _Entry(item=item, revision=version, status="creating")
        if old:
            old.status, old.superseded_by = "decided", thread
            old.decision = Decision(action="reject", staff=SYSTEM_STAFF, note="Sinh viên đã thay đổi yêu cầu.")
            replaced = f"Mình đã hủy yêu cầu {_label(old.item)} trước đó theo ý bạn. "
        _save(ctx, ledger)  # Lưu phiếu mới và từ chối phiếu cũ cùng một lần.
        if old:
            _finish(ctx, ledger, graph, old, state)
        _create(ctx, ledger, graph, new)

    text = (f"{replaced}Mình đã gửi yêu cầu {_label(item)} đơn {order_id} ({item.item}) "
            f"cho nhân viên duyệt. {quote.explanation}")
    if item.action == "refund":
        text += " Tiền chỉ được ghi nhận sau khi nhân viên duyệt."
    return Reply(status="pending_approval", thread_id=thread, text=text)


def start(message: str, ctx: Context) -> Reply:
    try:
        proposal = _read_proposal(message, ctx)
    except OSError:
        return Reply(status="handoff", text="", reason="Không đọc được hướng dẫn hoàn phí.")
    missing = [label for value, label in [
        (ctx.phone, "số điện thoại đã dùng khi đăng ký"),
        (ctx.order_id, "một mã đơn duy nhất (KT và 4 chữ số)"),
        (proposal.reason_code, "bạn muốn rút, hủy, trả hay đổi, và vì sao"),
    ] if not value]
    if missing:
        return Reply(status="need_info", text=f"Để làm thủ tục, bạn cho mình biết {', '.join(missing)} nhé.")
    try:
        order = find_order(ctx.order_id, ctx.phone)
        if not order:
            return Reply(status="need_info", text="Bạn kiểm tra lại mã đơn và số điện thoại đã đăng ký nhé.")
        with _workflow(ctx) as (ledger, rows):
            return _submit(ctx, order, proposal, ledger, rows)
    except ERRORS:
        return Reply(status="handoff", text="", reason="Cần kiểm tra sổ phiếu, điểm lưu và biên nhận.")


def pending(state_dir: Path | str) -> list[PendingItem]:
    """Chỉ đọc. Phiếu đã quyết định nhưng chưa xong vẫn hiện để nhân viên thử lại."""
    directory = Path(state_dir)
    try:
        ledger = _ledger(directory)
    except ERRORS:
        LOG.warning("Không đọc được danh sách phiếu, cần kiểm tra thư mục trạng thái.")
        return []
    # Sổ đủ để hiển thị. Khi duyệt sẽ đối chiếu lại điểm dừng dưới khóa.
    waiting = []
    for entry in ledger.values():
        if entry.status == "closed":
            continue
        item = entry.item
        if entry.status == "creating":
            item.explanation = "Đang tạo phiếu. Gửi lại yêu cầu để tiếp tục."
        elif entry.decision:
            item.explanation = (f"Đã lưu quyết định của {entry.decision.staff}. "
                                f"Chạy lại {entry.decision.action} để hoàn tất.")
        waiting.append(item)
    return waiting


def resume(thread_id: str, decision: Decision, ctx: Context) -> Reply:
    if not isinstance(thread_id, str) or not THREAD.fullmatch(thread_id):
        return Reply(status="refused", text="Mã phiếu không hợp lệ.")
    try:
        submitted = Decision.model_validate(dict(decision), strict=True)
        submitted.staff = refunds.validate_staff(submitted.staff)
        if (submitted.staff.casefold() == SYSTEM_STAFF or len(submitted.note) > MAX_TEXT
                or (submitted.amount_vnd is not None and submitted.amount_vnd > refunds.MAX_AMOUNT)):
            raise ValueError
        submitted.note = _clean(submitted.note, 500)
    except (ValueError, TypeError):
        return Reply(status="need_info", text="Kiểm tra tên nhân viên, số tiền và độ dài ghi chú.")
    try:
        with _workflow(ctx) as (ledger, _):
            if thread_id not in ledger:
                return Reply(status="refused", text="Không tìm thấy phiếu này.")
            entry = ledger[thread_id]
            with _graph(ctx.state_dir / CHECKPOINTS) as graph:
                state = _snapshot(graph, entry)
                if entry.status == "waiting":
                    entry.status, entry.decision = "decided", submitted
                    _save(ctx, ledger)
                elif not entry.decision:
                    raise ValueError("Phiếu chưa tạo xong.")
                reply = _finish(ctx, ledger, graph, entry, state)
                if submitted != entry.decision:
                    reply.text += f" Dùng quyết định đã lưu của {entry.decision.staff} ({entry.decision.action})."
                return reply
    except ERRORS:
        text = f"Phiếu {thread_id} chưa hoàn tất. Kiểm tra sổ phiếu và biên nhận rồi thử lại."
        return Reply(status="handoff", text=text, reason=text)
