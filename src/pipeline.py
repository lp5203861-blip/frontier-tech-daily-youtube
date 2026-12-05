"""
端到端多赛道 4K 自动化流水线入口（按 REPORT_TYPE 独立运行、独立产出 YouTube 4K 视频）：
抓取一手信源 -> Gemini 双语编剧与分镜 -> 双人 TTS + 中英双语字幕 -> 自动闪避 BGM 混音 -> 4K 黑科技视频合成 -> 直传 YouTube
"""
import os
import json
from pathlib import Path

from fetch_news import collect_daily_news
from generate_script import generate_briefing_plan
from tts_engine import synthesize_all_segments
from bgm_engine import mix_bgm_with_voice
from render_slides import render_all_slides
from build_video import build_chapters, compose_video
from upload_youtube import upload_to_youtube


def main():
    root = Path(__file__).resolve().parent.parent
    report_type = os.environ.get("REPORT_TYPE", "daily_ai_github").strip()
    target_minutes = int(os.environ.get("TARGET_MINUTES", "35"))
    skip_upload = os.environ.get("SKIP_UPLOAD", "false").lower() == "true"

    work_dir = root / "build_tmp" / report_type
    data_dir = root / "data"
    archive_dir = data_dir / "archive"
    assets_bgm_dir = root / "assets" / "bgm"
    work_dir.mkdir(parents=True, exist_ok=True)
    archive_dir.mkdir(parents=True, exist_ok=True)

    news_items = collect_daily_news(report_type=report_type, root_dir=root)
    plan = generate_briefing_plan(news_items, target_minutes=target_minutes, report_type=report_type)

    voice_wav, slide_durs, sub_ass = synthesize_all_segments(plan, work_dir)
    master_wav = work_dir / "master_mixed.wav"
    mix_bgm_with_voice(voice_wav, master_wav, assets_bgm_dir, work_dir)

    slide_pngs = render_all_slides(plan, work_dir / "slides_4k")
    chapters = build_chapters(plan, slide_durs)

    out_mp4 = work_dir / f"{report_type}_{plan['date'].replace('.', '')}_4K.mp4"
    compose_video(slide_pngs, slide_durs, master_wav, sub_ass, out_mp4, work_dir)

    youtube_url = ""
    if not skip_upload:
        youtube_url = upload_to_youtube(out_mp4, plan, chapters)
    else:
        print("[INFO] SKIP_UPLOAD=true, skipping YouTube upload.")

    record = {
        "report_type": report_type,
        "report_name": plan.get("report_name", report_type),
        "resolution": "3840x2160 (4K UHD)",
        "subtitles": "ZH+EN bilingual",
        "bgm": "auto-ducked ambient tech",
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

    (data_dir / f"latest_{report_type}.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if report_type == "daily_ai_github":
        (data_dir / "latest.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    (archive_dir / f"{plan['date'].replace('.', '-')}_{report_type}.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[DONE] [{report_type}] 4K bilingual + BGM pipeline finished.")


if __name__ == "__main__":
    main()
