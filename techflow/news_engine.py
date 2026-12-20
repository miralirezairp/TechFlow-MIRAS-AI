import json, os, re, calendar
from datetime import datetime, timezone, timedelta
import feedparser, requests
from bs4 import BeautifulSoup
from google import genai

ROOT = os.path.dirname(os.path.dirname(__file__))

# Editorial priority: robotics in industry, aerospace, then industrial AI.
# Broader technology categories are fallbacks only.
CATEGORIES = {
    "robotics_industry": "رباتیک و اتوماسیون صنعتی؛ ربات‌های صنعتی و انسان‌نما، ربات‌های لجستیکی، خطوط تولید خودکار، بینایی ماشین و کاربرد عملی ربات‌ها در کارخانه‌ها",
    "aerospace": "هوافضا و فناوری فضایی؛ هواپیما و هوانوردی پیشرفته، ماهواره‌ها، پرتابگرها، موشک‌های فضایی، اکتشافات فضایی و فناوری‌های فضایی",
    "industrial_ai": "هوش مصنوعی در صنعت؛ کاربرد AI در کارخانه‌ها، تولید، نگهداری پیش‌بینانه، کنترل کیفیت، زنجیره تأمین، انرژی و زیرساخت صنعتی",
    "ai": "هوش مصنوعی؛ مدل‌های زبانی، ابزارهای AI و دستاوردهای پژوهشی مهم",
    "gadgets": "گجت و فناوری مصرفی؛ موبایل، لپ‌تاپ، سخت‌افزار، نرم‌افزار و محصولات دیجیتال",
    "industry": "فناوری و صنعت؛ امنیت سایبری، استارتاپ‌ها، شرکت‌های فناوری و زیرساخت"
}
PRIORITY_CATEGORIES = ("robotics_industry", "aerospace", "industrial_ai")

def collect_candidates():
    cfg_path = os.path.join(ROOT, "feeds.json")
    with open(cfg_path, encoding="utf-8") as file:
        cfg = json.load(file)

    cutoff = datetime.now(timezone.utc) - timedelta(hours=cfg.get("max_age_hours", 36))
    items, seen = [], set()

    for feed_url in cfg["feeds"]:
        try:
            feed = feedparser.parse(feed_url)
            for entry in feed.entries:
                url = entry.get("link", "").strip()
                if not url or url in seen:
                    continue

                seen.add(url)
                stamp = entry.get("published_parsed") or entry.get("updated_parsed")
                published = None

                if stamp:
                    published = datetime.fromtimestamp(
                        calendar.timegm(stamp), timezone.utc
                    )
                    if published < cutoff:
                        continue

                items.append({
                    "title": entry.get("title", "").strip(),
                    "url": url,
                    "summary": BeautifulSoup(
                        entry.get("summary", ""), "html.parser"
                    ).get_text(" ", strip=True)[:1800],
                    "source": entry.get("source", {}).get("title") or url.split("/")[2],
                    "published": published.timestamp() if published else 0
                })
        except Exception as exc:
            print(f"RSS feed failed ({feed_url}): {exc}", flush=True)

    items.sort(key=lambda x: x["published"], reverse=True)
    print(f"Collected {len(items)} RSS candidates.", flush=True)
    return items[:40]

def enrich(item, category, category_description):
    text = item["summary"]
    image_url = ""

    try:
        response = requests.get(
            item["url"],
            timeout=15,
            headers={"User-Agent": "TechFlowAI/1.0"}
        )
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")

        image_tag = (
            soup.find("meta", property="og:image")
            or soup.find("meta", attrs={"name": "twitter:image"})
        )
        image_url = image_tag.get("content", "").strip() if image_tag else ""

        for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
            tag.decompose()

        extracted = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
        if extracted:
            text = extracted[:7000]
    except Exception as exc:
        print(f"Page extraction fallback for {item['url']}: {exc}", flush=True)

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY در GitHub Secrets تنظیم نشده است."
        )

    client = genai.Client(api_key=api_key)
    prompt = f"""نقش دبیر تحریریه TechFlow AI را داری.
فقط خبرهایی را انتخاب کن که مستقیماً در حوزه «{category_description}» باشند.
اگر خبر مرتبط نیست، قدیمی، کم‌اهمیت، تکراری، تبلیغاتی یا فاقد اطلاعات کافی و معتبر است، دقیقاً SKIP برگردان.
فقط از اطلاعات متن منبع استفاده کن و هیچ واقعیت، عدد، نقل‌قول یا ادعایی نساز.
در غیر این صورت فقط JSON معتبر با کلیدهای headline, summary, body, why_it_matters, source_name, source_url, image_prompt برگردان.
تمام متن‌ها فارسی روان باشند. headline حداکثر ۹۰ کاراکتر؛ summary یک یا دو جمله؛ body بین ۱۲۰ تا ۱۸۰ کلمه؛
why_it_matters یک جمله کوتاه؛ image_prompt توصیف تصویر ادیتوریال واقع‌گرا، بدون نوشته و لوگو، افقی 16:9.
عنوان: {item['title']}
لینک: {item['url']}
خلاصه RSS: {item['summary']}
متن استخراج‌شده: {text}"""

    response = client.models.generate_content(
        model=os.getenv("GEMINI_TEXT_MODEL", "gemini-3.8-flash"),
        contents=prompt
    )

    raw = (response.text or "").strip()
    if raw.upper() == "SKIP":
        return None

    raw = re.sub(r"^\`\`\`(?:json)?\s*|\s*\`\`\`$", "", raw, flags=re.I)
    article = json.loads(raw)

    keys = [
        "headline", "summary", "body", "why_it_matters",
        "source_name", "source_url", "image_prompt"
    ]
    if not all(article.get(key) for key in keys):
        return None

    article["source_image_url"] = image_url
    article["category"] = category
    return article

def select_articles(excluded_urls=None):
    excluded = set(excluded_urls or [])
    candidates = [
        item for item in collect_candidates()
        if item["url"] not in excluded
    ]

    selected = {}
    max_attempts = int(os.getenv("TECHFLOW_MAX_ATTEMPTS_PER_CATEGORY", "6"))

    for category in PRIORITY_CATEGORIES:
        description = CATEGORIES[category]
        attempts = 0

        for item in candidates:
            if item["url"] in excluded:
                continue
            if attempts >= max_attempts:
                break

            attempts += 1
            print(
                f"Checking {category}: {attempts}/{max_attempts} - {item['title'][:100]}",
                flush=True
            )

            try:
                article = enrich(item, category, description)
                if article:
                    selected[category] = article
                    excluded.add(item["url"])
                    print(
                        f"Selected {category}: {article['headline']}",
                        flush=True
                    )
                    break
            except Exception as exc:
                print(
                    f"Candidate failed for {category}: {type(exc).__name__}: {exc}",
                    flush=True
                )

        if category not in selected:
            print(
                f"No suitable article found for {category} after {attempts} attempts.",
                flush=True
            )

    return selected

def select_one_article(excluded_urls=None, preferred_category="ai"):
    """Select one quality-checked story, preferring the slot category and falling back to other categories."""
    excluded = set(excluded_urls or [])
    candidates = [
        item for item in collect_candidates()
        if item["url"] not in excluded
    ]
    preferred_category = preferred_category if preferred_category in CATEGORIES else "ai"
    category_order = [preferred_category] + [
        category for category in CATEGORIES if category != preferred_category
    ]
    max_attempts = int(os.getenv("TECHFLOW_MAX_ATTEMPTS_PER_CATEGORY", "6"))

    for category in category_order:
        description = CATEGORIES[category]
        attempts = 0
        for item in candidates:
            if item["url"] in excluded:
                continue
            if attempts >= max_attempts:
                break
            attempts += 1
            print(
                f"Checking {category}: {attempts}/{max_attempts} - {item['title'][:100]}",
                flush=True
            )
            try:
                article = enrich(item, category, description)
                if article:
                    print(
                        f"Selected {category}: {article['headline']}",
                        flush=True
                    )
                    return article
            except Exception as exc:
                print(
                    f"Candidate failed for {category}: {type(exc).__name__}: {exc}",
                    flush=True
                )
        print(
            f"No suitable {category} story after {attempts} attempts; trying fallback category.",
            flush=True
        )

    print("No suitable story found in any category for this slot.", flush=True)
    return None

