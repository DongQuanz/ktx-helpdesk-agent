"""Model giả trả lời theo kịch bản, để test chạy không cần mạng và API key."""
import json
from types import SimpleNamespace


def say(content):
    return SimpleNamespace(content=content, tool_calls=None)


def call(name, arguments, call_id="c1"):
    if not isinstance(arguments, str):
        arguments = json.dumps(arguments)
    function = SimpleNamespace(name=name, arguments=arguments)
    return SimpleNamespace(content=None, tool_calls=[SimpleNamespace(id=call_id, function=function)])


class ScriptedLLM:
    """Trả lần lượt từng reply; hết kịch bản thì lặp lại reply cuối."""

    def __init__(self, *replies):
        self.replies = replies
        self.requests = []

    def __call__(self, messages, tools=None, json_schema=None):
        self.requests.append(list(messages))
        return self.replies[min(len(self.requests), len(self.replies)) - 1]


def say_json(**fields):
    """Reply dạng JSON, dùng cho các lời gọi có json_schema."""
    return say(json.dumps(fields, ensure_ascii=False))


def intent(name, order_id=None, phone=None):
    return say_json(intent=name, order_id=order_id, phone=phone)
