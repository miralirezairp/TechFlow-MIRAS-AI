import json
import logging
import os
import threading
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

from .database import (
    Article, Setting, SessionLocal, import_legacy_state, init_db,
    mark_interrupted_publications,
)
from .engine import generate_for_slot
from .policy import advance_update_offset
from .telegram import ADMIN, TOKEN, updates, preview, publish_article, delete_webhook
from techflow.telegram_bot import send_status, answer_callback

log = logging.getLogger("techflow.publisher")
STOP = threading.Event()
TEHRAN = ZoneInfo("Asia/Tehran")
SCHEDULER = None

GITHUB_STATE_URL = os.getenv(
    "GITHUB_STATE_URL",
    "https://raw.githubusercontent.com/miralirezairp/TechFlow-MIRAS-AI/main/state.json",
)


def safe_notify(message):
    try:
        send_status(TOKEN, ADMIN, message)
    except Exception:
        log.exception("Could not notify administrator")


def sync_github_pending():
    """Import legacy GitHub drafts without overwriting local decisions."""
    response = requests.get(GITHUB_STATE_URL, timeout=20)
    response.raise_for_status()
    state = response.json()
    imported = 0
    with SessionLocal.begin() as session:
        for item in state.get("pending_articles", []):
            payload = item.get("article") if isinstance(item, dict) else None
            if not isinstance(payload, dict):
                continue
            source_url = payload.get("source_url")
            article_id = str(item.get("id") or "")
            if not source_url or not article_id:
                continue
            existing = session.get(Article, article_id)
            if existing is None:
                existing = session.scalar(select(Article).where(Article.source_url == source_url))
            if existing is not None:
                continue
            preview_message_id = item.get("preview_message_id")
            if item.get("preview_sent") and preview_message_id is None:
                preview_message_id = 0
            session.add(Article(
                id=article_id,
                source_url=source_url,
                payload=json.dumps(payload, ensure_ascii=False),
                image_url=item.get("image_url") or payload.get("source_image_url"),
                status="pending",
                preview_message_id=preview_message_id,
            ))
            imported += 1
        setting = session.get(Setting, "telegram_offset")
        local_offset = int(setting.value) if setting else 0
        source_offset = int(state.get("update_offset", 0) or 0)
        session.merge(Setting(key="telegram_offset", value=str(max(local_offset, source_offset))))
    if imported:
        log.info("Imported %s legacy pending draft(s) from GitHub state", imported)
    return imported


def deliver_local_previews():
    """Deliver pending drafts generated locally; failed previews remain retryable."""
    with SessionLocal() as session:
        rows = session.scalars(select(Article).where(
            Article.status == "pending",
            Article.preview_message_id.is_(None)
        )).all()
        pending = [(row.id, json.loads(row.payload or "{}"), row.image_url) for row in rows]
    for article_id, payload, image_url in pending:
        try:
            result = preview(article_id, payload, image_url)
            with SessionLocal.begin() as session:
                row = session.get(Article, article_id)
                if row and row.status == "pending" and row.preview_message_id is None:
                    row.preview_chat_id = str(result.get("chat", {}).get("id", ADMIN))
                    row.preview_message_id = result.get("message_id")
            log.info("Preview delivered for locally generated article %s", article_id)
        except Exception:
            log.exception("Could not deliver preview for article %s; it will be retried", article_id)


def run_scheduled_generation(category, retry=0):
    global SCHEDULER
    day = datetime.now(TEHRAN).date().isoformat()
    slot_key = f"generation:{day}:{category}"
    with SessionLocal() as session:
        if session.get(Setting, slot_key):
            log.info("Generation slot %s already handled; skipping duplicate run", slot_key)
            return
    try:
        article_id = generate_for_slot(category)
        with SessionLocal.begin() as session:
            session.merge(Setting(key=slot_key, value=article_id or "no_new_article"))
        if article_id:
            log.info("Groq generated article %s for %s", article_id, category)
            safe_notify(f"🗂 پیش‌نویس جدید TechFlow آماده بررسی است. حوزه: {category}")
            deliver_local_previews()
        else:
            safe_notify(f"ℹ️ در نوبت {category} خبر تازه و واجد شرایطی به صف اضافه نشد.")
    except Exception as exc:
        log.exception("Scheduled generation failed for %s (attempt %s)", category, retry + 1)
        if retry < 2 and SCHEDULER:
            run_at = datetime.now(TEHRAN) + timedelta(minutes=5)
            SCHEDULER.add_job(
                run_scheduled_generation,
                trigger="date",
                run_date=run_at,
                args=[category, retry + 1],
                id=f"retry-{slot_key}",
                replace_existing=True,
            )
            safe_notify(f"⚠️ تولید خبر در حوزه {category} خطا داد؛ تلاش مجدد در ۵ دقیقه آینده برنامه‌ریزی شد.")
        else:
            safe_notify(f"❌ تولید خبر در حوزه {category} پس از چند تلاش ناموفق بود: {str(exc)[:300]}")


def start_generation_scheduler():
    global SCHEDULER
    SCHEDULER = BackgroundScheduler(timezone=TEHRAN)
    slots = (
        (7, 0, "robotics_industry"),
        (9, 0, "aerospace"),
        (11, 0, "industrial_ai"),
    )
    for hour, minute, category in slots:
        SCHEDULER.add_job(
            run_scheduled_generation,
            CronTrigger(hour=hour, minute=minute, timezone=TEHRAN),
            args=[category],
            id=f"daily-{category}",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=3600,
            max_instances=1,
        )
    SCHEDULER.add_job(
        deliver_local_previews,
        "interval",
        seconds=60,
        id="retry-local-previews",
        replace_existing=True,
        max_instances=1,
    )
    SCHEDULER.start()
    log.info("Groq news scheduler started: 07:00 robotics, 09:00 aerospace, 11:00 industrial AI (Asia/Tehran).")


def handle_callback(callback):
    try:
        answer_callback(TOKEN, callback["id"], "در حال پردازش...")
    except Exception:
        log.exception("Callback acknowledgement failed; continuing with action")
    if str(callback.get("from", {}).get("id")) != ADMIN:
        log.warning("Ignored callback from non-admin user")
        return
    action, separator, article_id = callback.get("data", "").partition(":")
    if not separator or action not in ("approve", "reject") or not article_id:
        safe_notify("⚠️ درخواست تأیید نامعتبر بود.")
        return
    sync_github_pending()
    with SessionLocal.begin() as session:
        row = session.get(Article, article_id, with_for_update=True)
        if not row:
            missing, status, headline, payload, image = True, None, article_id, None, None
        else:
            missing = False
            status = row.status
            payload = json.loads(row.payload or "{}")
            headline = payload.get("headline", article_id)
            image = row.image_url
            if status == "pending" and action == "reject":
                row.status = "rejected"
            elif status == "pending":
                row.status = "publishing"
    if missing:
        safe_notify("⚠️ پیش‌نویس این خبر در صف پیدا نشد؛ وضعیت GitHub را بررسی کنید.")
        return
    if status != "pending":
        safe_notify(f"این خبر قبلاً تعیین‌تکلیف شده است (وضعیت: {status}).")
        return
    if action == "reject":
        safe_notify(f"❌ خبر رد شد: {headline}")
        return
    try:
        result = publish_article(payload, image)
    except requests.RequestException:
        with SessionLocal.begin() as session:
            row = session.get(Article, article_id)
            if row:
                row.status = "publish_uncertain"
        safe_notify(f"⚠️ نتیجه ارسال تلگرام نامشخص است؛ برای جلوگیری از انتشار تکراری، کانال را بررسی کنید: {headline}")
        log.exception("Uncertain Telegram delivery for %s", article_id)
        return
    except Exception as exc:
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
    safe_notify(f"✅ خبر مستقیماً توسط ربات در کانال منتشر شد: {headline}")
    log.info("Published article %s as Telegram message %s", article_id, result.get("message_id"))


def polling_loop():
    with SessionLocal() as session:
        setting = session.get(Setting, "telegram_offset")
        offset = int(setting.value) if setting else 0
    log.info("Telegram approval polling started at offset %s", offset)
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
                        log.exception("Callback processing failed for update %s; offset will not advance", update_id)
                if not processed:
                    break
                offset = advance_update_offset(offset, update_id, processed)
                with SessionLocal.begin() as session:
                    session.merge(Setting(key="telegram_offset", value=str(offset)))
        except Exception:
            log.exception("Telegram polling failed; retrying in 5 seconds")
            STOP.wait(5)


def main():
    required = ("DATABASE_URL", "TELEGRAM_BOT_TOKEN", "ADMIN_USER_ID", "GROQ_API_KEY")
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        raise RuntimeError("Missing Railway environment variables: " + ", ".join(missing))
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    init_db()
    migrated = import_legacy_state()
    interrupted = mark_interrupted_publications()
    log.info("Database ready; migrated %s legacy records; marked %s interrupted sends uncertain", migrated, interrupted)
    sync_github_pending()
    delete_webhook(TOKEN)
    start_generation_scheduler()
    deliver_local_previews()
    safe_notify("🟢 TechFlow فعال شد؛ تولید خبر با Groq و تأیید/انتشار مستقل در Railway انجام می‌شود.")
    polling_loop()


if __name__ == "__main__":
    main()
