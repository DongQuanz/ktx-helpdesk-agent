"""Khung chung cho mọi tool: hợp đồng, kiểm tham số, chặn theo mức tác dụng phụ, ghi audit."""
import json
import time
from dataclasses import dataclass
from typing import Callable

from pydantic import BaseModel, ValidationError

from helpdesk import audit
from helpdesk.contracts import Context, Decision


@dataclass(frozen=True)
class Tool:
    """Tool Contract gồm tên, mô tả, tham số có kiểu và ví dụ. level là mức tác dụng phụ 0 đến 3."""
    name: str
    description: str
    args: type[BaseModel]
    example: str
    level: int
    run: Callable[..., dict]  # run(ctx, **args) -> {"ok": True, ...} hoặc fail(...)

    def schema(self) -> dict:
        text = f"{self.description} Mức tác dụng phụ: {self.level}. Ví dụ: {self.example}"
        return {"type": "function", "function": {
            "name": self.name, "description": text, "parameters": self.args.model_json_schema()}}


def fail(error: str, hint: str, **extra) -> dict:
    return {"ok": False, "error": error, "hint": hint, **extra}


def execute(tools: dict[str, Tool], name: str, arguments: str, ctx: Context,
            approval: Decision | None = None) -> dict:
    """Chạy một lời gọi tool. Mọi lỗi trở thành {"ok", "error", "hint"}, mọi lời gọi đều vào audit."""
    started = time.perf_counter()
    result = _execute(tools, name, arguments, ctx, approval)
    tool = tools.get(name)
    audit.log(ctx, "tool", tool=name, level=tool.level if tool else None,
              via="mcp" if _via_mcp(tool, ctx) else "direct", args=arguments, result=result,
              approved_by=approval.staff if approval and approval.action == "approve" else None,
              ms=round((time.perf_counter() - started) * 1000))
    return result


def _execute(tools, name, arguments, ctx, approval) -> dict:
    tool = tools.get(name)
    if tool is None:
        return fail(f"Không có tool {name}", f"Chỉ dùng: {', '.join(tools)}")
    if tool.level >= 3 and (approval is None or approval.action != "approve"):
        return fail(f"{name} cần nhân viên duyệt", "Đưa yêu cầu qua luồng đổi trả, không gọi trực tiếp.")
    try:
        args = tool.args.model_validate_json(arguments or "{}")
    except ValidationError as exc:
        details = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'json'}: {e['msg']}" for e in exc.errors())
        return fail(f"Tham số không hợp lệ: {details}", "Sửa tham số theo schema, hoặc hỏi khách nếu thiếu thông tin.")
    try:
        if _via_mcp(tool, ctx):
            from helpdesk import mcp_client  # chỉ nạp khi dùng tới
            return mcp_client.call(ctx, name, args.model_dump())
        return tool.run(ctx, **args.model_dump())
    except Exception as exc:  # tool hỏng không được làm sập cả phiên chat
        return fail(f"Tool gặp lỗi {type(exc).__name__}", "Không gọi lại. Xin lỗi khách và tạo ticket cho nhân viên.")


def _via_mcp(tool: Tool | None, ctx: Context) -> bool:
    """Tool mức 3 luôn chạy trong ứng dụng, ngay sau bước duyệt."""
    return bool(tool and ctx.use_mcp and tool.level < 3)


def dump(result: dict, limit: int = 4000) -> str:
    """Kết quả tool đưa vào context, có giới hạn độ dài."""
    text = json.dumps(result, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "... [đã cắt bớt]"
