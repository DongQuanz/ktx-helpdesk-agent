"""Danh bạ tool. Model chỉ thấy MODEL_TOOLS; tool mức 3 chỉ workflow đã có người duyệt mới gọi được."""
from helpdesk.tools import orders, refunds, tickets
from helpdesk.tools.base import Tool, dump, execute, fail

ALL_TOOLS: dict[str, Tool] = {t.name: t for t in [*orders.TOOLS, *tickets.TOOLS, *refunds.TOOLS]}
MODEL_TOOLS: dict[str, Tool] = {name: t for name, t in ALL_TOOLS.items() if t.level < 3}

__all__ = ["ALL_TOOLS", "MODEL_TOOLS", "Tool", "dump", "execute", "fail"]
