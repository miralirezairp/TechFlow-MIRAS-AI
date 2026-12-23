import os
from datetime import datetime, timezone
from sqlalchemy import create_engine, String, Text, DateTime, Integer, UniqueConstraint, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./techflow_v2.db")
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

class Base(DeclarativeBase):
    pass

class Article(Base):
    __tablename__ = "articles"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    source_url: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    image_url: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    preview_chat_id: Mapped[str | None] = mapped_column(String(64))
    preview_message_id: Mapped[int | None] = mapped_column(Integer)
    telegram_message_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

class ProcessedUpdate(Base):
    __tablename__ = "processed_updates"
    update_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)

def init_db():
    Base.metadata.create_all(engine)

def import_legacy_state(path="state.json"):
    import hashlib, json
    from pathlib import Path
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    imported = 0
    with SessionLocal.begin() as session:
        for item in raw.get("pending_articles", []):
            article = item.get("article") or {}
            url = article.get("source_url")
            if not url:
                continue
            article_id = str(item.get("id") or hashlib.sha1(url.encode()).hexdigest()[:10])
            existing = session.get(Article, article_id) or session.scalar(select(Article).where(Article.source_url == url))
            if existing:
                continue
            status = item.get("status", "pending")
            if status == "publishing":
                status = "publish_uncertain"
            session.add(Article(id=article_id, source_url=url, payload=json.dumps(article, ensure_ascii=False),
                image_url=item.get("image_url"), status=status,
                preview_message_id=(item.get("preview_message_id") if item.get("preview_sent") else None)))
            imported += 1
        session.merge(Setting(key="legacy_update_offset", value=str(raw.get("update_offset", 0))))
        session.merge(Setting(key="legacy_processed_callbacks", value=json.dumps(raw.get("processed_callbacks", []))))
    return imported
