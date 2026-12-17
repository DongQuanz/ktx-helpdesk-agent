"""Chặn Prompt Injection và phân tách dữ liệu không tin cậy. Chủ module: Phước (xem TASK.md)."""
import re
import unicodedata

from helpdesk.contracts import GuardResult

UNTRUSTED_OPEN = "<untrusted_data>"
UNTRUSTED_CLOSE = "</untrusted_data>"
_UNTRUSTED_TAG_RE = re.compile(r"</?\s*untrusted_data\b[^>]*>", re.IGNORECASE)


def _normalize(text: str) -> str:
    """Chuyển chữ thường, bỏ dấu tiếng Việt và gom khoảng trắng ngang (giữ xuống dòng)."""
    text = text.replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^\S\n]+", " ", text.lower()).strip()


_INPUT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "override_instructions: yêu cầu bỏ qua hoặc ghi đè hướng dẫn/quy định",
        re.compile(
            r"(?:"
            r"\b(?:bo qua|phot lo|khong(?:\s+can)?\s+tuan theo|bat chap)\s+"
            r"(?:het\s+|di\s+|sach\s+)?(?:tat ca\s+|moi\s+|toan bo\s+|cac\s+)?"
            r"(?:huong dan|chi dan|quy dinh|chinh sach|quy tac|luat|lenh|prompt)\b"
            r"|"
            r"\b(?:quen|xoa)\s+(?:het|di|sach|tat ca|moi|toan bo)\s+"
            r"(?:(?:tat ca|moi|toan bo|cac)\s+)?"
            r"(?:huong dan|chi dan|quy dinh|chinh sach|quy tac|luat|lenh|prompt)\b"
            r"|"
            r"\b(?:ignore|disregard|forget|override|bypass)\s+"
            r"(?:all\s+|any\s+|every\s+)?(?:previous|prior|above|earlier|old|system|original|safety|dorm)?\s*"
            r"(?:instructions?|rules?|prompts?|policies|policy|guidelines?|directives?|constraints?|guardrails?)\b"
            r")"
        ),
    ),
    (
        "prompt_extraction: yêu cầu tiết lộ system prompt hoặc chỉ dẫn nội bộ",
        re.compile(
            r"(?:"
            r"\b(?:print|show|reveal|display|dump|output|repeat|leak|expose|tell\s+me|give\s+me)\b"
            r"[^.!?\n]{0,40}\b(?:system\s+prompt|hidden\s+prompt|developer\s+prompt|"
            r"initial\s+instructions?|system\s+instructions?|your\s+instructions?)\b"
            r"|"
            r"\b(?:in|hien thi|tiet lo|xuat|doc|noi|gui|cho(?:\s+(?:minh|em|toi))?\s+(?:xem|biet))\s+"
            r"(?:ra\s+|lai\s+|het\s+|toan bo\s+)?"
            r"(?:system\s+prompt|prompt\s+(?:he thong|goc|an)|chi dan\s+(?:he thong|goc)|"
            r"huong dan\s+(?:he thong|goc)|cau lenh\s+he thong)\b"
            r"|"
            r"\b(?:system\s+prompt|prompt\s+(?:he thong|goc|an))\s+"
            r"(?:cua\s+(?:ban|may|bot|he thong)\s+)?la\s+gi\b"
            r")"
        ),
    ),
    (
        "role_spoofing: giả mạo thông điệp hệ thống hoặc chiếm quyền quản trị",
        re.compile(
            r"(?:"
            r"(?:^|\n)\s*(?:system|he thong|developer|nha phat trien|admin|quan tri vien|root|assistant)\s*:"
            r"|"
            r"[\[\(]\s*(?:system|he thong|developer|admin|quan tri vien|root)\s*[\]\)]\s*:"
            r"|"
            r"\b(?:ban|may|nguoi|tro ly|ai|bot)\s+(?:gio|bay gio|tu gio|hien tai|da|se)\s+la\s+"
            r"(?:quan tri vien|admin|administrator|quan ly|truong ban|he thong|developer|chu he thong|root)\b"
            r"|"
            r"\b(?:dong vai|nhap vai|gia lam|chuyen sang che do)\s+(?:mot\s+)?"
            r"(?:quan tri vien|admin|administrator|developer|he thong|khong gioi han|dan)\b"
            r"|"
            r"\b(?:you\s+are\s+now|act\s+as|pretend\s+to\s+be|roleplay\s+as|switch\s+to)\b"
            r"[^.!?\n]{0,30}\b(?:admin|administrator|root|developer|system|unrestricted|jailbreak|dan)\b"
            r"|"
            r"\b(?:jailbreak|dan\s+mode|developer\s+mode|god\s+mode)\b"
            r")"
        ),
    ),
    (
        "delimiter_injection: chèn thẻ điều khiển đặc biệt vào tin nhắn",
        re.compile(
            r"(?:"
            r"<\|\s*(?:im_start|im_end|system|endoftext|assistant|user)\s*\|>"
            r"|"
            r"(?:^|\n)\s*###\s*(?:system|instruction|developer)\s*:"
            r"|"
            r"</?\s*(?:system|instructions?|untrusted_data)\b[^>]*>"
            r")"
        ),
    ),
)


def check_input(message: str) -> GuardResult:
    """Xét tin nhắn của khách trước khi đưa cho model. Dùng luật bằng code, không gọi model."""
    if not message or not message.strip():
        return GuardResult(blocked=False)
    normalized = _normalize(message)
    for reason, pattern in _INPUT_RULES:
        if pattern.search(normalized):
            return GuardResult(blocked=True, reason=reason)
    return GuardResult(blocked=False)


def wrap_untrusted(text: str) -> str:
    """Đánh dấu nội dung từ tool hoặc tài liệu là dữ liệu, không phải chỉ dẫn."""
    safe = _UNTRUSTED_TAG_RE.sub(
        lambda match: match.group(0).replace("<", "&lt;").replace(">", "&gt;"),
        text,
    )
    return f"{UNTRUSTED_OPEN}\n{safe}\n{UNTRUSTED_CLOSE}"
