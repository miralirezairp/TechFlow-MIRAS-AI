import json, os, re
from datetime import datetime, timezone, timedelta
from time import mktime
import feedparser, requests
from bs4 import BeautifulSoup
from google import genai

ROOT = os.path.dirname(os.path.dirname(__file__))

CATEGORIES = {
    "ai": "هوش مصنوعی؛ مدل‌های زبانی، ابزارهای AI، دستاوردهای پژوهشی و اخبار شرکت‌های هوش مصنوعی",
    "gadgets": "گجت و فناوری مصرفی؛ موبایل، لپ‌تاپ، سخت‌افزار، نرم‌افزار و محصولات دیجیتال",
    "industry": "صنعت و فناوری؛ امنیت سایبری، استارتاپ‌ها، شرکت‌های فناوری، زیرساخت و نوآوری‌های صنعتی"
}

def collect_candidates():
    cfg = json.load(open(os.path.join(ROOT, "feeds.json"), encoding="utf-8"))
    cutoff = datetime.now(timezone.utc) - timedelta(hours=cfg.get("max_age_hours", 36))
    items, seen = [], set()
    for feed_url in cfg["feeds"]:
        for entry in feedparser.parse(feed_url).entries:
            url = entry.get("link", "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            stamp = entry.get("published_parsed") or entry.get("updated_parsed")
            if stamp and datetime.fromtimestamp(mktime(stamp), timezone.utc) < cutoff:
                continue
            items.append({
                "title": entry.get("title", ""),
                "url": url,
                "summary": BeautifulSoup(entry.get("summary", ""), "html.parser").get_text(" ", strip=True)[:2500],
                "source": entry.get("source", {}).get("title") or url.split("/")[2]
            })
    return items

def enrich(item, category, category_description):
    text = item["summary"]
    image_url = ""
    try:
        r = requests.get(item["url"], timeout=20, headers={"User-Agent": "TechFlowAI/1.0"})
        soup = BeautifulSoup(r.text, "html.parser")
        image_tag = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "twitter:image"})
        image_url = image_tag.get("content", "").strip() if image_tag else ""
        for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
            tag.decompose()
        text = re.sub(r"\\s+", " ", soup.get_text(" ", strip=True))[:9000]
    except requests.RequestException:
        image_url = ""

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    prompt = f"""نقش دبیر تحریریه TechFlow AI را داری.
    فقط خبرهایی را انتخاب کن که به‌طور مستقیم در حوزه «{category_description}» باشند.
    اگر خبر به این حوزه مربوط نیست، قدیمی، کم‌اهمیت، تکراری، تبلیغاتی یا فاقد اطلاعات کافی و معتبر است، دقیقاً SKIP برگردان.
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
    if raw == "SKIP":
        return None
    raw = re.sub(r"^```(?:json)?\\s*|\\s*```$", "", raw, flags=re.I)
    article = json.loads(raw)
    keys = ["headline", "summary", "body", "why_it_matters", "source_name", "source_url", "image_prompt"]
    if not all(article.get(k) for k in keys):
        return None
    article["source_image_url"] = image_url
    article["category"] = category
    return article

def select_articles(excluded_urls=None):
    excluded = set(excluded_urls or [])
    candidates = collect_candidates()[:50]
    selected = {}
    for category, description in CATEGORIES.items():
        for item in candidates:
            if item["url"] in excluded:
                continue
            try:
                article = enrich(item, category, description)
                if article:
                    selected[category] = article
                    excluded.add(item["url"])
                    print(f"Selected {category}: {article['headline']}")
                    break
            except Exception as exc:
                print(f"Candidate skipped for {category}: {exc}")
        if category not in selected:
            print(f"No suitable article found for category: {category}")
    return selected
