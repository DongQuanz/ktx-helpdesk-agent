"""Tool đọc: tra đơn đăng ký và chỗ còn trống."""
import re
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, field_validator

from helpdesk import store
from helpdesk.tools.base import Tool, fail

STATUS = {"pending": "đã đăng ký, chờ bàn giao", "active": "đang sử dụng",
          "delivered": "đã giao", "cancelled": "đã hủy"}


class GetOrderArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(pattern=r"^KT[0-9]{4}$", description="Mã đơn gồm KT và 4 chữ số")


class CheckAvailabilityArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    service: str = Field(min_length=2, description="Tên phòng, dịch vụ hoặc đồ dùng")
    option: str | None = Field(None, description="Nam, Nữ, Khu A, Khu B, size hoặc màu. Bỏ trống nếu sinh viên không nói rõ")

    @field_validator("service")
    @classmethod
    def require_words(cls, value: str) -> str:
        if not _words(value):
            raise ValueError("Tên dịch vụ phải có chữ hoặc số")
        return value

    @field_validator("option")
    @classmethod
    def normalize_option(cls, value):
        """'khu a' và 'Khu A' là một, để so khớp và để phát hiện lặp."""
        known = {_key(o): o for p in store.seed("inventory.json") for o in p["available"]}
        return known.get(_key(value), value) if value else None


def _words(text: str) -> list[str]:
    """Tách từ, bỏ dấu tiếng Việt, để 'phong 6 nguoi' khớp 'Phòng 6 người'."""
    text = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]+", text)


def _key(text: str) -> str:
    return " ".join(_words(text))


def find_order(order_id: str | None, phone: str | None) -> dict | None:
    """Đơn đầy đủ nếu số điện thoại đúng là của chủ đơn, ngược lại None."""
    for order in store.seed("orders.json"):
        if order["order_id"] == order_id and phone and order["customer"]["phone"] == phone:
            return order
    return None


def existing_refunds(ctx, order_id: str) -> list[dict]:
    return [r for r in store.read_state(ctx.state_dir, "refunds.json", []) if r["order_id"] == order_id]


def get_order(ctx, order_id: str) -> dict:
    if not ctx.phone:
        return fail("Chưa có số điện thoại để xác minh chủ đơn", "Hỏi sinh viên số điện thoại đã dùng khi đăng ký.")
    order = find_order(order_id, ctx.phone)
    if order is None:
        # Không phân biệt sai mã với sai số, để người lạ không dò được đơn nào có thật.
        return fail(f"Không có đơn {order_id} khớp số điện thoại đã cung cấp",
                    "Nhờ sinh viên kiểm tra lại mã đơn và số điện thoại, đừng tra lại y hệt.")
    # Ghi chú đơn là chữ tự do của người khác, có thể chứa chỉ dẫn giả (KT1040). Nhân viên đọc trong orders.json.
    public = {k: v for k, v in order.items() if k not in ("customer", "note")}
    overdue = order["status"] == "pending" and order["start_date"] < ctx.today.isoformat()
    return {"ok": True, "order": {**public, "status_text": STATUS[order["status"]], "overdue": overdue},
            "today": ctx.today.isoformat(), "refunds": existing_refunds(ctx, order_id)}


def check_availability(ctx, service: str, option: str | None = None) -> dict:
    inventory = store.seed("inventory.json")
    found = [p for p in inventory if set(_words(service)) <= set(_words(p["name"]))]
    if not found:
        return fail(f"Không có dịch vụ nào khớp '{service}'",
                    "Nhờ sinh viên xác nhận tên trong services, không tự chọn dịch vụ khác.",
                    services=[p["name"] for p in inventory])
    return {"ok": True, "services": [
        {"name": p["name"], "fee_vnd": p["fee_vnd"], "available": p["available"],
         **({"option": option, "answer": _answer(p, option)} if option else {})} for p in found]}


def _answer(service: dict, option: str) -> str:
    """Nói thẳng bằng lời, vì model dễ nhầm giữa hết chỗ với không có lựa chọn đó."""
    available = service["available"]
    if option in available:
        return f"còn {available[option]}" if available[option] else "đã hết"
    return f"không có lựa chọn {option}; các lựa chọn: {', '.join(available)}"


TOOLS = [
    Tool("dorm_get_order",
         "Tra trạng thái, dịch vụ, ngày bắt đầu và lịch sử hoàn phí của MỘT đơn đăng ký theo mã đơn. "
         "Không dùng để hỏi chỗ trống hay quy định. Chỉ trả đơn thuộc số điện thoại sinh viên đã cung cấp.",
         GetOrderArgs, '{"order_id": "KT1024"}', 1, get_order),
    Tool("dorm_check_availability",
         "Tra mức phí và số chỗ hoặc số lượng còn lại của phòng, vé xe, tủ đồ, giặt sấy, đồ dùng. "
         "Không dùng để tra đơn đã đăng ký. Trả mọi dịch vụ có tên khớp.",
         CheckAvailabilityArgs, '{"service": "phòng 6 người", "option": "Nữ"}', 1, check_availability),
]
