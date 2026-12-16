from helpdesk import kb


def test_sections_become_numbered_chunks(tmp_path):
    (tmp_path / "noi-quy.md").write_text("# Nội quy\n\nMở đầu.\n\n## Giờ cổng\nĐóng lúc 23:00.\n\n## Khách\nĐến 21:00.\n", encoding="utf-8")
    assert [(c.id, c.title, c.text) for c in kb.load(tmp_path)] == [
        ("noi-quy#1", "Giờ cổng", "Đóng lúc 23:00."), ("noi-quy#2", "Khách", "Đến 21:00.")]
    assert kb.get("noi-quy#2", tmp_path).title == "Khách" and kb.get("noi-quy#9", tmp_path) is None


def test_an_empty_knowledge_base_is_fine(tmp_path):
    assert kb.load(tmp_path) == []
