"""Nhớ khách qua nhiều phiên. Khóa là số điện thoại, mỗi fact có nguồn và ngày."""
import re

from helpdesk import store
from helpdesk.contracts import Context, Fact, Reply

FILE = "memory.json"


def recall(ctx: Context) -> list[Fact]:
    """Nạp fact của khách hiện tại vào ctx. Chưa biết số điện thoại thì không nạp gì."""
    if ctx.phone:
        ctx.facts = [Fact(**f) for f in store.read_state(ctx.state_dir, FILE, {}).get(ctx.phone, [])]
        if ctx.order_id is None:
            ctx.order_id = next((f.value for f in ctx.facts if f.key == "last_order_id"), None)
    return ctx.facts


def remember(ctx: Context, message: str, reply: Reply) -> None:
    """Rút fact bằng code, không nhờ model, để không lưu điều khách chưa từng nói."""
    if not ctx.phone or reply.status == "blocked":
        return
    found = {"last_order_id": ctx.order_id, "last_topic": reply.route, "last_ticket_id": reply.ticket_id}
    if room := re.search(r"phòng\s*([468])\b", message, re.IGNORECASE):
        found["asked_room"] = f"phòng {room.group(1)} người"
    memory = store.read_state(ctx.state_dir, FILE, {})
    facts = {f["key"]: f for f in memory.get(ctx.phone, [])}
    for key, value in found.items():
        if value and facts.get(key, {}).get("value") != value:
            facts[key] = Fact(key=key, value=value, source=f"phiên {ctx.session_id}",
                              date=ctx.today.isoformat()).model_dump()
    memory[ctx.phone] = list(facts.values())
    store.write_state(ctx.state_dir, FILE, memory)
    ctx.facts = [Fact(**f) for f in facts.values()]


def describe(facts: list[Fact]) -> str:
    return "\n".join(f"- {f.key}: {f.value} (nguồn: {f.source}, ngày {f.date})" for f in facts)
