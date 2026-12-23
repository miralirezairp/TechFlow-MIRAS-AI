import hashlib, json, os
from datetime import datetime, timezone
from sqlalchemy import select
from .database import SessionLocal, Article
from techflow.news_engine import select_one_article

SLOTS = [
    ("07:00", "robotics_industry"),
    ("09:00", "aerospace"),
    ("11:00", "industrial_ai"),
]

def generate_for_slot(category):
    with SessionLocal() as session:
        excluded = set(session.scalars(select(Article.source_url)).all())
    article = select_one_article(excluded, category)
    if not article:
        return None
    url = article["source_url"]
    article_id = hashlib.sha1(url.encode()).hexdigest()[:10]
    with SessionLocal.begin() as session:
        if session.get(Article, article_id) or session.scalar(select(Article).where(Article.source_url == url)):
            return None
        session.add(Article(id=article_id, source_url=url, payload=json.dumps(article, ensure_ascii=False),
            image_url=article.get("source_image_url"), status="pending"))
    return article_id
