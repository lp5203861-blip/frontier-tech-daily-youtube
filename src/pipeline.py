"""
端到端每日自动化流水线入口：
抓取新闻 -> Gemini 编剧与分镜 -> 双人 TTS -> 黑科技 1080p 渲染与合成 -> 上传 YouTube -> 落盘最新元数据
"""
import os
import json
from pathlib import Path

from fetch_news import collect_daily_news
from generate_script import generate_briefing_plan
from tts_engine import synthesize_all_segments
from render_slides import render_all_slides
from build_video import build_chapters, compose_video
from upload_youtube import upload_to_youtube


def main():
    root = Path(__file__).resolve().parent.parent
    work_dir = root / "build_tmp"
    data_dir = root / "data"
    archive_dir = data_dir / "archive"
    work_dir.mkdir(parents=True, exist_ok=True)
    archive_dir.mkdir(parents=True, exist_ok=True)

    target_minutes = int(os.environ.get("TARGET_MINUTES", "35"))
    skip_upload = os.environ.get("SKIP_UPLOAD", "false").lower() == "true"

    news_items = collect_daily_news()
    plan = generate_briefing_plan(news_items, target_minutes=target_minutes)

    master_wav, final_mp3, slide_durs = synthesize_all_segments(plan, work_dir)
    slide_pngs = render_all_slides(plan, work_dir / "slides")
    chapters = build_chapters(plan, slide_durs)

    out_mp4 = work_dir / f"frontier_tech_{plan['date'].replace('.', '')}.mp4"
    compose_video(slide_pngs, slide_durs, master_wav, out_mp4, work_dir)

    youtube_url = ""
    if not skip_upload:
        youtube_url = upload_to_youtube(out_mp4, plan, chapters)
    else:
        print("[INFO] SKIP_UPLOAD=true, skipping YouTube upload.")

    record = {
        "date": plan["date"],
        "title": plan["episode_title"],
        "subtitle": plan["episode_subtitle"],
        "duration_minutes": round(sum(slide_durs) / 60, 1),
        "youtube_url": youtube_url,
        "chapters": [{"time": ts, "title": t} for ts, t in chapters],
        "topics": [
            {
                "headline": t["headline"],
                "source_name": t["source_name"],
                "source_url": t["source_url"],
                "insights": t["insights"],
                "advice": t["advice"],
            }
            for t in plan["topics"]
        ],
    }

    (data_dir / "latest.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    (archive_dir / f"{plan['date'].replace('.', '-')}.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[DONE] Daily pipeline finished. Metadata saved to data/latest.json")


if __name__ == "__main__":
    main()
