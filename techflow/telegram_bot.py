import json, requests
API = "https://api.telegram.org/bot{}/{}"

def call(token, method, data=None, files=None):
    r = requests.post(API.format(token, method), data=data, files=files, timeout=60)
    try:
        payload = r.json()
    except ValueError:
        r.raise_for_status()
        raise RuntimeError(f"Telegram returned a non-JSON response (HTTP {r.status_code}).")
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram API {method} failed (HTTP {r.status_code}): {payload.get('description', payload)}")
    return payload["result"]

def send_preview(token, admin, article, image_url=None, article_id=None):
    category_names = {"ai": "هوش مصنوعی", "gadgets": "گجت و فناوری مصرفی", "industry": "صنعت و فناوری"}
    category = category_names.get(article.get("category"), article.get("category", "تکنولوژی"))
    caption = (f"🗂 حوزه: {category}\n📰 {article['headline']}\n\n{article['summary']}\n\nاهمیت خبر: {article['why_it_matters']}\nمنبع: {article['source_name']}\n{article['source_url']}\n\nبرای انتشار تصمیم بگیر.")[:1020]
    keyboard = {"inline_keyboard": [[
        {"text": "✅ تأیید و انتشار", "callback_data": f"approve:{article_id}"},
        {"text": "❌ رد خبر", "callback_data": f"reject:{article_id}"}
    ]]}
    if image_url:
        try:
            return call(token, "sendPhoto", {"chat_id": admin, "photo": image_url, "caption": caption,
                "reply_markup": json.dumps(keyboard, ensure_ascii=False)})
        except Exception as exc:
            print("Source image unavailable; sending text preview:", exc)
    return call(token, "sendMessage", {"chat_id": admin, "text": caption,
        "reply_markup": json.dumps(keyboard, ensure_ascii=False)})

def publish(token, channel, article, image_url):
    caption = (f"{article['headline']}\n\n{article['summary']}\n\n{article['body']}\n\n💡 چرا مهم است؟ {article['why_it_matters']}\n\n🔗 منبع: {article['source_name']}\n{article['source_url']}\n\n#تکنولوژی #هوش_مصنوعی")[:1020]
    if image_url:
        try:
            return call(token, "sendPhoto", {"chat_id": channel, "photo": image_url, "caption": caption})
        except Exception as exc:
            print("Source image unavailable; publishing text:", exc)
    return call(token, "sendMessage", {"chat_id": channel, "text": caption})

def answer_callback(token, callback_id, message):
    return call(token, "answerCallbackQuery", {"callback_query_id": callback_id, "text": message})

def send_status(token, chat_id, message):
    return call(token, "sendMessage", {"chat_id": chat_id, "text": message})

def get_updates(token, offset, timeout=40):
    return call(token, "getUpdates", {"offset": offset, "timeout": timeout,
        "allowed_updates": json.dumps(["callback_query"])})
