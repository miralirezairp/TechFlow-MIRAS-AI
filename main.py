import base64, hashlib, json, os, sys, time
from datetime import datetime, timezone
import requests
from techflow.news_engine import select_articles, select_one_article
from techflow.telegram_bot import send_preview, publish, answer_callback, get_updates, send_status, delete_webhook

REPO = os.getenv("GITHUB_REPOSITORY", "miralirezairp/TechFlow-MIRAS-AI")
BRANCH = os.getenv("GITHUB_REF_NAME", "main")

def gh(method, path, payload=None):
    headers = {"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"}
    r = requests.request(method, f"https://api.github.com/repos/{REPO}/contents/{path}", headers=headers, json=payload, timeout=30)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()

def read_state():
    result = gh("GET", "state.json")
    if not result:
        return {"pending_articles": [], "last_published_urls": [], "update_offset": 0, "processed_callbacks": []}
    state = json.loads(base64.b64decode(result["content"]).decode())
    state["_sha"] = result["sha"]
    state.setdefault("pending_articles", [])
    state.setdefault("last_published_urls", [])
    old_published = state.pop("last_published_url", None)
    if old_published and old_published not in state["last_published_urls"]:
        state["last_published_urls"].append(old_published)
    state.setdefault("processed_callbacks", [])
    # Remove damaged legacy drafts containing literal placeholder text from prior manual edits.
    required_fields = ("headline", "summary", "body", "why_it_matters", "source_name", "source_url")
    state["pending_articles"] = [
        item for item in state["pending_articles"]
        if isinstance(item.get("article"), dict)
        and all(item["article"].get(key) and item["article"].get(key) != "..." for key in required_fields)
    ]
    # Migrate the previous single-pending format without losing the outstanding item.
    legacy = state.pop("pending", None)
    if legacy and not any(x.get("article", {}).get("source_url") == legacy.get("source_url") for x in state["pending_articles"]):
        legacy_id = hashlib.sha1(legacy.get("source_url", "legacy").encode()).hexdigest()[:10]
        state["pending_articles"].append({
            "id": legacy_id,
            "article": legacy,
            "image_url": state.pop("pending_image_url", None) or legacy.get("source_image_url"),
            "preview_sent": False
        })
    return state

def write_file(path, data, message, sha=None):
    payload = {"message": message, "content": base64.b64encode(data).decode(), "branch": BRANCH}
    if sha:
        payload["sha"] = sha
    return gh("PUT", path, payload)

def save_state(state):
    sha = state.pop("_sha", None)
    result = write_file("state.json", (json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode(), "Update TechFlow state", sha)
    state["_sha"] = result["content"]["sha"]
    return state

def daily():
    required = ("GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN", "ADMIN_USER_ID", "GITHUB_TOKEN")
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise RuntimeError("Missing GitHub Actions secrets: " + ", ".join(missing))

    state = read_state()
    try:
        send_status(
            os.environ["TELEGRAM_BOT_TOKEN"],
            os.environ["ADMIN_USER_ID"],
            "⏳ تولید خبرهای جدید TechFlow شروع شد؛ منابع در حال بررسی هستند."
        )
    except Exception as exc:
        print(f"Could not send start notification: {exc}", flush=True)

    excluded = set(state.get("last_published_urls", []))
    excluded.update(x.get("article", {}).get("source_url") for x in state["pending_articles"])
    slot_category = os.getenv("NEWS_SLOT_CATEGORY", "").strip()
    try:
        if slot_category:
            print(f"Scheduled slot: {slot_category}; strict topic filtering and bounded fallback enabled.", flush=True)
            article = select_one_article(excluded, slot_category)
            selected = {article.get("category", slot_category): article} if article else {}
        else:
            print("Manual run: selecting one story from each of the three technology categories.", flush=True)
            selected = select_articles(excluded)
    except Exception as exc:
        print(f"News generation stopped: {type(exc).__name__}: {exc}", flush=True)
        message = (
            "⚠️ تولید خبر به دلیل محدودیت سرویس هوش مصنوعی متوقف شد. "
            "این مشکل به معنی نبودن خبر مرتبط نیست. سهمیه Gemini را بررسی کنید."
            if "GEMINI_QUOTA_EXHAUSTED" in str(exc)
            else "⚠️ تولید خبر با خطای سرویس هوش مصنوعی متوقف شد. در نوبت بعدی دوباره تلاش می‌کنیم."
        )
        try:
            send_status(os.environ["TELEGRAM_BOT_TOKEN"], os.environ["ADMIN_USER_ID"], message)
        except Exception as notify_exc:
            print(f"Could not notify admin: {notify_exc}", flush=True)
        return

    if not selected:
        message = (
            "برای این نوبت خبر تازه و واجد شرایطی پیدا نشد. "
            "در نوبت بعدی منابع دوباره بررسی می‌شوند."
        )
        print(message, flush=True)
        try:
            send_status(os.environ["TELEGRAM_BOT_TOKEN"], os.environ["ADMIN_USER_ID"], message)
        except Exception as exc:
            print(f"Could not notify admin: {exc}", flush=True)
        return

    existing_ids = {x.get("id") for x in state["pending_articles"]}
    new_items = []
    for article in selected.values():
        if not article:
            continue
        article_id = hashlib.sha1(article["source_url"].encode()).hexdigest()[:10]
        if article_id in existing_ids:
            continue
        new_items.append({
            "id": article_id,
            "article": article,
            "image_url": article.get("source_image_url") or None,
            "preview_sent": False
        })
    if not new_items:
        print("No new articles to add to the approval queue.")
        return

    state["pending_articles"].extend(new_items)
    save_state(state)
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    admin = os.environ["ADMIN_USER_ID"]
    sent = 0
    for item in new_items:
        try:
            send_preview(token, admin, item["article"], item["image_url"], item["id"])
            item["preview_sent"] = True
            sent += 1
            save_state(state)
            print(f"Preview sent: {item['article']['headline']}")
        except Exception as exc:
            print(f"Preview delivery failed for {item['id']}: {exc}")
    print(f"Sent {sent} of {len(new_items)} news previews.")

def poll():
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    admin = str(os.environ["ADMIN_USER_ID"])
    channel = os.environ["TELEGRAM_CHANNEL_ID"]
    # Telegram rejects getUpdates while a webhook is configured. Disable the old webhook first.
    delete_webhook(token)
    print("Telegram webhook removed; polling mode is active.", flush=True)
    state = read_state()
    offset = int(state.get("update_offset", 0))
    deadline = time.monotonic() + 260
    print("Telegram listener started; long-polling for up to 260 seconds.")
    while time.monotonic() < deadline:
        try:
            updates = get_updates(token, offset, timeout=35)
        except Exception as exc:
            # Temporary Telegram/network failures must not terminate the listener.
            print(f"Temporary Telegram polling error: {type(exc).__name__}: {exc}", flush=True)
            time.sleep(3)
            continue
        if not updates:
            continue
        print(f"Received {len(updates)} Telegram update(s).", flush=True)
        for update in updates:
            offset = max(offset, int(update["update_id"]) + 1)
            cb = update.get("callback_query")
            if not cb:
                continue
            cid = cb["id"]
            if cid in state.get("processed_callbacks", []):
                answer_callback(token, cid, "این درخواست قبلاً پردازش شده است.")
                state["update_offset"] = offset
                save_state(state)
                continue
            if str(cb.get("from", {}).get("id")) != admin:
                answer_callback(token, cid, "اجازه دسترسی ندارید.")
            else:
                action, sep, article_id = cb.get("data", "").partition(":")
                item = next((x for x in state["pending_articles"] if x.get("id") == article_id), None)
                if not sep or action not in ("approve", "reject"):
                    answer_callback(token, cid, "درخواست نامعتبر است.")
                elif not item:
                    answer_callback(token, cid, "این خبر دیگر در صف انتظار نیست.")
                elif action == "approve":
                    answer_callback(token, cid, "در حال انتشار خبر...")
                    try:
                        publish(token, channel, item["article"], item.get("image_url"))
                        state.setdefault("last_published_urls", []).append(item["article"]["source_url"])
                        state["last_published_urls"] = state["last_published_urls"][-300:]
                        state["pending_articles"] = [x for x in state["pending_articles"] if x.get("id") != article_id]
                        try:
                            send_status(token, admin, f"✅ خبر منتشر شد:\n{item['article']['headline']}")
                        except Exception as notify_exc:
                            print("Admin success notification failed:", repr(notify_exc))
                        print(f"Published: {item['article']['headline']}")
                    except Exception as exc:
                        print("Publish failed:", repr(exc))
                        try:
                            send_status(token, admin, f"❌ انتشار ناموفق بود. خبر همچنان در صف انتظار است.\nخطا: {str(exc)[:500]}")
                        except Exception as notify_exc:
                            print("Admin error notification failed:", repr(notify_exc))
                else:
                    answer_callback(token, cid, "خبر رد شد.")
                    state["pending_articles"] = [x for x in state["pending_articles"] if x.get("id") != article_id]
                    try:
                        send_status(token, admin, f"خبر رد شد:\n{item['article']['headline']}")
                    except Exception as notify_exc:
                        print("Admin rejection notification failed:", repr(notify_exc))
            state["update_offset"] = offset
            state.setdefault("processed_callbacks", []).append(cid)
            state["processed_callbacks"] = state["processed_callbacks"][-200:]
            save_state(state)
    print("Telegram listener window finished.")

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("daily", "poll"):
        raise SystemExit("Use: python main.py daily|poll")
    daily() if sys.argv[1] == "daily" else poll()
