import html
import json
import re
import time
import requests

API = "https://api.telegram.org/bot{}/{}"
FALLBACK_CHANNEL = "@aimiraschanneltest"
TELEGRAM_HTML_LIMIT = 1024


def call(token, method, data=None, files=None):
    response = requests.post(API.format(token, method), data=data, files=files, timeout=60)
    try:
        payload = response.json()
    except ValueError:
        response.raise_for_status()
        raise RuntimeError(f"Telegram returned a non-JSON response (HTTP {response.status_code}).")
    if not payload.get("ok"):
        raise RuntimeError(
            f"Telegram API {method} failed (HTTP {response.status_code}): "
            f"{payload.get('description', payload)}"
        )
    return payload["result"]


def delete_webhook(token):
    return call(token, "deleteWebhook", {"drop_pending_updates": "false"})


def article_emoji(article):
    category_emojis = {
        "robotics_industry": "🦾",
        "aerospace": "🛰️",
        "industrial_ai": "🏭",
        "ai": "🧠",
        "gadgets": "💻",
        "industry": "⚙️"
    }
    return category_emojis.get(article.get("category"), "🔬")


def _rich(value):
    """Escape source text first, then apply a small, safe Telegram HTML vocabulary."""
    text = html.escape(str(value or ""), quote=False)
    # Explicit spoiler markup is supported if the editorial pipeline supplies it.
    text = re.sub(
        r"\[\[spoiler\]\](.*?)\[\[/spoiler\]\]",
        r"<tg-spoiler>\1</tg-spoiler>",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    # Keep technical identifiers visually distinct without decorating ordinary prose.
    text = re.sub(
        r"\b(GPT[- ]?\d+(?:\.\d+)?[\w.-]*|Claude[ -]?[\w.]+|Gemini[ -]?[\w.]+|"
        r"H100|H200|B200|GB200|A100|CUDA|ROS\s?\d+(?:\.\d+)?)\b",
        r"<code>\1</code>",
        text,
        flags=re.IGNORECASE,
    )
    # Only hide a clearly labelled technical-detail fragment; never hide the main news.
    text = re.sub(
        r"((?:جزئیات فنی|مشخصات فنی):\s*)([^\n]+)",
        r"<b>\1</b><tg-spoiler>\2</tg-spoiler>",
        text,
        flags=re.IGNORECASE,
    )
    return text


def _article_message(article, include_hashtags=True, channel=FALLBACK_CHANNEL):
    """Build one post, fitting whole body sentences within the photo caption."""
    headline = _rich(article.get("headline"))
    summary = _rich(article.get("summary"))
    body = str(article.get("body") or "").strip()
    handle = str(channel or FALLBACK_CHANNEL)
    if not re.fullmatch(r"@[A-Za-z0-9_]{5,32}", handle) or handle.lower() == "@channel":
        handle = FALLBACK_CHANNEL
    footer = f"<b>{html.escape(handle)}</b>" if include_hashtags else ""
    lead = f"{article_emoji(article)} <b>{headline}</b>"
    parts = [lead, summary] if summary else [lead]
    def render(extra=""):
        return "\n\n".join(x for x in [*parts, extra, footer] if x)
    def visible(value):
        return len(html.unescape(re.sub(r"<[^>]+>", "", value)).encode("utf-16-le")) // 2
    for sentence in re.split(r"(?<=[.!?؟])\s+|\n+", body):
        sentence = sentence.strip()
        if not sentence:
            continue
        candidate = " ".join(x for x in [parts[2] if len(parts) > 2 else "", _rich(sentence)] if x)
        if visible(render(candidate)) > 900:
            break
        if len(parts) > 2:
            parts[2] = candidate
        else:
            parts.append(candidate)
    if visible(render()) > 900:
        raise ValueError("Headline or summary exceeds the safe single-post limit")
    return render()

def send_preview(token, admin, article, image_url=None, article_id=None):
    category_names = {
        "robotics_industry": "رباتیک و اتوماسیون صنعتی",
        "aerospace": "هوافضا و فناوری فضایی",
        "industrial_ai": "هوش مصنوعی در صنعت",
        "ai": "هوش مصنوعی",
        "gadgets": "گجت و فناوری مصرفی",
        "industry": "صنعت و فناوری"
    }
    category = html.escape(str(category_names.get(
        article.get("category"), article.get("category", "تکنولوژی")
    )), quote=False)
    text = (
        f"🗂 <b>حوزه:</b> {category}\n\n"
        f"{_article_message(article, include_hashtags=False)}"
        "\n\nبرای انتشار تصمیم بگیر."
    )
    keyboard = {"inline_keyboard": [[
        {"text": "✅ تأیید و انتشار", "callback_data": f"approve:{article_id}"},
        {"text": "❌ رد خبر", "callback_data": f"reject:{article_id}"}
    ]]}

    # Telegram photo captions are limited to 1024 characters. Never cut HTML
    # mid-tag or silently remove the end of the editor's preview.
    if image_url and len(text) <= TELEGRAM_HTML_LIMIT:
        try:
            return call(token, "sendPhoto", {
                "chat_id": admin,
                "photo": image_url,
                "caption": text,
                "parse_mode": "HTML",
                "reply_markup": json.dumps(keyboard, ensure_ascii=False)
            })
        except requests.RequestException:
            raise
        except Exception as exc:
            print("Source image rejected; sending text preview:", exc)

    return call(token, "sendMessage", {
        "chat_id": admin,
        "text": text,
        "parse_mode": "HTML",
        "reply_markup": json.dumps(keyboard, ensure_ascii=False),
        "disable_web_page_preview": True
    })


def publish(token, channel, article, image_url):
    """Send exactly one channel message."""
    text = _article_message(article, channel=channel)
    destinations = [str(channel)]
    if FALLBACK_CHANNEL not in destinations:
        destinations.append(FALLBACK_CHANNEL)
    last_error = None
    for destination in destinations:
        if image_url:
            try:
                return call(token, "sendPhoto", {
                    "chat_id": destination, "photo": image_url, "caption": text,
                    "parse_mode": "HTML"
                })
            except requests.RequestException:
                raise
            except Exception as exc:
                last_error = exc
                if "chat not found" in str(exc).lower():
                    continue
                # Only a confirmed Telegram API rejection is safe to retry as text.
                # A non-JSON or unexpected response may follow a successful send.
                if not str(exc).startswith("Telegram API sendPhoto failed"):
                    raise
                print("Photo rejected before publication; using one text message:", exc)
        try:
            return call(token, "sendMessage", {
                "chat_id": destination, "text": text, "parse_mode": "HTML",
                "disable_web_page_preview": True
            })
        except requests.RequestException:
            raise
        except Exception as exc:
            last_error = exc
            if "chat not found" in str(exc).lower():
                continue
            raise
    raise RuntimeError(f"Could not publish to the configured channel: {last_error}")

def answer_callback(token, callback_id, message):
    try:
        return call(token, "answerCallbackQuery", {
            "callback_query_id": callback_id,
            "text": message
        })
    except Exception as exc:
        if "query is too old" in str(exc).lower() or "response timeout expired" in str(exc).lower():
            print(f"Callback acknowledgement expired; processing action anyway: {exc}", flush=True)
            return None
        raise


def send_status(token, chat_id, message):
    return call(token, "sendMessage", {"chat_id": chat_id, "text": message})


def get_updates(token, offset, timeout=35):
    payload = {
        "offset": offset,
        "timeout": timeout,
        "allowed_updates": json.dumps(["callback_query"])
    }
    last_error = None
    for attempt in range(5):
        try:
            return call(token, "getUpdates", payload)
        except requests.RequestException as exc:
            last_error = exc
            wait_seconds = min(2 ** attempt, 12)
            print(
                f"Telegram getUpdates network error ({attempt + 1}/5): {exc}; "
                f"retrying in {wait_seconds}s.",
                flush=True
            )
            time.sleep(wait_seconds)
    raise RuntimeError(f"Telegram getUpdates failed after 5 network retries: {last_error}")
