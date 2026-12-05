"""
纯美化打包 + 直传 YouTube 引擎（零外部 AI API Key！）
从 Google Drive 的 `daily-video-inbox` 目录拉取 Gemini 当天生成的分集素材：
- daily 赛道：合并 1–4 集（~28 分钟）+ 科技氛围三层 BGM + 4K 30fps CRF 17；
- anime 赛道：合并上/中/下 3 篇（~21 分钟）+ 专属国风热血史诗 BGM + 4K 30fps CRF 17；
优先使用 Gemini 原生双人自然对话音频（NotebookLM 同源真人感），自动按字符权重对齐
每一页 4K 画面与中英双语 ASS 字幕；仅在缺失外置音频时回退到 edge-tts。
"""
import os
import io
import json
import datetime
import subprocess
from pathlib import Path
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

from bgm_engine import mix_bgm_with_voice, generate_transition_chime
from render_slides import render_all_slides
from build_video import build_chapters, compose_video
from upload_youtube import upload_to_youtube


def _get_drive_service():
    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=[
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/drive.readonly",
        ],
    )
    creds.refresh(Request())
    return build("drive", "v3", credentials=creds)


def _find_folder(drive, name: str, parent_id: str | None = None) -> str | None:
    q = f"name='{name}' and mimeType='application/vnd.google-apps.folder' and trashed=false"
    if parent_id:
        q += f" and '{parent_id}' in parents"
    res = drive.files().list(q=q, fields="files(id, name)", pageSize=5).execute()
    files = res.get("files", [])
    return files[0]["id"] if files else None


def _download_file(drive, file_id: str, dest: Path):
    req = drive.files().get_media(fileId=file_id)
    with io.FileIO(str(dest), "wb") as fh:
        downloader = MediaIoBaseDownload(fh, req)
        done = False
        while not done:
            _, done = downloader.next_chunk()


def _probe_duration(p: Path) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(p),
    ]).decode().strip()
    return float(out)


def _collect_slide_turns(plan: dict) -> list[list[dict]]:
    """按 render_all_slides 的页面顺序提取每一页的对话台词列表。"""
    segments = [plan.get("intro_dialogue", [])]
    for t in plan.get("topics", []):
        segments.append(t.get("dialogue_news", []))
        segments.append(t.get("dialogue_insight", []))
    segments.append(plan.get("outro_dialogue", []))
    return segments


def _align_subtitles_and_slides(
    merged_plan: dict, wav_durs: list[float], chime_sec: float = 0.45
) -> tuple[list[float], list[dict]]:
    """
    将外置高质量人声音频与所有 4K 幻灯片及双语字幕精确对齐：
    - 若外置音频段数与页面数一致，每页精准对应各自音频时长；
    - 否则按每页台词字数权重把总音频时长平滑分配给各页，再按单句字数权重生成每条中英字幕起止时间。
    """
    slide_turns = _collect_slide_turns(merged_plan)
    n_slides = len(slide_turns)
    total_audio = sum(wav_durs) + chime_sec * max(len(wav_durs) - 1, 0)

    if len(wav_durs) == n_slides:
        slide_durs = [
            d + (chime_sec if i < n_slides - 1 else 0.0)
            for i, d in enumerate(wav_durs)
        ]
    else:
        weights = [
            max(sum(len(turn.get("text", "").strip()) for turn in turns), 12)
            for turns in slide_turns
        ]
        total_w = sum(weights)
        slide_durs = [total_audio * (w / total_w) for w in weights]

    sub_events: list[dict] = []
    cursor = 0.0
    for s_idx, (turns, s_dur) in enumerate(zip(slide_turns, slide_durs)):
        valid_turns = [t for t in turns if t.get("text", "").strip()]
        if not valid_turns:
            cursor += s_dur
            continue
        speak_dur = max(s_dur - (chime_sec if s_idx < n_slides - 1 else 0.0), 1.0)
        t_weights = [max(len(t["text"].strip()), 4) for t in valid_turns]
        t_total = sum(t_weights)
        local_cur = cursor
        for t, tw in zip(valid_turns, t_weights):
            d = speak_dur * (tw / t_total)
            sub_events.append({
                "start": local_cur,
                "end": max(local_cur + d - 0.08, local_cur + 0.3),
                "speaker": t.get("speaker", "陆远"),
                "zh": t["text"].strip(),
                "en": t.get("en", "").strip(),
            })
            local_cur += d
        cursor += s_dur

    return slide_durs, sub_events


def _merge_plans_and_audio(ep_dirs: list[Path], work_dir: Path) -> tuple[dict, Path, list[float], Path]:
    from tts_engine import write_bilingual_ass, synthesize_all_segments

    merged_plan = None
    all_topics = []
    audio_segments = []
    wav_durs = []

    chime_wav = work_dir / "chime_045s.wav"
    generate_transition_chime(chime_wav, sr=48000)

    for ep_idx, ep_file in enumerate(ep_dirs, 1):
        plan = json.loads(ep_file.read_text(encoding="utf-8"))
        if merged_plan is None:
            merged_plan = dict(plan)
            merged_plan["topics"] = []
        all_topics.extend(plan.get("topics", []))

        ep_stem = ep_file.stem.replace("_plan", "")
        wav_candidates = sorted(
            list(ep_file.parent.glob(f"{ep_stem}*.wav"))
            + list(ep_file.parent.glob(f"{ep_stem}*.mp3"))
        )
        for w_idx, w in enumerate(wav_candidates, 1):
            norm_w = work_dir / f"ep{ep_idx:02d}_w{w_idx:02d}_{w.stem}.wav"
            subprocess.run([
                "ffmpeg", "-y", "-i", str(w),
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(norm_w),
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            d = _probe_duration(norm_w)
            if audio_segments:
                audio_segments.append(chime_wav)
            audio_segments.append(norm_w)
            wav_durs.append(d)

    merged_plan["topics"] = all_topics

    if not audio_segments:
        print("[TTS] No external native WAV found in Drive inbox; falling back to edge-tts.")
        voice_wav, slide_durs, sub_ass = synthesize_all_segments(merged_plan, work_dir)
        return merged_plan, voice_wav, slide_durs, sub_ass

    print(f"[TTS] Using {len(wav_durs)} external natural-voice audio file(s) (total {sum(wav_durs)/60:.1f} min)!")
    concat_txt = work_dir / "ext_audio_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in audio_segments), encoding="utf-8")
    voice_wav = work_dir / "ext_voice_48k.wav"
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
        "-af", "highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=11",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(voice_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    slide_durs, sub_events = _align_subtitles_and_slides(merged_plan, wav_durs, chime_sec=0.45)
    sub_ass = work_dir / "subtitles.ass"
    write_bilingual_ass(sub_events, sub_ass)
    return merged_plan, voice_wav, slide_durs, sub_ass


def main():
    root = Path(__file__).resolve().parent.parent
    track = os.environ.get("PACK_TRACK", "daily").strip()  # daily 或 anime
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")
    date_tag = os.environ.get("PACK_DATE", today)

    work_dir = root / "build_tmp" / f"pack_{track}_{date_tag}"
    inbox_dir = work_dir / "inbox"
    inbox_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = work_dir / f"{track}_{date_tag}_4K_HQ.mp4"

    # 若指定复用本地已渲染完成的 4K 成片，则跳过重新渲染直接补传 YouTube
    if os.environ.get("REUSE_EXISTING_MP4", "").lower() == "true" and out_mp4.exists() and out_mp4.stat().st_size > 10_000_000:
        local_plans = sorted(inbox_dir.glob("*_plan.json"))
        if local_plans:
            merged_plan = None
            all_topics = []
            for p in local_plans:
                pl = json.loads(p.read_text(encoding="utf-8"))
                if merged_plan is None:
                    merged_plan = dict(pl)
                    merged_plan["topics"] = []
                all_topics.extend(pl.get("topics", []))
            merged_plan["topics"] = all_topics
            total_sec = _probe_duration(out_mp4)
            chapters = [("00:00", "开场与本期议题总览")]
            n_topics = max(len(all_topics), 1)
            step = total_sec / (n_topics + 1)
            for idx, t in enumerate(all_topics, 1):
                s = int(idx * step)
                chapters.append((f"{s // 60:02d}:{s % 60:02d}", t.get("headline", f"议题 {idx}")[:40]))
            print(f"[PACK REUSE] Reusing existing 4K MP4 ({out_mp4.stat().st_size / 1e6:.1f} MB, {total_sec / 60:.1f} min)")
            youtube_url = upload_to_youtube(out_mp4, merged_plan, chapters)
            print(f"[PACK DONE] Uploaded merged 4K HQ {track} video to YouTube: {youtube_url}")
            data_dir = root / "data" / "archive"
            data_dir.mkdir(parents=True, exist_ok=True)
            record = {
                "track": track,
                "date": date_tag,
                "parts_merged": len(local_plans),
                "title": merged_plan.get("episode_title"),
                "youtube_url": youtube_url,
                "duration_minutes": round(total_sec / 60, 1),
            }
            (data_dir / f"{date_tag}_{track}_packed.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            return

    drive = _get_drive_service()
    root_folder = _find_folder(drive, "daily-video-inbox")
    if not root_folder:
        print("[INFO] Google Drive folder 'daily-video-inbox' not found yet. Exiting cleanly.")
        return

    sub_name = f"{date_tag}" if track == "daily" else f"anime-{date_tag}"
    target_folder = _find_folder(drive, sub_name, parent_id=root_folder) or root_folder

    res = drive.files().list(
        q=f"'{target_folder}' in parents and trashed=false",
        fields="files(id, name, mimeType)",
        orderBy="name",
        pageSize=100,
    ).execute()
    files = res.get("files", [])
    plan_files = [f for f in files if f["name"].endswith("_plan.json") and (track in f["name"] or date_tag in f["name"] or target_folder != root_folder)]

    if not plan_files:
        print(f"[INFO] No queued *_plan.json found for {track} ({date_tag}). Nothing to pack.")
        return

    downloaded_plans = []
    for f in files:
        if f["name"].endswith(("_plan.json", ".wav", ".mp3", ".png", ".jpg")):
            dest = inbox_dir / f["name"]
            _download_file(drive, f["id"], dest)
            if f["name"].endswith("_plan.json"):
                downloaded_plans.append(dest)

    downloaded_plans.sort()
    print(f"[PACK] Downloaded {len(downloaded_plans)} parts from Google Drive for {sub_name}.")

    merged_plan, voice_wav, slide_durs, sub_ass = _merge_plans_and_audio(downloaded_plans, work_dir)
    master_wav = work_dir / "master_mixed.wav"
    bgm_style = "anime" if track == "anime" else "tech"
    bgm_dir = root / ("assets/bgm_anime" if track == "anime" else "assets/bgm")
    mix_bgm_with_voice(voice_wav, master_wav, bgm_dir, work_dir, style=bgm_style)

    slide_pngs = render_all_slides(merged_plan, work_dir / "slides_4k")
    min_n = min(len(slide_pngs), len(slide_durs))
    slide_pngs = slide_pngs[:min_n]
    slide_durs = slide_durs[:min_n]

    chapters = build_chapters(merged_plan, slide_durs)
    compose_video(slide_pngs, slide_durs, master_wav, sub_ass, out_mp4, work_dir)

    youtube_url = upload_to_youtube(out_mp4, merged_plan, chapters)
    print(f"[PACK DONE] Uploaded merged 4K HQ {track} video to YouTube: {youtube_url}")

    data_dir = root / "data" / "archive"
    data_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "track": track,
        "date": date_tag,
        "parts_merged": len(downloaded_plans),
        "title": merged_plan.get("episode_title"),
        "youtube_url": youtube_url,
        "duration_minutes": round(sum(slide_durs) / 60, 1),
    }
    (data_dir / f"{date_tag}_{track}_packed.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
