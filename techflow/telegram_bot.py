import json, time, requests

API = "https://api.telegram.org/bot{}/{}"
FALLBACK_CHANNEL = "@aimiraschanneltest"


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
    # One restrained, subject-relevant emoji; keep the headline itself clean.
    category_emojis = {
        "robotics_industry": "🤖",
        "aerospace": "🚀",
        "industrial_ai": "🏭",
        "ai": "🧠",
        "gadgets": "💻",
        "industry": "⚙️"
    }
    return category_emojis.get(article.get("category"), "🔹")


def send_preview(token, admin, article, image_url=None, article_id=None):
    category_names = {
        "robotics_industry": "رباتیک و اتوماسیون صنعتی",
        "aerospace": "هوافضا و فناوری فضایی",
        "industrial_ai": "هوش مصنوعی در صنعت",
        "ai": "هوش مصنوعی",
        "gadgets": "گجت و فناوری مصرفی",
        "industry": "صنعت و فناوری"
    }
    category = category_names.get(article.get("category"), article.get("category", "تکنولوژی"))
    emoji = article_emoji(article)
    text = (
        f"🗂 حوزه: {category}\n{emoji} {article['headline']}\n\n"
        f"{article['summary']}\n\nاهمیت خبر: {article['why_it_matters']}\n"
        f"منبع: {article['source_name']}\n{article['source_url']}\n\n"
        "برای انتشار تصمیم بگیر."
    )
    keyboard = {"inline_keyboard": [[
        {"text": "✅ تأیید و انتشار", "callback_data": f"approve:{article_id}"},
        {"text": "❌ رد خبر", "callback_data": f"reject:{article_id}"}
    ]]}
    if image_url:
        try:
            return call(token, "sendPhoto", {
                "chat_id": admin,
                "photo": image_url,
                "caption": text[:1020],
                "reply_markup": json.dumps(keyboard, ensure_ascii=False)
            })
        except requests.RequestException:
            # A timeout may happen after Telegram accepted the preview.
            # Do not send a second message as a fallback.
            raise
        except Exception as exc:
            print("Source image rejected; sending text preview:", exc)
    return call(token, "sendMessage", {
        "chat_id": admin,
        "text": text,
        "reply_markup": json.dumps(keyboard, ensure_ascii=False)
    })
def publish(token, channel, article, image_url):
    emoji = article_emoji(article)
    text = (
        f"{emoji} {article['headline']}\n\n{article['summary']}\n\n{article['body']}\n\n"
        f"💡 چرا مهم است؟ {article['why_it_matters']}\n\n"
        f"🔗 منبع: {article['source_name']}\n{article['source_url']}\n\n"
        "#تکنولوژی #هوش_مصنوعی"
    )
    photo_caption = text[:1020]

    # The configured numeric chat ID may be stale or incorrect. Retry the
    # known public destination by username only when Telegram says chat not found.
    destinations = [str(channel)]
    if FALLBACK_CHANNEL not in destinations:
        destinations.append(FALLBACK_CHANNEL)

    last_error = None
    for destination in destinations:
        if image_url:
            try:
                return call(token, "sendPhoto", {
                    "chat_id": destination,
                    "photo": image_url,
                    "caption": photo_caption
                })
            except requests.RequestException:
                # The photo may already have been accepted. Never fall back to
                # sendMessage on a transport error, or one approval can publish twice.
                raise
            except Exception as exc:
                last_error = exc
                if "chat not found" in str(exc).lower():
                    print(f"Channel ID {destination} not found; trying next destination.")
                    continue
                print("Source image rejected; falling back to full text publication:", exc)

        try:
            # Text messages allow up to 4096 characters; preserve the complete article.
            return call(token, "sendMessage", {
                "chat_id": destination,
                "text": text
            })
        except requests.RequestException:
            # The delivery result is ambiguous; caller records publish_uncertain.
            raise
        except Exception as exc:
            last_error = exc
            if "chat not found" in str(exc).lower():
                print(f"Channel {destination} not found; trying next destination.")
                continue
            raise

    raise RuntimeError(
        f"Could not find the destination channel using configured ID or {FALLBACK_CHANNEL}. "
        f"Last Telegram error: {last_error}"
    )


def answer_callback(token, callback_id, message):
    try:
        return call(token, "answerCallbackQuery", {
            "callback_query_id": callback_id,
            "text": message
        })
    except Exception as exc:
        # Telegram callback queries expire quickly. A stale UI acknowledgement
        # must never block the actual approve/reject action carried by the update.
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
    # Long polling occasionally gets a transient TLS reset or connection drop.
    # Retry those failures instead of losing the entire approval-listener run.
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
