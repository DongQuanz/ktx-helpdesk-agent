"""Bước tự kiểm câu trả lời trước khi gửi sinh viên. Chủ module: Nhật (xem TASK.md). Bản hiện tại là khung."""
from helpdesk.contracts import Context, Reply, Review

STUB = True  # xóa dòng này khi làm xong, test nghiệm thu sẽ tự bật


def review(question: str, reply: Reply, ctx: Context) -> Review:
    """ok = False thì app không gửi câu trả lời này mà chuyển cho nhân viên."""
    return Review(ok=True)
