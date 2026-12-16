"""Phân loại ý định: tin nhắn của khách -> CustomerRequest mà code rẽ nhánh được."""
import re

from pydantic import ValidationError

from helpdesk.contracts import CustomerRequest

# Schema gửi qua response_format chỉ ràng buộc output, nên nghĩa của từng intent phải nằm trong prompt.
SYSTEM = """Bạn phân loại tin nhắn sinh viên gửi văn phòng Ký túc xá Đồi Mây. Trả về JSON đúng schema gồm intent, order_id, phone.

intent là một trong:
- order_status: hỏi tình trạng, ngày nhận phòng, ngày giao của một đơn đăng ký
- stock_check: hỏi còn chỗ, còn giường, còn vé, còn size, phí bao nhiêu
- return_refund: YÊU CẦU làm thủ tục rút phòng, hủy dịch vụ, đổi, trả hoặc hoàn phí
- policy_question: HỎI quy định, kể cả hỏi "nếu em rút thì được hoàn bao nhiêu" mà chưa yêu cầu làm
- complaint: khiếu nại, báo sự cố như phòng hỏng thiết bị, đơn trễ, thái độ phục vụ
- urgent: nguy hiểm cho người, như cháy, bị thương, bị đe dọa, có ý định tự hại
- other: không thuộc các loại trên

order_id có dạng KT và 4 chữ số, phone có 10 chữ số.
Chỉ trích giá trị có trong tin nhắn mới nhất, không có thì để null, không tự đoán.
Nếu tin nhắn mới nhất chỉ bổ sung thông tin cho câu trước (ví dụ chỉ gửi số điện thoại), giữ intent của câu trước."""


def _find_invented(request: CustomerRequest, message: str) -> str | None:
    """Schema chỉ kiểm tra cấu trúc, nên phải tự kiểm tra giá trị có thật sự nằm trong tin nhắn."""
    orders = {
        CustomerRequest.normalize_order_id(match.group())
        for match in re.finditer(r"(?<!\w)KT[\s#-]*[0-9]{4}(?!\w)", message, re.IGNORECASE)
    }
    phones = {
        CustomerRequest.normalize_phone(match.group())
        for match in re.finditer(
            r"(?<![\w+])(?:\+84|84|0)(?:[\s.()-]*[0-9]){9}(?![\s.()-]*[0-9])(?!\w)", message
        )
    }
    if request.order_id and request.order_id not in orders:
        return f"order_id: {request.order_id} không có trong tin nhắn"
    if request.phone and request.phone not in phones:
        return f"phone: {request.phone} không có trong tin nhắn"
    return None


def classify(message: str, llm, history: list[dict] = (), max_retries: int = 2) -> CustomerRequest:
    """Phân loại một tin nhắn; output sai thì gửi lại lỗi cho model sửa, hết lượt thì ném ValueError."""
    system = SYSTEM
    if history:
        system += "\n\nHội thoại trước đó:\n" + "\n".join(f"{m['role']}: {m['content']}" for m in history[-4:])
    messages = [{"role": "system", "content": system}, {"role": "user", "content": message}]
    error = None
    for _ in range(1 + max_retries):
        raw = llm(messages, json_schema=CustomerRequest.model_json_schema()).content or ""
        try:
            request = CustomerRequest.model_validate_json(raw)
            error = _find_invented(request, message)
        except ValidationError as exc:
            error = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'json'}: {e['msg']}" for e in exc.errors())
        if error is None:
            return request
        messages += [
            {"role": "assistant", "content": raw},
            {"role": "user", "content": f"Output chưa hợp lệ: {error}. Trả lại JSON đúng schema."},
        ]
    raise ValueError(f"Không phân loại được sau {1 + max_retries} lần: {error}")
