"""
多赛道一手信源采集模块（按 report_type 独立采集）
支持：
- daily_ai_github: GitHub / arXiv / HN / 大厂官方博客
- weekday_us_stocks: 美股指数 / 英伟达 NVDA / 半导体与 AI 算力资本开支
- weekly_macro_policy: 国家宏观政策 / 自动化 / 嵌入式与智能制造扶持动态
- weekly_reflection: 读取本周 data/archive/ 历史归档做深度复盘与 Top 10
- daily_hot_events: 全球全圈层热门事件（不限圈子：商业/科技/社会/文娱游戏/国际大事）
"""
import datetime
import json
from pathlib import Path
import feedparser
import requests

HEADERS = {"User-Agent": "FrontierTechDailyBot/1.0 (+https://github.com/)"}

FEEDS_BY_TYPE = {
    "daily_ai_github": [
        ("arXiv AI", "https://rss.arxiv.org/rss/cs.AI"),
        ("arXiv Robotics", "https://rss.arxiv.org/rss/cs.RO"),
        ("NVIDIA Blog", "https://blogs.nvidia.com/feed/"),
        ("Google AI Blog", "https://blog.google/technology/ai/rss/"),
        ("Hugging Face Blog", "https://huggingface.co/blog/feed.xml"),
        ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/"),
        ("MIT Tech Review", "https://www.technologyreview.com/feed/"),
    ],
    "weekday_us_stocks": [
        ("Yahoo Finance NVDA", "https://finance.yahoo.com/rss/headline?s=NVDA"),
        ("Yahoo Finance QQQ", "https://finance.yahoo.com/rss/headline?s=QQQ"),
        ("Yahoo Finance SPY", "https://finance.yahoo.com/rss/headline?s=SPY"),
        ("CNBC Tech", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=19854910"),
        ("NVIDIA Newsroom", "https://nvidianews.nvidia.com/releases.xml"),
    ],
    "weekly_macro_policy": [
        ("MIT Tech Review", "https://www.technologyreview.com/feed/"),
        ("IEEE Spectrum Robotics", "https://spectrum.ieee.org/feeds/topic/robotics.rss"),
        ("Embedded.com", "https://www.embedded.com/feed/"),
        ("Reuters Tech", "https://news.google.com/rss/search?q=China+industrial+automation+OR+embedded+OR+semiconductor+policy&hl=en-US&gl=US&ceid=US:en"),
        ("中文政策与制造趋势", "https://news.google.com/rss/search?q=%E5%B7%A5%E4%BF%A1%E9%83%A8+%E6%99%BA%E8%83%BD%E5%88%B6%E9%80%A0+OR+%E5%B5%8C%E5%85%A5%E5%BC%8F+OR+%E5%B7%A5%E4%B8%9A%E8%87%AA%E5%8A%A8%E5%8C%96+%E6%94%BF%E7%AD%96&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"),
    ],
    "daily_hot_events": [
        ("Google News 中文头条", "https://news.google.com/rss?hl=zh-CN&gl=CN&ceid=CN:zh-Hans"),
        ("Google News Global Top", "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"),
        ("BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml"),
        ("BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml"),
        ("IGN Gaming & Culture", "https://feeds.feedburner.com/ign/all"),
        ("The Verge", "https://www.theverge.com/rss/index.xml"),
    ],
}


def _fetch_hacker_news(limit: int = 12) -> list[dict]:
    items = []
    try:
        top_ids = requests.get(
            "https://hacker-news.firebaseio.com/v0/topstories.json",
            headers=HEADERS, timeout=15,
        ).json()[:40]
        for sid in top_ids:
            if len(items) >= limit:
                break
            data = requests.get(
                f"https://hacker-news.firebaseio.com/v0/item/{sid}.json",
                headers=HEADERS, timeout=10,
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


def _fetch_github_trending(limit: int = 8) -> list[dict]:
    items = []
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=7)).strftime("%Y-%m-%d")
    try:
        resp = requests.get(
            "https://api.github.com/search/repositories",
            params={"q": f"created:>{since}", "sort": "stars", "order": "desc", "per_page": limit},
            headers=HEADERS, timeout=15,
        ).json()
        for r in resp.get("items", []):
            items.append({
                "source": "GitHub Trending",
                "title": f"{r['full_name']} ({r['stargazers_count']} stars)",
                "url": r["html_url"],
                "summary": (r.get("description") or "")[:300],
                "published": r.get("created_at", ""),
            })
    except Exception as e:
        print(f"[WARN] GitHub search failed: {e}")
    return items


def _fetch_rss(feeds: list[tuple[str, str]], per_feed: int = 6) -> list[dict]:
    items = []
    for name, url in feeds:
        try:
            feed = feedparser.parse(url)
            for entry in feed.entries[:per_feed]:
                summary = getattr(entry, "summary", "") or getattr(entry, "description", "")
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


def _collect_weekly_archive(root_dir: Path) -> list[dict]:
    archive_dir = root_dir / "data" / "archive"
    if not archive_dir.exists():
        return []
    files = sorted(archive_dir.glob("*.json"), reverse=True)[:10]
    records = []
    for fp in files:
        try:
            records.append(json.loads(fp.read_text(encoding="utf-8")))
        except Exception:
            pass
    return records


def collect_daily_news(report_type: str = "daily_ai_github", root_dir: Path | None = None) -> list[dict]:
    if report_type == "weekly_reflection":
        root = root_dir or Path(__file__).resolve().parent.parent
        archive = _collect_weekly_archive(root)
        if archive:
            print(f"[INFO] Loaded {len(archive)} archived reports for weekly reflection.")
            return archive
        report_type = "daily_ai_github"

    raw = []
    if report_type == "daily_ai_github":
        raw.extend(_fetch_github_trending(8))
        raw.extend(_fetch_hacker_news(12))
    elif report_type == "daily_hot_events":
        raw.extend(_fetch_hacker_news(6))
    raw.extend(_fetch_rss(FEEDS_BY_TYPE.get(report_type, FEEDS_BY_TYPE["daily_ai_github"]), per_feed=6))

    seen = set()
    combined = []
    for item in raw:
        key = str(item.get("title", "")).lower()[:60]
        if key and key not in seen:
            seen.add(key)
            combined.append(item)
    print(f"[INFO] [{report_type}] Collected {len(combined)} unique items.")
    return combined
