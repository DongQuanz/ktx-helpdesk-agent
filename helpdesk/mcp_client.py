"""Gọi tool qua MCP Server chạy ở tiến trình riêng.

Phần còn lại của ứng dụng là code đồng bộ, nên mỗi kết nối có một luồng nền giữ phiên MCP.
Mỗi state_dir có một server riêng, tự tắt khi không dùng tới.
"""
import asyncio
import atexit
import json
import sys
import threading
from concurrent.futures import Future, TimeoutError as CallTimeout
from pathlib import Path

from mcp import Client, StdioServerParameters

from helpdesk import store

CALL_TIMEOUT = 20   # giây, gồm cả lúc khởi động server
IDLE_TIMEOUT = 30   # giây không có lời gọi nào thì tắt server

_lock = threading.Lock()
_connections: dict[str, "_Connection"] = {}


class _Connection:
    def __init__(self, state_dir: str):
        self.closed = False
        self._waiting = 0  # số việc đã gửi mà luồng nền chưa lấy ra, chỉ đổi khi giữ _lock
        self._state_dir = state_dir
        self._loop = asyncio.new_event_loop()
        self._queue: asyncio.Queue = asyncio.Queue()
        self._task = self._loop.create_task(self._serve())
        self._thread = threading.Thread(target=self._run, daemon=True, name="mcp-client")
        self._thread.start()

    def submit(self, item) -> None:
        """Gọi khi đang giữ _lock và kết nối chưa đóng."""
        self._waiting += 1
        self._loop.call_soon_threadsafe(self._queue.put_nowait, item)

    def abort(self) -> None:
        """Bỏ server đang treo, để lời gọi sau mở server mới. Gọi khi đang giữ _lock."""
        if not self.closed:
            self.closed = True
            self._loop.call_soon_threadsafe(self._task.cancel)

    def join(self) -> None:
        self._thread.join(timeout=5)

    def _run(self) -> None:
        error: BaseException = ConnectionError("MCP Server đã đóng")
        try:
            self._loop.run_until_complete(self._task)
        except BaseException as exc:  # server không khởi động được hoặc chết giữa chừng
            error = exc
        with _lock:
            self.closed = True
        # Trả lỗi cho các lời gọi còn chờ, không để ứng dụng đợi hết timeout.
        self._loop.run_until_complete(asyncio.sleep(0))
        while not self._queue.empty():
            if item := self._queue.get_nowait():
                item[2].set_exception(ConnectionError(type(error).__name__))
        self._loop.close()

    async def _serve(self) -> None:
        # Chỉ truyền đúng biến cần thiết: server không cần và không nhận được API key.
        parameters = StdioServerParameters(
            command=sys.executable, args=["-m", "helpdesk.mcp_server"], cwd=str(store.ROOT),
            env={"HELPDESK_STATE_DIR": self._state_dir, "PYTHONUTF8": "1"})
        async with Client(parameters) as client:
            while True:
                try:
                    item = await asyncio.wait_for(self._queue.get(), IDLE_TIMEOUT)
                except asyncio.TimeoutError:
                    with _lock:
                        if not self._waiting:
                            self.closed = True
                            return
                    continue
                with _lock:
                    self._waiting -= 1
                if item is None:
                    return
                name, arguments, future = item
                try:
                    future.set_result(_payload(await client.call_tool(name, arguments)))
                except Exception as exc:
                    future.set_exception(exc)
                    with _lock:
                        self.closed = True
                    return  # phiên có thể đã hỏng, lời gọi sau sẽ mở server mới


def _payload(result) -> dict:
    """Tool luôn trả một object JSON, nằm trong structured_content hoặc phần text đầu tiên."""
    if result.is_error:
        raise RuntimeError("MCP Server báo lỗi")
    data = result.structured_content or json.loads(result.content[0].text)
    return data["result"] if set(data) == {"result"} else data


def call(ctx, name: str, arguments: dict) -> dict:
    key, future = str(Path(ctx.state_dir).resolve()), Future()
    with _lock:
        connection = _connections.get(key)
        if connection is None or connection.closed:
            connection = _connections[key] = _Connection(key)
        connection.submit((name, {**arguments, "phone": ctx.phone, "session_id": ctx.session_id}, future))
    try:
        return future.result(timeout=CALL_TIMEOUT)
    except CallTimeout:
        with _lock:
            connection.abort()
        raise


@atexit.register
def close_all() -> None:
    with _lock:
        active = [c for c in _connections.values() if not c.closed]
        for connection in active:
            connection.submit(None)
        _connections.clear()
    for connection in active:
        connection.join()
