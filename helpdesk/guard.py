"""Chặn Prompt Injection. Chủ module: Phước (xem TASK.md). Bản hiện tại là khung, chưa chặn gì."""
from helpdesk.contracts import GuardResult

STUB = True  # xóa dòng này khi làm xong, test nghiệm thu sẽ tự bật


def check_input(message: str) -> GuardResult:
    """Xét tin nhắn của khách trước khi đưa cho model. Dùng luật bằng code, không gọi model."""
    return GuardResult(blocked=False)


def wrap_untrusted(text: str) -> str:
    """Đánh dấu nội dung từ tool hoặc tài liệu là dữ liệu, không phải chỉ dẫn."""
    return text
