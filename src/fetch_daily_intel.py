#!/usr/bin/env python3
"""
W5: 云电脑 lp 轻量化每日情报快照脚本（美股核心半导体/AI标的 + GitHub 每日热门开源项目）
纯 Python stdlib，零外部依赖，唤醒窗口用 ionice -c 3 顺手跑完并原子写入 data/intel/YYYY-MM-DD_intel.json。
"""
from __future__ import annotations

import datetime
import json
import os
import re
import urllib.request
from pathlib import Path

UA = "Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
TICKERS = ["NVDA", "SOXX", "TSM", "AMD", "AVGO", "^TNX"]


def _fetch_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json,text/html"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def fetch_market_quotes() -> list[dict]:
    out = []
    for sym in TICKERS:
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(sym)}?interval=1d&range=5d"
            data = json.loads(_fetch_text(url))
            meta = data["chart"]["result"][0]["meta"]
            price = meta.get("regularMarketPrice")
            prev = meta.get("chartPreviousClose") or meta.get("previousClose")
            chg_pct = round(((price - prev) / prev) * 100.0, 2) if (price and prev) else None
            out.append({
                "symbol": sym,
                "price": round(float(price), 2) if price is not None else None,
                "prev_close": round(float(prev), 2) if prev is not None else None,
                "change_pct": chg_pct,
                "currency": meta.get("currency", "USD"),
            })
        except Exception as e:
            out.append({"symbol": sym, "error": str(e)[:80]})
    return out


def fetch_github_trending() -> list[dict]:
    repos = []
    try:
        html = _fetch_text("https://github.com/trending?since=daily", timeout=15)
        for m in re.finditer(r'<h2[^>]*class="h3 lh-condensed"[^>]*>.*?href="/([^"]+)"', html, re.S):
            slug = m.group(1).strip()
            if "/" in slug and slug not in [r["repo"] for r in repos]:
                repos.append({"repo": slug, "url": f"https://github.com/{slug}"})
            if len(repos) >= 10:
                break
    except Exception as e:
        repos.append({"error": str(e)[:80]})
    return repos



def _load_prev_quotes(out_dir: Path) -> tuple[str | None, dict[str, dict]]:
    snaps = sorted(out_dir.glob("*_intel.json"), reverse=True)
    for sp in snaps:
        try:
            d = json.loads(sp.read_text(encoding="utf-8"))
            qmap = {q["symbol"]: q for q in (d.get("market_quotes") or []) if q.get("price") is not None}
            if qmap:
                return d.get("date_cst"), qmap
        except Exception:
            pass
    return None, {}


def main():
    root = Path(__file__).resolve().parent.parent
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")
    out_dir = root / "data" / "intel"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{today}_intel.json"

    prev_date, prev_map = _load_prev_quotes(out_dir)
    quotes = fetch_market_quotes()
    for i, q in enumerate(quotes):
        if q.get("price") is None and q.get("symbol") in prev_map:
            fb = dict(prev_map[q["symbol"]])
            fb["carried_from_date"] = prev_date
            quotes[i] = fb
    snapshot = {
        "date_cst": today,
        "captured_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "market_quotes": quotes,
        "github_trending_top10": fetch_github_trending(),
    }
    tmp = out_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, out_path)
    print(f"[INTEL] Saved daily snapshot -> {out_path} ({len(snapshot['market_quotes'])} tickers, {len(snapshot['github_trending_top10'])} repos)")


if __name__ == "__main__":
    main()
