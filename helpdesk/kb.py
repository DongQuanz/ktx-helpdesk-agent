"""Đọc kho tài liệu kb/ thành chunk có id. Mỗi mục '## ' là một chunk, đánh số từ 1 trong từng file."""
import re
from pathlib import Path

from helpdesk import store
from helpdesk.contracts import Chunk


def load(folder: Path = store.ROOT / "kb") -> list[Chunk]:
    chunks = []
    for path in sorted(Path(folder).glob("*.md")):
        sections = re.split(r"^## ", path.read_text(encoding="utf-8"), flags=re.MULTILINE)[1:]
        for number, section in enumerate(sections, 1):
            title, _, text = section.partition("\n")
            chunks.append(Chunk(id=f"{path.stem}#{number}", title=title.strip(), text=text.strip()))
    return chunks


def get(chunk_id: str, folder: Path = store.ROOT / "kb") -> Chunk | None:
    return next((c for c in load(folder) if c.id == chunk_id), None)
