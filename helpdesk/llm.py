"""Lớp mỏng gọi model qua API tương thích OpenAI. Cấu hình đọc từ biến môi trường hoặc .env."""
import os
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class LLMError(RuntimeError):
    """Lỗi vận hành đã bỏ thông tin nhạy cảm, có thể đưa vào báo cáo."""


def _load_env(path: Path = ENV_FILE) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def chat(messages: list[dict], tools: list[dict] | None = None, json_schema: dict | None = None):
    """Gọi model một lượt và trả về message của nó (có .content và .tool_calls)."""
    from openai import APIError, OpenAI

    _load_env()
    missing = [k for k in ("LLM_BASE_URL", "FITAI_API_KEY") if not os.environ.get(k)]
    if missing:
        raise LLMError(f"Thiếu cấu hình {', '.join(missing)}: xem .env.example")

    params = {"model": os.environ.get("LLM_MODEL") or "Qwen-27B", "messages": messages,
              "temperature": 0, "max_tokens": 1000}
    if tools:
        params["tools"] = tools
    if json_schema:
        params["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "output", "schema": json_schema, "strict": True},
        }
    try:
        # Tắt retry ngầm: mỗi lượt harness đếm tương ứng một request HTTP.
        with OpenAI(base_url=os.environ["LLM_BASE_URL"], api_key=os.environ["FITAI_API_KEY"],
                    timeout=60, max_retries=0) as client:
            response = client.chat.completions.create(**params)
    except APIError as exc:
        status = getattr(exc, "status_code", None)
        hints = {401: "Kiểm tra API key.", 403: "Kiểm tra quyền truy cập model.",
                 429: "Thử lại sau hoặc kiểm tra hạn mức."}
        code = f"HTTP {status}" if status else "kết nối hoặc timeout"
        # Không đưa exception gốc, response body, URL hoặc header vào log công khai.
        raise LLMError(f"Lỗi API ({code}). {hints.get(status, 'Thử lại sau hoặc kiểm tra cấu hình endpoint.')}") from None
    if not response.choices:
        raise LLMError("API không trả về lựa chọn trả lời.")
    return response.choices[0].message
