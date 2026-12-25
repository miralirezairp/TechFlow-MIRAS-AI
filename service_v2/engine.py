import hashlib
import json
import os

from sqlalchemy import func, select

from .database import Article, SessionLocal
from techflow.news_engine import select_one_article

MAX_PENDING = int(os.getenv("TECHFLOW_MAX_PENDING_ARTICLES", "8"))


def generate_for_slot(category):
    with SessionLocal() as session:
        active = session.scalar(
            select(func.count()).select_from(Article).where(
                Article.status.in_(("pending", "publishing", "publish_uncertain"))
            )
        ) or 0
        if active >= MAX_PENDING:
            raise RuntimeError(
                f"Approval queue is full ({active}/{MAX_PENDING}); generation skipped."
            )
        excluded = set(session.scalars(select(Article.source_url)).all())

    article = select_one_article(excluded, category)
    if not article:
        return None

    url = article["source_url"]
    article_id = hashlib.sha1(url.encode()).hexdigest()[:10]
    with SessionLocal.begin() as session:
        existing = session.get(Article, article_id) or session.scalar(
            select(Article).where(Article.source_url == url)
        )
        if existing:
            return None
        session.add(Article(
            id=article_id,
            source_url=url,
            payload=json.dumps(article, ensure_ascii=False),
            image_url=article.get("source_image_url"),
            status="pending",
        ))
    return article_id
