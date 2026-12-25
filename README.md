# TechFlow AI — نسخه دوم

سامانه تحریریه و انتشار اخبار فناوری با تأیید انسانی در تلگرام. نسخه دوم برای اجرای دائمی روی Railway و ذخیره‌سازی مرکزی PostgreSQL طراحی شده است.

## معماری نسخه دوم

- **Worker دائمی Python**: زمان‌بندی و پردازش تأییدها در یک سرویس همیشه‌فعال.
- **PostgreSQL**: صف خبرها، وضعیت انتشار، شناسه پیام‌های تلگرام و offset دریافت callbackها.
- **APScheduler**: زمان‌بندی مستقل بر اساس منطقه زمانی `Asia/Tehran`.
- **Telegram Long Polling**: دریافت دکمه‌های تأیید بدون GitHub Actions و بدون Cloudflare.
- **GitHub Actions**: فقط کنترل کیفیت و تست؛ نه اجرای دائمی ربات.

## زمان‌بندی تحریریه

| ساعت تهران | اولویت |
|---|---|
| ۰۷:۰۰ | رباتیک و اتوماسیون صنعتی |
| ۰۹:۰۰ | هوافضا و فناوری فضایی |
| ۱۱:۰۰ | هوش مصنوعی در صنعت |

هر نوبت مستقل است. اگر منبع مرتبط یا سرویس AI در دسترس نباشد، خطا ثبت می‌شود و صف خبرهای قبلی حفظ خواهد شد.

## چرخه خبر

1. جمع‌آوری RSS و حذف لینک‌های تکراری.
2. فیلتر موضوعی پیش از مصرف درخواست AI.
3. استخراج محتوای منبع و تولید پیش‌نویس فارسی با Gemini.
4. ثبت پیش‌نویس در PostgreSQL.
5. ارسال پیش‌نمایش خصوصی با دکمه‌های تأیید و رد.
6. انتشار فقط پس از تأیید مدیر.
7. ثبت نتیجه انتشار و جلوگیری از انتشار دوباره.

## کنترل خطا و جلوگیری از تکرار

- پیش‌نویس قبل از ارسال preview در دیتابیس ثبت می‌شود.
- وضعیت خبر قبل از درخواست انتشار به `publishing` تغییر می‌کند.
- اگر ارتباط حین ارسال قطع شود، وضعیت `publish_uncertain` می‌شود و سیستم خودکار دوباره منتشر نمی‌کند.
- اگر سرویس در زمان انتشار متوقف شود، خبرهای `publishing` هنگام راه‌اندازی بعدی به `publish_uncertain` تبدیل می‌شوند.
- callback تکراری برای خبر غیر `pending` نادیده گرفته می‌شود.
- صف تأیید سقف پیش‌فرض ۸ خبر دارد.
- شناسه آخرین update تلگرام در PostgreSQL نگهداری می‌شود.

**محدودیت تضمین انتشار:** Telegram Bot API شناسه idempotency برای ارسال پیام ارائه نمی‌کند؛ بنابراین تضمین ریاضی «دقیقاً یک‌بار» ممکن نیست. این نسخه در نتیجه مبهم، انتشار مجدد خودکار را متوقف می‌کند تا از پست تکراری جلوگیری شود.

## مهاجرت داده‌های نسخه قبلی

در اولین راه‌اندازی نسخه دوم، فایل `state.json` فقط یک‌بار خوانده می‌شود:
- پیش‌نویس‌های قدیمی به جدول `articles` منتقل می‌شوند.
- لینک‌های منتشرشده قبلی برای جلوگیری از تکرار ثبت می‌شوند.
- offset تلگرام منتقل می‌شود.
- خبرهایی که قبلاً در وضعیت `publishing` بوده‌اند، به وضعیت امن `publish_uncertain` می‌روند.
- پیش‌نمایش‌هایی که قبلاً ارسال شده‌اند دوباره ارسال نمی‌شوند.

مهاجرت با کلید `legacy_state_imported_at` idempotent است و در راه‌اندازی‌های بعدی تکرار نمی‌شود.

## متغیرهای محیطی Railway

| نام | توضیح |
|---|---|
| `DATABASE_URL` | ارجاع داخلی به `Postgres.DATABASE_URL` |
| `GEMINI_API_KEY` | کلید Gemini |
| `TELEGRAM_BOT_TOKEN` | توکن ربات تلگرام |
| `ADMIN_USER_ID` | شناسه عددی مدیر |
| `TELEGRAM_CHANNEL_ID` | شناسه یا نام کاربری کانال؛ پیش‌فرض `@aimiraschanneltest` |
| `GEMINI_TEXT_MODEL` | مدل Gemini؛ پیش‌فرض در کد فعلی `gemini-3.8-flash` |
| `TECHFLOW_MAX_PENDING_ARTICLES` | سقف صف تأیید؛ پیش‌فرض ۸ |
| `TZ` | `Asia/Tehran` |

سه مقدار محرمانه Gemini و تلگرام باید در بخش Variables سرویس Railway وارد شوند؛ آن‌ها را در کد یا Git ثبت نکنید.

## اجرای محلی

```bash
pip install -r service_v2/requirements.txt
export DATABASE_URL="sqlite:///./techflow_v2.db"
export GEMINI_API_KEY="..."
export TELEGRAM_BOT_TOKEN="..."
export ADMIN_USER_ID="..."
export TELEGRAM_CHANNEL_ID="@aimiraschanneltest"
python -m service_v2.worker
```

برای محیط عملیاتی از PostgreSQL استفاده شود.

## تست

```bash
python -m compileall -q main.py techflow service_v2 tests
python -m pytest -q
```

## ساختار فایل‌ها

- `service_v2/worker.py`: زمان‌بندی و polling دائمی.
- `service_v2/database.py`: مدل‌ها و مهاجرت state قبلی.
- `service_v2/engine.py`: تولید و ثبت خبر.
- `service_v2/telegram.py`: اتصال به Telegram Bot API.
- `service_v2/policy.py`: قواعد زمان‌بندی و callback.
- `techflow/news_engine.py`: جمع‌آوری و تولید خبر.
- `techflow/telegram_bot.py`: قالب preview و انتشار.
