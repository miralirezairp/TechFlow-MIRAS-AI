import json, os, time, requests
from techflow.telegram_bot import call, send_preview, publish, send_status, answer_callback, get_updates, delete_webhook

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ADMIN = str(os.environ["ADMIN_USER_ID"])
CHANNEL = os.getenv("TELEGRAM_CHANNEL_ID", "@aimiraschanneltest")

def updates(offset, timeout=30):
    return call(TOKEN, "getUpdates", {"offset": offset, "timeout": timeout,
        "allowed_updates": json.dumps(["callback_query"])})

def preview(article_id, article, image_url=None):
    return send_preview(TOKEN, ADMIN, article, image_url, article_id)

def publish_article(article, image_url=None):
    return publish(TOKEN, CHANNEL, article, image_url)
