"""Luật hoàn phí. Một nơi duy nhất, RAG, luồng duyệt và eval đều gọi vào đây, không ai tự tính lại."""
from datetime import date

from pydantic import BaseModel

from helpdesk import store
from helpdesk.contracts import Action, Chunk, Context, ReasonCode
from helpdesk.tools.orders import STATUS, existing_refunds, find_order

CASE_ID = "ho-so#1"  # id trích dẫn cho thông tin lấy từ đơn của chính khách


class Quote(BaseModel):
    outcome: str           # eligible | ineligible | needs_staff
    amount_vnd: int = 0    # với đổi hàng thì luôn là 0
    rule: str              # tài liệu trong kb/ nói về luật này
    explanation: str       # một câu, nói được với khách


def money(amount: int) -> str:
    return f"{amount:,}đ".replace(",", ".")


def quote(order: dict, reason: ReasonCode, action: Action, today: date, refunded: bool = False) -> Quote:
    """Đơn này, lý do này, hôm nay thì được hoàn bao nhiêu."""
    policy, kind, fee = store.policy(), order["item"]["kind"], order["fee_vnd"]
    rule = {"room": "rut-phong", "service": "dich-vu-theo-ky", "goods": "do-dung", "issued": "do-dung"}[kind]
    start = date.fromisoformat(order["start_date"])
    days = (today - start).days

    def no(text):
        return Quote(outcome="ineligible", rule=rule, explanation=text)

    def staff(text):
        return Quote(outcome="needs_staff", rule=rule, explanation=text)

    def yes(amount, text):
        return Quote(outcome="eligible", amount_vnd=0 if action == "exchange" else amount, rule=rule, explanation=text)

    if refunded:
        return no("Đơn này đã được xử lý hoàn phí hoặc đổi trước đó.")
    if order["status"] == "cancelled":
        return no("Đơn này đã hủy.")
    if reason == "hardship":
        return staff("Lý do sức khỏe hoặc gia đình do nhân viên xem xét riêng.")
    if reason == "duplicate_payment":
        rule, extra = "thanh-toan", order["paid_vnd"] - fee
        if action == "exchange":
            return no("Đóng trùng phí thì được hoàn tiền, không áp dụng đổi.")
        return yes(extra, f"Đã đóng thừa {money(extra)}, hoàn đủ phần thừa.") if extra > 0 else no("Hệ thống không ghi nhận khoản đóng trùng.")

    if kind in ("room", "service"):
        if reason != "withdraw" or action == "exchange":
            return staff("Đổi phòng, đổi dịch vụ hoặc báo hỏng cần nhân viên kiểm tra.")
        name = "room_withdraw" if kind == "room" else "service_cancel"
        limit, percent = policy[f"{name}_days"], policy[f"{name}_percent"]
        if order["status"] == "pending" and days >= 0:
            return staff("Đơn đã đến hẹn mà ký túc xá chưa bàn giao, cần nhân viên xử lý.")
        if days < 0:
            return yes(fee, f"Chưa đến ngày bắt đầu {start:%d/%m/%Y}, hoàn 100%: {money(fee)}.")
        if days <= limit:
            amount = fee * percent // 100
            return yes(amount, f"Đã bắt đầu {days} ngày, trong hạn {limit} ngày, hoàn {percent}%: {money(amount)}.")
        return no(f"Đã bắt đầu {days} ngày, quá hạn {limit} ngày nên không được hoàn phí.")

    if order["status"] == "pending":
        return staff("Đồ dùng hoặc thẻ chưa giao, cần nhân viên kiểm tra.")
    if kind == "issued" and reason != "defective":
        return no("Thẻ từ đã cấp thì không hoàn phí, trừ khi thẻ bị lỗi.")
    limit = policy["goods_defect_days" if reason == "defective" else "goods_return_days"]
    if days > limit:
        return no(f"Đã nhận {days} ngày, quá hạn {limit} ngày.")
    return yes(fee, f"Đã nhận {days} ngày, trong hạn {limit} ngày." + ("" if action == "exchange" else f" Hoàn {money(fee)}."))


def case_chunk(ctx: Context) -> Chunk | None:
    """Trường hợp cụ thể của khách, dưới dạng một nguồn trích dẫn được. Chưa xác minh chủ đơn thì trả None."""
    order = find_order(ctx.order_id, ctx.phone) if ctx.order_id else None
    if order is None:
        return None
    result = quote(order, "withdraw", "refund", ctx.today, bool(existing_refunds(ctx, order["order_id"])))
    item = order["item"]
    return Chunk(id=CASE_ID, title=f"Đơn {order['order_id']} của khách", text=(
        f"{item['name']}, {item['option']}. Trạng thái: {STATUS[order['status']]}. "
        f"Phí {money(order['fee_vnd'])}. Ngày bắt đầu hoặc nhận hàng: {order['start_date']}. Hôm nay: {ctx.today}. "
        f"Nếu khách tự ý rút, hủy hoặc trả hôm nay: {result.explanation}"))
