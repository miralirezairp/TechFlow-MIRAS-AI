import json
import logging
import os
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from apscheduler.schedulers.blocking import BlockingScheduler
from sqlalchemy import select

from .database import (
    Article, Setting, SessionLocal, import_legacy_state, init_db,
    mark_interrupted_publications,
)
from .engine import generate_for_slot
from .policy import advance_update_offset
from .telegram import ADMIN, TOKEN, updates, preview, publish_article, delete_webhook
from techflow.telegram_bot import send_status, answer_callback

log = logging.getLogger("techflow.v2")
TZ = ZoneInfo("Asia/Tehran")
STOP = threading.Event()


def safe_notify(message):
    try:
        send_status(TOKEN, ADMIN, message)
    except Exception:
        log.exception("Could not notify administrator")


def send_pending_previews():
    with SessionLocal() as session:
        rows = session.scalars(
            select(Article).where(
                Article.status == "pending",
                Article.preview_message_id.is_(None),
            ).order_by(Article.created_at)
        ).all()
        pending = [(row.id, json.loads(row.payload), row.image_url) for row in rows]

    for article_id, payload, image in pending:
        try:
            msg = preview(article_id, payload, image)
            with SessionLocal.begin() as session:
                row = session.get(Article, article_id)
                if row and row.status == "pending" and row.preview_message_id is None:
                    row.preview_chat_id = str(msg.get("chat", {}).get("id", ADMIN))
                    row.preview_message_id = msg.get("message_id")
        except Exception:
            log.exception("Preview delivery failed for %s; draft remains queued", article_id)


def generate_slot(category):
    try:
        article_id = generate_for_slot(category)
        if article_id:
            send_pending_previews()
            log.info("Queued article %s for %s", article_id, category)
        else:
            log.info("No qualified article for %s; existing queue preserved", category)
    except Exception:
        log.exception("Generation failed for %s", category)
        safe_notify(f"⚠️ تولید خبر در نوبت {category} با خطا روبه‌رو شد؛ صف قبلی حفظ شد.")


def handle_callback(callback):
    try:
        answer_callback(TOKEN, callback["id"], "در حال پردازش...")
    except Exception:
        # A failed UI acknowledgement must not discard the actual decision.
        log.exception("Callback acknowledgement failed; continuing with action")

    if str(callback.get("from", {}).get("id")) != ADMIN:
        log.warning("Ignored callback from non-admin user")
        return

    action, separator, article_id = callback.get("data", "").partition(":")
    if not separator or action not in ("approve", "reject") or not article_id:
        return

    with SessionLocal.begin() as session:
        row = session.get(Article, article_id, with_for_update=True)
        if not row or row.status != "pending":
            log.info("Ignoring duplicate or stale action for article %s", article_id)
            return
        if action == "reject":
            row.status = "rejected"
            headline = json.loads(row.payload).get("headline", article_id)
            rejected = True
            payload = None
            image = None
        else:
            row.status = "publishing"
            payload = json.loads(row.payload)
            image = row.image_url
            headline = payload.get("headline", article_id)
            rejected = False

    if rejected:
        safe_notify(f"❌ خبر رد شد: {headline}")
        return

    try:
        result = publish_article(payload, image)
    except requests.RequestException as exc:
        # The request may have reached Telegram even if the response was lost.
        with SessionLocal.begin() as session:
            row = session.get(Article, article_id)
            if row:
                row.status = "publish_uncertain"
        safe_notify(f"⚠️ نتیجه ارسال نامشخص است؛ برای جلوگیری از انتشار تکراری، ارسال مجدد متوقف شد. کانال را بررسی کنید: {headline}")
        log.exception("Uncertain Telegram delivery for %s", article_id)
        return
    except Exception as exc:
        # Telegram's explicit API rejection is retryable after the cause is fixed.
        with SessionLocal.begin() as session:
            row = session.get(Article, article_id)
            if row:
                row.status = "pending"
        safe_notify(f"❌ تلگرام انتشار را نپذیرفت؛ خبر در صف باقی ماند: {headline}\n{str(exc)[:250]}")
        log.exception("Telegram rejected publication for %s", article_id)
        return

    with SessionLocal.begin() as session:
        row = session.get(Article, article_id)
        if row:
            row.status = "published"
            row.telegram_message_id = result.get("message_id")
    safe_notify(f"✅ خبر با موفقیت منتشر شد: {headline}")


def polling_loop():
    with SessionLocal() as session:
        setting = session.get(Setting, "telegram_offset")
        offset = int(setting.value) if setting else 0

    while not STOP.is_set():
        try:
            batch = updates(offset)
            for update in batch:
                update_id = int(update["update_id"])
                callback = update.get("callback_query")
                processed = True
                if callback:
                    try:
                        handle_callback(callback)
                    except Exception:
                        processed = False
                        log.exception(
                            "Callback processing failed for update %s; offset will not advance",
                            update_id,
                        )

                # Persist the offset only after the callback's DB/action path completed.
                # Otherwise Telegram must redeliver the update on the next poll.
                if not processed:
                    break
                offset = advance_update_offset(offset, update_id, processed)
                with SessionLocal.begin() as session:
                    session.merge(Setting(key="telegram_offset", value=str(offset)))
        except Exception:
            log.exception("Telegram polling failed; retrying in 5 seconds")
            STOP.wait(5)


def main():
    required = ("DATABASE_URL", "TELEGRAM_BOT_TOKEN", "ADMIN_USER_ID", "GEMINI_API_KEY")
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        raise RuntimeError("Missing Railway environment variables: " + ", ".join(missing))

    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    init_db()

    imported = import_legacy_state()
    interrupted = mark_interrupted_publications()
    log.info("Database ready; migrated %s legacy records; marked %s interrupted sends uncertain", imported, interrupted)

    try:
        delete_webhook(TOKEN)
    except Exception:
        log.exception("Could not clear Telegram webhook; polling will continue")

    if imported:
        safe_notify(f"♻️ مهاجرت نسخه جدید انجام شد؛ {imported} رکورد قدیمی به دیتابیس منتقل شد.")

    scheduler = BlockingScheduler(timezone=TZ)
    for clock, category in (
        ("07:00", "robotics_industry"),
        ("09:00", "aerospace"),
        ("11:00", "industrial_ai"),
    ):
        hour, minute = map(int, clock.split(":"))
        scheduler.add_job(
            generate_slot,
            "cron",
            hour=hour,
            minute=minute,
            args=[category],
            id=f"news-{category}",
            replace_existing=True,
            misfire_grace_time=1800,
            coalesce=True,
            max_instances=1,
        )

    polling = threading.Thread(target=polling_loop, daemon=True, name="telegram-polling")
    polling.start()
    send_pending_previews()
    log.info("TechFlow v2 online; timezone=Asia/Tehran; schedules=07:00,09:00,11:00")
    scheduler.start()


if __name__ == "__main__":
    main()
