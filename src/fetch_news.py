"""
前沿科技信源采集模块：抓取过去 24-48 小时的高价值前沿动态
覆盖：arXiv (cs.AI / cs.RO), Hacker News, NVIDIA Blog, OpenAI/Google/DeepMind, Hugging Face
"""
import datetime
import feedparser
import requests

RSS_FEEDS = [
    ("arXiv AI", "https://rss.arxiv.org/rss/cs.AI"),
    ("arXiv Robotics", "https://rss.arxiv.org/rss/cs.RO"),
    ("NVIDIA Blog", "https://blogs.nvidia.com/feed/"),
    ("Google AI Blog", "https://blog.google/technology/ai/rss/"),
    ("Hugging Face Blog", "https://huggingface.co/blog/feed.xml"),
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("MIT Tech Review", "https://www.technologyreview.com/feed/"),
]

HEADERS = {
    "User-Agent": "FrontierTechDailyBot/1.0 (+https://github.com/)"
}


def fetch_hacker_news(limit: int = 12) -> list[dict]:
    items = []
    try:
        top_ids = requests.get(
            "https://hacker-news.firebaseio.com/v0/topstories.json",
            headers=HEADERS,
            timeout=15,
        ).json()[:40]
        for sid in top_ids:
            if len(items) >= limit:
                break
            data = requests.get(
                f"https://hacker-news.firebaseio.com/v0/item/{sid}.json",
                headers=HEADERS,
                timeout=10,
            ).json()
            if not data or not data.get("url") or data.get("score", 0) < 80:
                continue
            items.append({
                "source": "Hacker News",
                "title": data.get("title", "").strip(),
                "url": data.get("url", ""),
                "summary": f"HN Score: {data.get('score', 0)}, Comments: {data.get('descendants', 0)}",
                "published": datetime.datetime.fromtimestamp(
                    data.get("time", 0), tz=datetime.timezone.utc
                ).isoformat(),
            })
    except Exception as e:
        print(f"[WARN] Hacker News fetch failed: {e}")
    return items


def fetch_rss_sources(per_feed: int = 5) -> list[dict]:
    items = []
    for name, url in RSS_FEEDS:
        try:
            feed = feedparser.parse(url)
            for entry in feed.entries[:per_feed]:
                summary = getattr(entry, "summary", "") or getattr(entry, "description", "")
                # 清理过长摘要
                summary = " ".join(summary.split())[:450]
                items.append({
                    "source": name,
                    "title": getattr(entry, "title", "").strip(),
                    "url": getattr(entry, "link", "").strip(),
                    "summary": summary,
                    "published": getattr(entry, "published", ""),
                })
        except Exception as e:
            print(f"[WARN] RSS {name} failed: {e}")
    return items


def collect_daily_news() -> list[dict]:
    seen = set()
    combined = []
    for item in fetch_hacker_news(12) + fetch_rss_sources(5):
        key = item["title"].lower()[:60]
        if key and key not in seen:
            seen.add(key)
            combined.append(item)
    print(f"[INFO] Collected {len(combined)} unique frontier tech items.")
    return combined
