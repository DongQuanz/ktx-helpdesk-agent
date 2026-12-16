"""Tìm quy định trong kb/. Phần trả lời có trích dẫn sẽ được bổ sung ở PR 2."""
from helpdesk.contracts import Chunk, Context, Reply
from helpdesk.rag.retrieval import retrieve

STUB = True  # xóa dòng này khi làm xong, test nghiệm thu sẽ tự bật


def search(query: str, k: int = 3) -> list[Chunk]:
    """k đoạn liên quan nhất trong kb/, đoạn khớp nhất đứng đầu."""
    return retrieve(query, k, n=6)


def check_citations(text: str, chunks: list[Chunk]) -> list[str]:
    """Danh sách lỗi trích dẫn; rỗng nghĩa là đạt. Mỗi câu phải có [doc#n] và doc#n phải nằm trong chunks."""
    return []


def answer(question: str, ctx: Context) -> Reply:
    """Trả lời chỉ từ tài liệu tìm được. Không có nguồn hoặc trích dẫn sai thì status = handoff."""
    return Reply(text="", status="handoff", reason="rag chưa được cài đặt")
