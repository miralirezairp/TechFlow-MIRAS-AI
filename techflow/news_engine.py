import json, os, re, calendar, time
from datetime import datetime, timezone, timedelta
import feedparser, requests
from bs4 import BeautifulSoup

ROOT = os.path.dirname(os.path.dirname(__file__))
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"

# Editorial priority: robotics in industry, aerospace, then industrial AI.
CATEGORIES = {
    "robotics_industry": "رباتیک و اتوماسیون صنعتی؛ ربات‌های صنعتی و انسان‌نما، ربات‌های لجستیکی، خطوط تولید خودکار، بینایی ماشین و کاربرد عملی ربات‌ها در کارخانه‌ها",
    "aerospace": "هوافضا و فناوری فضایی؛ هواپیما و هوانوردی پیشرفته، ماهواره‌ها، پرتابگرها، موشک‌های فضایی، اکتشافات فضایی و فناوری‌های فضایی",
    "industrial_ai": "هوش مصنوعی در صنعت؛ کاربرد AI در کارخانه‌ها، تولید، نگهداری پیش‌بینانه، کنترل کیفیت، زنجیره تأمین، انرژی و زیرساخت صنعتی",
    "ai": "هوش مصنوعی؛ مدل‌های زبانی، ابزارهای AI و دستاوردهای پژوهشی مهم",
    "gadgets": "گجت و فناوری مصرفی؛ موبایل، لپ‌تاپ، سخت‌افزار، نرم‌افزار و محصولات دیجیتال",
    "industry": "فناوری و صنعت؛ امنیت سایبری، استارتاپ‌ها، شرکت‌های فناوری و زیرساخت"
}
PRIORITY_CATEGORIES = ("robotics_industry", "aerospace", "industrial_ai")

RELEVANCE_TERMS = {
    "robotics_industry": ("robot", "robotics", "humanoid", "cobot", "automation", "automated factory", "industrial arm", "warehouse robot", "manufacturing robot", "machine vision", "factory automation", "autonomous mobile robot", "industrial robotics"),
    "aerospace": ("aerospace", "space", "satellite", "spacecraft", "rocket", "launch", "orbit", "orbital", "nasa", "esa ", "spacex", "blue origin", "aircraft", "aviation", "moon mission", "mars mission", "lunar", "jpl"),
    "industrial_ai": ("industrial ai", "factory", "manufacturing", "production line", "predictive maintenance", "quality control", "supply chain", "digital twin", "smart factory", "industrial automation", "machine vision", "industrial", "warehouse", "energy grid", "process control"),
    "ai": ("artificial intelligence", " ai ", "machine learning", "llm", "generative ai"),
    "industry": ("industry", "industrial", "manufacturing", "semiconductor", "chip"),
    "gadgets": ("smartphone", "laptop", "consumer device", "gadget", "hardware")
}


def candidate_matches(item, category):
    text = (item.get("title", "") + " " + item.get("summary", "")).lower()
    patterns = {
        "robotics_industry": (r"\brobot(?:s|ics|ic)?\b", r"\bcobot(?:s)?\b", r"\bhumanoid\b", r"\bfactory automation\b", r"\bindustrial automation\b", r"\bmachine vision\b", r"\bwarehouse automation\b"),
        "aerospace": (r"\baerospace\b", r"\bspacecraft\b", r"\bsatellite(?:s)?\b", r"\bspace mission\b", r"\bspace station\b", r"\bspace exploration\b", r"\brocket(?:s)?\b", r"\borbit(?:al)?\b", r"\bNASA\b", r"\bESA\b", r"\bSpaceX\b", r"\bBlue Origin\b", r"\baircraft\b", r"\baviation\b", r"\blunar\b", r"\bMars mission\b", r"\bJPL\b"),
        "industrial_ai": (r"\bindustrial AI\b", r"\bfactor(?:y|ies)\b", r"\bmanufactur(?:e|ing)\b", r"\bproduction line\b", r"\bpredictive maintenance\b", r"\bquality control\b", r"\bsupply chain\b", r"\bdigital twin\b", r"\bsmart factory\b", r"\bprocess control\b", r"\bindustrial automation\b", r"\bwarehouse robotics\b"),
        "ai": (r"\bartificial intelligence\b", r"\bAI\b", r"\bmachine learning\b", r"\bLLM\b", r"\bgenerative AI\b"),
        "industry": (r"\bindustry\b", r"\bindustrial\b", r"\bmanufacturing\b", r"\bsemiconductor\b", r"\bchip\b"),
        "gadgets": (r"\bsmartphone\b", r"\blaptop\b", r"\bconsumer device\b", r"\bgadget\b", r"\bhardware\b")
    }
    return any(re.search(pattern, text, flags=re.I) for pattern in patterns.get(category, ()))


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
                    published = datetime.fromtimestamp(calendar.timegm(stamp), timezone.utc)
                    if published < cutoff:
                        continue
                items.append({
                    "title": entry.get("title", "").strip(),
                    "url": url,
                    "summary": BeautifulSoup(entry.get("summary", ""), "html.parser").get_text(" ", strip=True)[:1800],
                    "source": entry.get("source", {}).get("title") or url.split("/")[2],
                    "published": published.timestamp() if published else 0
                })
        except Exception as exc:
            print(f"RSS feed failed ({feed_url}): {exc}", flush=True)
    items.sort(key=lambda x: x["published"], reverse=True)
    print(f"Collected {len(items)} RSS candidates.", flush=True)
    return items[:40]


def _groq_completion(prompt):
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY در متغیرهای محیطی Railway تنظیم نشده است.")
    model = os.getenv("GROQ_MODEL", DEFAULT_GROQ_MODEL)
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a rigorous Persian technology-news editor. Follow the user's output contract exactly."},
            {"role": "user", "content": prompt}
        ],
        "temperature": 0.2
    }
    for attempt in range(3):
        try:
            response = requests.post(GROQ_API_URL, headers=headers, json=payload, timeout=75)
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < 2:
                    retry_after = response.headers.get("retry-after")
                    try:
                        delay = min(max(float(retry_after), 2), 20) if retry_after else 4 * (attempt + 1)
                    except ValueError:
                        delay = 4 * (attempt + 1)
                    print(f"Groq temporarily unavailable (HTTP {response.status_code}); retrying in {delay}s.", flush=True)
                    time.sleep(delay)
                    continue
            if not response.ok:
                raise RuntimeError(f"Groq API HTTP {response.status_code}: {response.text[:500]}")
            data = response.json()
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise RuntimeError("Groq API returned an empty completion.")
            return content.strip()
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))
    raise RuntimeError("Groq API failed after retries.")


def enrich(item, category, category_description):
    source_text = item["summary"]
    image_url = ""
    try:
        response = requests.get(item["url"], timeout=15, headers={"User-Agent": "TechFlowAI/1.0"})
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        image_tag = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "twitter:image"})
        image_url = image_tag.get("content", "").strip() if image_tag else ""
        for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
            tag.decompose()
        extracted = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
        if extracted:
            source_text = extracted[:7000]
    except Exception as exc:
        print(f"Page extraction fallback for {item['url']}: {exc}", flush=True)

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
متن استخراج‌شده: {source_text}"""

    raw = _groq_completion(prompt)
    if raw.upper() == "SKIP":
        return None
    raw = re.sub(r"^\`\`\`(?:json)?\s*|\s*\`\`\`$", "", raw, flags=re.I)
    article = json.loads(raw)
    keys = ["headline", "summary", "body", "why_it_matters", "source_name", "source_url", "image_prompt"]
    if not all(article.get(key) for key in keys):
        print(f"Groq returned an incomplete article for {item['url']}; skipping.", flush=True)
        return None
    article["source_url"] = item["url"]
    article["source_name"] = item.get("source") or item["url"].split("/")[2]
    article["source_image_url"] = image_url
    article["category"] = category
    return article


def select_articles(excluded_urls=None):
    excluded = set(excluded_urls or [])
    candidates = [item for item in collect_candidates() if item["url"] not in excluded]
    selected = {}
    max_attempts = int(os.getenv("TECHFLOW_MAX_ATTEMPTS_PER_CATEGORY", "6"))
    for category in PRIORITY_CATEGORIES:
        attempts = 0
        for item in candidates:
            if item["url"] in excluded or not candidate_matches(item, category):
                continue
            if attempts >= max_attempts:
                break
            attempts += 1
            print(f"Checking {category}: {attempts}/{max_attempts} - {item['title'][:100]}", flush=True)
            try:
                article = enrich(item, category, CATEGORIES[category])
                if article:
                    selected[category] = article
                    excluded.add(item["url"])
                    print(f"Selected {category}: {article['headline']}", flush=True)
                    break
            except Exception as exc:
                print(f"Candidate failed for {category}: {type(exc).__name__}: {exc}", flush=True)
        if category not in selected:
            print(f"No suitable article found for {category} after {attempts} attempts.", flush=True)
    return selected


def select_one_article(excluded_urls=None, preferred_category="ai"):
    """Select one relevant story with a bounded Groq request budget per scheduled slot."""
    excluded = set(excluded_urls or [])
    candidates = [item for item in collect_candidates() if item["url"] not in excluded]
    preferred_category = preferred_category if preferred_category in CATEGORIES else "robotics_industry"
    category_order = [preferred_category] + [category for category in PRIORITY_CATEGORIES if category != preferred_category] + [
        category for category in ("ai", "industry", "gadgets") if category != preferred_category
    ]
    max_total_attempts = int(os.getenv("TECHFLOW_MAX_TOTAL_ATTEMPTS", "3"))
    max_per_category = int(os.getenv("TECHFLOW_MAX_ATTEMPTS_PER_CATEGORY", "2"))
    total_attempts = 0
    tried_urls = set()
    service_failures = 0

    for category in category_order:
        relevant = [item for item in candidates if item["url"] not in tried_urls and candidate_matches(item, category)]
        if not relevant:
            print(f"No RSS candidates matched {category}; skipping Groq for this category.", flush=True)
            continue
        attempts = 0
        for item in relevant:
            if total_attempts >= max_total_attempts or attempts >= max_per_category:
                break
            tried_urls.add(item["url"])
            attempts += 1
            total_attempts += 1
            print(f"Checking relevant {category} candidate: {total_attempts}/{max_total_attempts} - {item['title'][:100]}", flush=True)
            try:
                article = enrich(item, category, CATEGORIES[category])
                if article:
                    print(f"Selected {category}: {article['headline']}", flush=True)
                    return article
            except Exception as exc:
                service_failures += 1
                print(f"Candidate failed for {category}: {type(exc).__name__}: {exc}", flush=True)
        print(f"No suitable {category} story after {attempts} relevant attempts.", flush=True)
        if total_attempts >= max_total_attempts:
            break

    print(f"No suitable story found after {total_attempts} Groq attempt(s).", flush=True)
    if service_failures:
        raise RuntimeError(
            "GROQ_GENERATION_FAILED: ارزیابی خبرها به دلیل خطای API یا پاسخ نامعتبر Groq کامل نشد؛ "
            "این نوبت به‌عنوان «نبود خبر مرتبط» ثبت نمی‌شود."
        )
    return None
