import json
import os

from techflow.telegram_bot import (
    answer_callback, delete_webhook, get_updates, publish, send_preview, send_status,
)

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ADMIN = str(os.environ["ADMIN_USER_ID"])
CHANNEL = os.getenv("TELEGRAM_CHANNEL_ID", "@aimiraschanneltest")


def updates(offset, timeout=30):
    # Reuse the hardened long-poll implementation with bounded network retries.
    return get_updates(TOKEN, offset, timeout=timeout)


def preview(article_id, article, image_url=None):
    return send_preview(TOKEN, ADMIN, article, image_url, article_id)


def publish_article(article, image_url=None):
    return publish(TOKEN, CHANNEL, article, image_url)


__all__ = [
    "TOKEN", "ADMIN", "CHANNEL", "updates", "preview", "publish_article",
    "send_status", "answer_callback", "delete_webhook",
]
