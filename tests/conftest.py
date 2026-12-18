import pytest

from helpdesk.app import new_context


@pytest.fixture
def make_ctx(tmp_path):
    """Tạo phiên chat mới trên cùng một thư mục trạng thái tạm, như khách quay lại hôm khác."""
    return lambda llm=None, phone=None, **kwargs: _with_phone(new_context(tmp_path, llm=llm, **{"use_mcp": False, **kwargs}), phone)


def _with_phone(ctx, phone):
    ctx.phone = phone
    return ctx
