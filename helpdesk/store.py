"""Đọc dữ liệu mẫu trong data/ và đọc ghi trạng thái lúc chạy trong ctx.state_dir."""
import json
import os
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


@lru_cache
def _seed(name: str) -> str:
    return (DATA / name).read_text(encoding="utf-8")


def seed(name: str):
    """Dữ liệu mẫu, chỉ đọc: orders.json, inventory.json, dorm.json."""
    return json.loads(_seed(name))


def policy() -> dict:
    """Các con số chính sách. kb/ phải khớp với bảng này."""
    return seed("dorm.json")["policy"]


def read_state(state_dir: Path, name: str, default):
    path = Path(state_dir) / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_state(state_dir: Path, name: str, value) -> None:
    path = Path(state_dir) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)  # ghi dở giữa chừng không làm hỏng file cũ
