import base64, hashlib, json, os, sys, time, re
from difflib import SequenceMatcher
from datetime import datetime, timezone, timedelta
import requests
from techflow.news_engine import select_articles, select_one_article
from techflow.telegram_bot import (
    send_preview, publish, answer_callback, get_updates,
    send_status, delete_webhook
)

REPO = os.getenv("GITHUB_REPOSITORY", "miralirezairp/TechFlow-MIRAS-AI")
BRANCH = os.getenv("GITHUB_REF_NAME", "main")
REQUIRED_ARTICLE_FIELDS = (
    "headline", "summary", "body", "why_it_matters", "source_name", "source_url"
)


def gh(method, path, payload=None):
    headers = {
        "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
        "Accept": "application/vnd.github+json"
    }
    response = requests.request(
        method,
        f"https://api.github.com/repos/{REPO}/contents/{path}",
        headers=headers,
        json=payload,
        timeout=30
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


def read_state():
    result = gh("GET", "state.json")
    if not result:
        return {
            "pending_articles": [],
            "last_published_urls": [],
            "update_offset": 0,
            "processed_callbacks": [],
            "schema_version": 2
        }

    state = json.loads(base64.b64decode(result["content"]).decode())
    state["_sha"] = result["sha"]
    state.setdefault("pending_articles", [])
    state.setdefault("last_published_urls", [])
    state.setdefault("processed_callbacks", [])
    state.setdefault("update_offset", 0)
    state.setdefault("schema_version", 2)

    old_published = state.pop("last_published_url", None)
    if old_published and old_published not in state["last_published_urls"]:
        state["last_published_urls"].append(old_published)

    # Keep valid legacy items; add explicit delivery state without discarding drafts.
    valid = []
    for item in state["pending_articles"]:
        article = item.get("article") if isinstance(item, dict) else None
        if not isinstance(article, dict):
            continue
        if not all(article.get(key) and article.get(key) != "..." for key in REQUIRED_ARTICLE_FIELDS):
            continue
        item.setdefault("status", "pending")
        item.setdefault("preview_sent", False)
        valid.append(item)
    state["pending_articles"] = valid

    legacy = state.pop("pending", None)
    if legacy and isinstance(legacy, dict):
        if not any(x.get("article", {}).get("source_url") == legacy.get("source_url")
                   for x in state["pending_articles"]):
            legacy_id = hashlib.sha1(legacy.get("source_url", "legacy").encode()).hexdigest()[:10]
            state["pending_articles"].append({
                "id": legacy_id,
                "article": legacy,
                "image_url": state.pop("pending_image_url", None) or legacy.get("source_image_url"),
                "preview_sent": False,
                "status": "pending"
            })
    return state


def write_file(path, data, message, sha=None):
    payload = {
        "message": message,
        "content": base64.b64encode(data).decode(),
        "branch": BRANCH
    }
    if sha:
        payload["sha"] = sha
    return gh("PUT", path, payload)


def save_state(state):
    # Preserve the current SHA if a GitHub write fails, allowing safe retries.
    sha = state.get("_sha")
    payload_state = {key: value for key, value in state.items() if key != "_sha"}
    result = write_file(
        "state.json",
        (json.dumps(payload_state, ensure_ascii=False, indent=2) + "\n").encode(),
        "Update TechFlow state",
        sha
    )
    state["_sha"] = result["content"]["sha"]
    return state

def notify_admin(token, admin, message):
    try:
        send_status(token, admin, message)
    except Exception as exc:
        print(f"Admin notification failed: {type(exc).__name__}: {exc}", flush=True)


def deliver_pending_previews(state, token, admin):
    """Retry previews that were saved but not successfully delivered."""
    changed = False
    for item in state["pending_articles"]:
        if item.get("preview_sent") or item.get("status") != "pending":
            continue
        try:
            result = send_preview(
                token, admin, item["article"], item.get("image_url"), item["id"]
            )
            item["preview_sent"] = True
            if isinstance(result, dict):
                item["preview_message_id"] = result.get("message_id")
            item["preview_sent_at"] = datetime.now(timezone.utc).isoformat()
            save_state(state)
            changed = True
            print(f"Preview delivered: {item['id']}", flush=True)
        except Exception as exc:
            print(f"Preview delivery still failing for {item['id']}: {exc}", flush=True)
    if changed:
        print("Pending preview delivery state saved.", flush=True)


def archive_stale_drafts(state, max_age_hours=36):
    """Move expired or undated pending drafts out of the active queue without deleting them."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=max_age_hours)
    retained, archived = [], state.setdefault("archived_articles", [])
    for item in state.get("pending_articles", []):
        if item.get("status") != "pending":
            retained.append(item)
            continue
        created = item.get("created_at")
        try:
            stamp = datetime.fromisoformat(created.replace("Z", "+00:00")) if created else None
            if stamp and stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError, AttributeError):
            stamp = None
        if stamp is None or stamp < cutoff:
            item["status"] = "archived"
            item["archive_reason"] = "missing_creation_date" if stamp is None else "expired"
            item["archived_at"] = now.isoformat()
            archived.append(item)
        else:
            retained.append(item)
    state["pending_articles"] = retained
    state["archived_articles"] = archived[-100:]
    return len(archived)


def topic_key(text):
    text = re.sub(r"https?://\S+", " ", str(text or "").lower())
    return " ".join(sorted(set(re.findall(r"[a-z0-9]+|[\u0600-\u06ff]+", text))))


def similar_topic(article, previous):
    title = topic_key(article.get("headline", ""))
    if not title:
        return False
    for other in previous:
        other_title = topic_key(other.get("headline", ""))
        if other_title and SequenceMatcher(None, title, other_title).ratio() >= 0.78:
            return True
    return False


def daily():
    required = ("GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN", "ADMIN_USER_ID", "GITHUB_TOKEN")
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise RuntimeError("Missing GitHub Actions secrets: " + ", ".join(missing))

    token = os.environ["TELEGRAM_BOT_TOKEN"]
    admin = os.environ["ADMIN_USER_ID"]
    state = read_state()

    # Expired drafts cannot block today; uncertain deliveries remain stored for reconciliation.
    archive_stale_drafts(state, int(os.getenv("TECHFLOW_DRAFT_MAX_AGE_HOURS", "36")))
    save_state(state)
    max_pending = int(os.getenv("TECHFLOW_MAX_PENDING_ARTICLES", "24"))
    active_pending = [x for x in state["pending_articles"] if x.get("status") == "pending"]
    if len(active_pending) >= max_pending:
        notify_admin(token, admin, f"⚠️ صف تأیید TechFlow پر است ({len(active_pending)} خبر). ابتدا خبرهای قبلی را تعیین تکلیف کنید.")
        print("Generation skipped: approval queue is full.", flush=True)
        return

    notify_admin(token, admin, "⏳ تولید خبر جدید TechFlow شروع شد؛ منابع در حال بررسی هستند.")

    excluded = set(state.get("last_published_urls", []))
    excluded.update(x.get("article", {}).get("source_url") for x in state["pending_articles"] + state.get("archived_articles", []))
    slot_category = os.getenv("NEWS_SLOT_CATEGORY", "").strip()
    slot_key = os.getenv("NEWS_SLOT_KEY", "").strip()
    today = datetime.now(timezone(timedelta(hours=3, minutes=30))).date().isoformat()
    completed = state.setdefault("completed_news_slots", {})
    completed = {k: v for k, v in completed.items() if k.startswith(today)}
    state["completed_news_slots"] = completed
    if slot_key and f"{today}:{slot_key}" in completed:
        print(f"Slot {slot_key} already generated today; retry is a no-op.", flush=True)
        return

    try:
        if slot_category:
            print(f"Scheduled slot: {slot_category}", flush=True)
            previous = [x.get("article", {}) for x in state["pending_articles"] + state.get("archived_articles", [])]
            previous.extend(state.get("recent_published_articles", []))
            article = None
            for selection_round in range(3):
                candidate = select_one_article(excluded, slot_category)
                if not candidate:
                    break
                if similar_topic(candidate, previous):
                    excluded.add(candidate.get("source_url"))
                    print("Duplicate topic; searching for another candidate.", flush=True)
                    continue
                article = candidate
                break
            selected = {article.get("category", slot_category): article} if article else {}
        else:
            print("Manual run: selecting one story from each priority category.", flush=True)
            selected = select_articles(excluded)
    except Exception as exc:
        print(f"News generation failed: {type(exc).__name__}: {exc}", flush=True)
        message = (
            "⚠️ سهمیه Gemini تمام شده است؛ تولید خبر انجام نشد."
            if "GEMINI_QUOTA_EXHAUSTED" in str(exc)
            else "⚠️ سرویس تولید خبر موقتاً خطا داد؛ خبر به‌عنوان «فاقد خبر مرتبط» ثبت نشد و اجرای بعدی دوباره تلاش می‌کند."
        )
        notify_admin(token, admin, message)
        raise

    if not selected:
        notify_admin(token, admin, "ℹ️ این تلاش به خبر قابل تأیید نرسید؛ تلاش جبرانی همین نوبت برنامه‌ریزی شده است.")
        return

    existing_ids = {x.get("id") for x in state["pending_articles"]}
    previous = [x.get("article", {}) for x in state["pending_articles"] + state.get("archived_articles", [])]
    previous.extend(state.get("recent_published_articles", []))
    new_items = []
    for article in selected.values():
        if not article:
            continue
        source_url = article.get("source_url")
        if not source_url:
            print("Rejected generated article without a source URL.", flush=True)
            continue
        article_id = hashlib.sha1(source_url.encode()).hexdigest()[:10]
        if article_id in existing_ids or source_url in excluded or similar_topic(article, previous):
            print(f"Duplicate topic suppressed: {article.get('headline')}", flush=True)
            continue
        new_items.append({
            "id": article_id,
            "article": article,
            "image_url": article.get("source_image_url") or None,
            "preview_sent": False,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat()
        })

    if not new_items:
        print("No unique articles to add to the approval queue.", flush=True)
        return

    state["pending_articles"].extend(new_items)
    if slot_key:
        completed[f"{today}:{slot_key}"] = new_items[0]["id"]
    save_state(state)  # Persist the draft before sending its Telegram preview.
    deliver_pending_previews(state, token, admin)
    print(f"Queued {len(new_items)} article(s).", flush=True)


def process_callback(state, cb, token, admin, channel):
    callback_id = cb["id"]
    callback_key = str(callback_id)

    if callback_key in state.get("processed_callbacks", []):
        answer_callback(token, callback_id, "این درخواست قبلاً پردازش شده است.")
        return

    # Acknowledge the Telegram spinner first. Expired acknowledgements are non-fatal.
    answer_callback(token, callback_id, "در حال بررسی درخواست...")

    if str(cb.get("from", {}).get("id")) != admin:
        print("Ignored approval callback from a non-admin user.", flush=True)
        return

    action, separator, article_id = cb.get("data", "").partition(":")
    item = next((x for x in state["pending_articles"] if x.get("id") == article_id), None)
    if not separator or action not in ("approve", "reject") or not item:
        notify_admin(token, admin, "⚠️ درخواست تأیید نامعتبر بود یا خبر دیگر در صف انتظار نیست.")
        state.setdefault("processed_callbacks", []).append(callback_key)
        return

    if action == "reject":
        state["pending_articles"] = [
            x for x in state["pending_articles"] if x.get("id") != article_id
        ]
        notify_admin(token, admin, f"خبر رد شد:\n{item['article']['headline']}")
    else:
        status = item.get("status", "pending")
        if status in ("publishing", "publish_uncertain"):
            notify_admin(
                token, admin,
                f"⚠️ وضعیت انتشار این خبر قطعی نیست و برای جلوگیری از انتشار تکراری دوباره ارسال نشد:\n{item['article']['headline']}\nکانال را بررسی کنید."
            )
        elif status == "published":
            notify_admin(token, admin, "این خبر قبلاً منتشر شده است.")
        else:
            # Claim the item durably before calling Telegram. If the runner dies mid-send,
            # the next run will require manual reconciliation rather than duplicate posting.
            item["status"] = "publishing"
            item["publish_started_at"] = datetime.now(timezone.utc).isoformat()
            save_state(state)
            try:
                result = publish(token, channel, item["article"], item.get("image_url"))
                item["status"] = "published"
                item["telegram_message_id"] = result.get("message_id") if isinstance(result, dict) else None
                item["published_at"] = datetime.now(timezone.utc).isoformat()
                url = item["article"]["source_url"]
                state.setdefault("last_published_urls", [])
                if url not in state["last_published_urls"]:
                    state["last_published_urls"].append(url)
                state["last_published_urls"] = state["last_published_urls"][-500:]
                recent = state.setdefault("recent_published_articles", [])
                recent.append({"headline": item["article"].get("headline"), "source_url": url})
                state["recent_published_articles"] = recent[-100:]
                state["pending_articles"] = [
                    x for x in state["pending_articles"] if x.get("id") != article_id
                ]
                save_state(state)
                notify_admin(token, admin, f"✅ خبر با موفقیت در کانال منتشر شد:\n{item['article']['headline']}")
                print(f"Published: {item['article']['headline']}", flush=True)
            except requests.RequestException as exc:
                # A network timeout may happen after Telegram accepted the message.
                item["status"] = "publish_uncertain"
                item["publish_error"] = str(exc)[:500]
                save_state(state)
                notify_admin(token, admin, f"⚠️ نتیجه ارسال به تلگرام نامشخص است؛ برای جلوگیری از انتشار تکراری، ارسال مجدد متوقف شد. کانال را بررسی کنید.\n{item['article']['headline']}")
            except Exception as exc:
                # Telegram API rejection is explicit: keep the item retryable.
                item["status"] = "pending"
                item["publish_error"] = str(exc)[:500]
                save_state(state)
                notify_admin(token, admin, f"❌ تلگرام انتشار را نپذیرفت؛ خبر در صف باقی ماند و قابل تلاش مجدد است.\nخطا: {str(exc)[:350]}")

    state.setdefault("processed_callbacks", []).append(callback_key)
    state["processed_callbacks"] = state["processed_callbacks"][-500:]
    save_state(state)


def poll():
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    admin = str(os.environ["ADMIN_USER_ID"])
    channel = os.getenv("TELEGRAM_CHANNEL_ID", "@aimiraschanneltest")

    delete_webhook(token)
    print("Telegram polling mode active.", flush=True)
    state = read_state()

    # Recover interrupted publishing claims conservatively; never auto-send twice.
    recovered = False
    for item in state["pending_articles"]:
        if item.get("status") == "publishing":
            item["status"] = "publish_uncertain"
            item["publish_error"] = "Runner stopped after publish claim; channel reconciliation required."
            recovered = True
            notify_admin(
                token, admin,
                f"⚠️ اجرای قبلی هنگام انتشار متوقف شده؛ برای جلوگیری از ارسال تکراری کانال را بررسی کن:\n{item['article']['headline']}"
            )
    if recovered:
        save_state(state)

    deliver_pending_previews(state, token, admin)

    offset = int(state.get("update_offset", 0))
    deadline = time.monotonic() + int(os.getenv("TECHFLOW_POLL_SECONDS", "260"))
    print("Telegram listener started.", flush=True)

    while time.monotonic() < deadline:
        try:
            updates = get_updates(token, offset, timeout=35)
        except Exception as exc:
            print(f"Temporary Telegram polling error: {type(exc).__name__}: {exc}", flush=True)
            time.sleep(3)
            continue

        for update in updates or []:
            update_id = int(update["update_id"])
            cb = update.get("callback_query")
            processed = True
            if cb:
                try:
                    process_callback(state, cb, token, admin, channel)
                except Exception as exc:
                    processed = False
                    print(f"Callback processing failed: {type(exc).__name__}: {exc}", flush=True)
                    notify_admin(token, admin, f"⚠️ پردازش درخواست تأیید با خطا روبه‌رو شد؛ درخواست در صف تلگرام نگه داشته شد تا دوباره پردازش شود.\\n{str(exc)[:300]}")

            # Never advance Telegram's offset when a callback failed internally.
            # Keeping the old offset makes Telegram redeliver the update next run.
            if not processed:
                break
            offset = max(offset, update_id + 1)
            state["update_offset"] = offset
            save_state(state)

    print("Telegram listener window finished.", flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("daily", "poll"):
        raise SystemExit("Use: python main.py daily|poll")
    daily() if sys.argv[1] == "daily" else poll()
