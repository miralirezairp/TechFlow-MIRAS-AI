import json, logging, os, signal, time
from datetime import datetime
from zoneinfo import ZoneInfo
from apscheduler.schedulers.blocking import BlockingScheduler
from sqlalchemy import select
from .database import init_db, SessionLocal, Article, ProcessedUpdate
from .engine import generate_for_slot
from .telegram import TOKEN, ADMIN, updates, preview, publish_article
from techflow.telegram_bot import send_status, answer_callback

log = logging.getLogger("techflow.v2")
TZ = ZoneInfo("Asia/Tehran")
STOP = False

def send_pending_previews():
    with SessionLocal() as session:
        rows = session.scalars(select(Article).where(Article.status == "pending", Article.preview_message_id.is_(None))).all()
        pending = [(r.id, json.loads(r.payload), r.image_url) for r in rows]
    for article_id, payload, image in pending:
        try:
            msg = preview(article_id, payload, image)
            with SessionLocal.begin() as session:
                row = session.get(Article, article_id)
                if row and row.status == "pending":
                    row.preview_chat_id = str(msg.get("chat", {}).get("id", ADMIN))
                    row.preview_message_id = msg.get("message_id")
        except Exception:
            log.exception("Preview delivery failed for %s", article_id)

def generate_slot(category):
    try:
        article_id = generate_for_slot(category)
        if article_id:
            send_pending_previews()
            log.info("Queued article %s for %s", article_id, category)
        else:
            log.info("No qualified article for %s", category)
    except Exception:
        log.exception("Generation failed for %s", category)
        send_status(TOKEN, ADMIN, f"⚠️ تولید خبر در نوبت {category} با خطا روبه‌رو شد؛ صف قبلی حفظ شد.")

def handle_callback(cb):
    answer_callback(TOKEN, cb["id"], "در حال پردازش...")
    if str(cb.get("from", {}).get("id")) != ADMIN:
        return
    action, sep, article_id = cb.get("data", "").partition(":")
    if not sep or action not in ("approve", "reject"):
        return
    with SessionLocal.begin() as session:
        row = session.get(Article, article_id)
        if not row or row.status != "pending":
            return
        if action == "reject":
            row.status = "rejected"
            return
        # Durable claim before network I/O; interrupted sends become uncertain.
        row.status = "publishing"
        payload, image = json.loads(row.payload), row.image_url
    try:
        result = publish_article(payload, image)
    except Exception as exc:
        # Distinguish explicit Telegram API rejection from ambiguous network outcomes.
        uncertain = isinstance(exc, (TimeoutError,)) or "timeout" in str(exc).lower() or "connection" in str(exc).lower()
        with SessionLocal.begin() as session:
            row = session.get(Article, article_id)
            if row:
                row.status = "publish_uncertain" if uncertain else "pending"
        send_status(TOKEN, ADMIN, "⚠️ نتیجه انتشار نامشخص است؛ کانال را بررسی کن." if uncertain else f"❌ تلگرام انتشار را نپذیرفت؛ خبر در صف ماند. {str(exc)[:250]}")
        return
    with SessionLocal.begin() as session:
        row = session.get(Article, article_id)
        if row:
            row.status = "published"
            row.telegram_message_id = result.get("message_id")
    send_status(TOKEN, ADMIN, f"✅ خبر منتشر شد: {payload.get('headline','')}")

def polling_loop():
    offset = 0
    with SessionLocal() as session:
        saved = session.get(ProcessedUpdate, -1)
        setting = session.get(__import__("service_v2.database", fromlist=["Setting"]).Setting, "telegram_offset")
        if setting:
            offset = int(setting.value)
    while not STOP:
        try:
            for update in updates(offset):
                uid = int(update["update_id"])
                cb = update.get("callback_query")
                if cb:
                    try:
                        handle_callback(cb)
                    except Exception:
                        log.exception("Callback failed: %s", uid)
                offset = max(offset, uid + 1)
                with SessionLocal.begin() as session:
                    from .database import Setting
                    session.merge(Setting(key="telegram_offset", value=str(offset)))
        except Exception:
            log.exception("Telegram polling failed; retrying")
            time.sleep(4)

def main():
    global STOP
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    init_db()
    scheduler = BlockingScheduler(timezone=TZ)
    for clock, category in [("07:00", "robotics_industry"), ("09:00", "aerospace"), ("11:00", "industrial_ai")]:
        hour, minute = map(int, clock.split(":"))
        scheduler.add_job(generate_slot, "cron", hour=hour, minute=minute, args=[category],
            id=f"news-{category}", replace_existing=True, misfire_grace_time=1800, coalesce=True)
    import threading
    thread = threading.Thread(target=polling_loop, daemon=True, name="telegram-polling")
    thread.start()
    send_pending_previews()
    log.info("TechFlow v2 online; timezone=Asia/Tehran; schedules=07:00,09:00,11:00")
    scheduler.start()

if __name__ == "__main__":
    main()
