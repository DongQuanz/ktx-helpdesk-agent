"""Luồng rút phòng, hủy dịch vụ, đổi trả và hoàn phí có người duyệt. Chủ module: Nhật (xem TASK.md). Bản hiện tại là khung."""
from pathlib import Path

from helpdesk.contracts import Context, Decision, PendingItem, Reply

STUB = True  # xóa dòng này khi làm xong, test nghiệm thu sẽ tự bật


def start(message: str, ctx: Context) -> Reply:
    """Bắt đầu một yêu cầu hoàn phí hoặc đổi.

    need_info: thiếu thông tin. refused: không đủ điều kiện. handoff: cần nhân viên xem xét.
    pending_approval: đã dừng ở interrupt() chờ duyệt, có thread_id, CHƯA ghi gì.
    """
    return Reply(text="", status="handoff", reason="returns chưa được cài đặt")


def pending(state_dir: Path) -> list[PendingItem]:
    """Các yêu cầu đang chờ duyệt."""
    return []


def resume(thread_id: str, decision: Decision, ctx: Context) -> Reply:
    """Nhân viên duyệt hoặc từ chối. Chỉ ghi hoàn phí khi duyệt, và chỉ một lần."""
    raise NotImplementedError
