import json
from pathlib import Path
from service_v2.database import Base, Article, Setting, engine, SessionLocal, init_db, import_legacy_state

def test_database_schema_initializes():
    init_db()
    assert "articles" in Base.metadata.tables
    assert "settings" in Base.metadata.tables

def test_legacy_queue_import_is_idempotent(tmp_path):
    init_db()
    payload = {"update_offset": 91, "pending_articles": [
        {"id": "draft123", "status": "pending", "preview_sent": True,
         "preview_message_id": 44, "article": {
            "headline": "خبر آزمایشی", "source_url": "https://example.com/a"
         }}
    ]}
    state = tmp_path / "state.json"
    state.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    first = import_legacy_state(str(state))
    second = import_legacy_state(str(state))
    assert first == 1
    assert second == 0
    with SessionLocal() as session:
        row = session.get(Article, "draft123")
        assert row.status == "pending"
        assert row.preview_message_id == 44
        assert session.get(Setting, "telegram_offset").value == "91"
