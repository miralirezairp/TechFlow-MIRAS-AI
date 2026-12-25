import json
import logging
import os
import threading
import time

import requests
from sqlalchemy import select

from .database import (
    Article, Setting, SessionLocal, import_legacy_state, init_db,
    mark_interrupted_publications,
)
from .policy import advance_update_offset
from .telegram import ADMIN, CHANNEL, TOKEN, updates, publish_article, delete_webhook
from techflow.telegram_bot import send_status, answer_callback

log = logging.getLogger("techflow.publisher")
STOP = threading.Event()

# GitHub remains the news-generation system of record. This service only
# imports its pending drafts, receives Telegram decisions, and publishes.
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
    """Import new GitHub-generated drafts without overwriting local decisions."""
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
                existing = session.scalar(
                    select(Article).where(Article.source_url == source_url)
                )
            if existing is not None:
                # A local published/rejected/uncertain decision is authoritative.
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

        # The old GitHub listener's offset is the safe cutover point. Never
        # move the Telegram offset backwards when the local DB is newer.
        setting = session.get(Setting, "telegram_offset")
        local_offset = int(setting.value) if setting else 0
        source_offset = int(state.get("update_offset", 0) or 0)
        session.merge(Setting(
            key="telegram_offset",
            value=str(max(local_offset, source_offset)),
        ))

    if imported:
        log.info("Imported %s new pending draft(s) from GitHub state", imported)
    return imported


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
        safe_notify("⚠️ درخواست تأیید نامعتبر بود.")
        return

    # A newly generated preview may have been created after the last poll.
    # Refresh the public GitHub queue before looking up its callback ID.
    sync_github_pending()

    with SessionLocal.begin() as session:
        row = session.get(Article, article_id, with_for_update=True)
        if not row:
            missing = True
            status = None
            headline = article_id
            payload = None
            image = None
        else:
            missing = False
            status = row.status
            payload = json.loads(row.payload or "{}")
            headline = payload.get("headline", article_id)
            image = row.image_url

            if status != "pending":
                pass
            elif action == "reject":
                row.status = "rejected"
            else:
                # Claim the article before the external send. A crash or
                # network ambiguity must never cause an automatic duplicate.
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
        safe_notify(
            f"⚠️ نتیجه ارسال تلگرام نامشخص است؛ برای جلوگیری از انتشار تکراری، "
            f"ارسال مجدد متوقف شد. کانال را بررسی کنید: {headline}"
        )
        log.exception("Uncertain Telegram delivery for %s", article_id)
        return
    except Exception as exc:
        # An explicit Telegram API rejection is retryable after the cause is fixed.
        with SessionLocal.begin() as session:
            row = session.get(Article, article_id)
            if row:
                row.status = "pending"
        safe_notify(
            f"❌ تلگرام انتشار را نپذیرفت؛ خبر در صف باقی ماند: {headline}\n"
            f"{str(exc)[:250]}"
        )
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
                        log.exception(
                            "Callback processing failed for update %s; offset will not advance",
                            update_id,
                        )

                if not processed:
                    break

                offset = advance_update_offset(offset, update_id, processed)
                with SessionLocal.begin() as session:
                    session.merge(Setting(key="telegram_offset", value=str(offset)))
        except Exception:
            log.exception("Telegram polling failed; retrying in 5 seconds")
            STOP.wait(5)


def main():
    required = ("DATABASE_URL", "TELEGRAM_BOT_TOKEN", "ADMIN_USER_ID")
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
    log.info(
        "Database ready; migrated %s legacy records; marked %s interrupted sends uncertain",
        migrated, interrupted,
    )

    # Synchronize pending drafts and the previous listener's offset before
    # taking ownership of Telegram getUpdates.
    sync_github_pending()

    # Telegram allows either webhook or getUpdates polling, not both.
    delete_webhook(TOKEN)
    safe_notify("🟢 سرویس مستقل تأیید و انتشار TechFlow فعال شد.")

    polling_loop()


if __name__ == "__main__":
    main()
