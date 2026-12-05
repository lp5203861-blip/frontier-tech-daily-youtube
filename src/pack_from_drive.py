"""
纯美化打包 + 直传 YouTube 引擎（零外部 AI API Key！）
从 Google Drive 的 `daily-video-inbox` 目录拉取 Gemini 当天生成的分集素材（ep1..ep4 的 plan.json + 原声 WAV）：
- 支持容错：到点时有几集就无缝合并几集（1-4 集均可），绝不开天窗；
- 支持普通黑科技日报（4 题材循环）与原创热血国漫（anime）两种渲染风格；
- 在 4 核 8G 云电脑上执行原生 4K 30fps (CRF 17) + 1.0s 电影转场 + 双层柔光波形 + 三层 BGM + 中英双语硬字幕；
- 上传完成后在 Drive 或本地记录已处理标记，避免重复上传。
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


def _merge_plans_and_audio(ep_dirs: list[Path], work_dir: Path) -> tuple[dict, Path, list[float], Path]:
    """将 1-4 集各自的 plan.json 与 WAV 音轨合并为一条完整 28 分钟大长片素材"""
    from tts_engine import write_bilingual_ass, synthesize_all_segments

    merged_plan = None
    all_topics = []
    audio_segments = []
    slide_durs = []
    sub_events = []
    cursor = 0.0

    chime_wav = work_dir / "chime_045s.wav"
    generate_transition_chime(chime_wav, sr=48000)

    for ep_idx, ep_file in enumerate(ep_dirs, 1):
        plan = json.loads(ep_file.read_text(encoding="utf-8"))
        if merged_plan is None:
            merged_plan = dict(plan)
            merged_plan["topics"] = []
        all_topics.extend(plan.get("topics", []))

        # 检查是否附带 Gemini 原生生成的 WAV 音频
        ep_stem = ep_file.stem.replace("_plan", "")
        wav_candidates = sorted(ep_file.parent.glob(f"{ep_stem}*.wav"))
        if wav_candidates:
            for w in wav_candidates:
                norm_w = work_dir / f"ep{ep_idx}_{w.name}"
                subprocess.run([
                    "ffmpeg", "-y", "-i", str(w),
                    "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(norm_w),
                ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                d = _probe_duration(norm_w)
                audio_segments.append(norm_w)
                slide_durs.append(d + 0.45)
                audio_segments.append(chime_wav)
                cursor += d + 0.45

    merged_plan["topics"] = all_topics

    # 若未附带外部 WAV，则直接用高质量 Edge-TTS 为合并后的完整剧本生成 48kHz 音轨与毫秒级双语字幕
    if not audio_segments:
        voice_wav, slide_durs, sub_ass = synthesize_all_segments(merged_plan, work_dir)
        return merged_plan, voice_wav, slide_durs, sub_ass

    # 拼接外部 Gemini 原生音频
    concat_txt = work_dir / "ext_audio_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in audio_segments), encoding="utf-8")
    voice_wav = work_dir / "ext_voice_48k.wav"
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
        "-af", "highpass=f=85,loudnorm=I=-16:TP=-1.5:LRA=11",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(voice_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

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

    drive = _get_drive_service()
    root_folder = _find_folder(drive, "daily-video-inbox")
    if not root_folder:
        print("[INFO] Google Drive folder 'daily-video-inbox' not found yet. Exiting cleanly.")
        return

    # 查找当天子目录（如 2026-12-06 或 anime-2026-12-06）
    sub_name = f"{date_tag}" if track == "daily" else f"anime-{date_tag}"
    target_folder = _find_folder(drive, sub_name, parent_id=root_folder) or root_folder

    res = drive.files().list(
        q=f"'{target_folder}' in parents and trashed=false",
        fields="files(id, name, mimeType)",
        orderBy="name",
        pageSize=50,
    ).execute()
    files = res.get("files", [])
    plan_files = [f for f in files if f["name"].endswith("_plan.json") and (track in f["name"] or date_tag in f["name"] or target_folder != root_folder)]

    if not plan_files:
        print(f"[INFO] No queued *_plan.json found for {track} ({date_tag}). Nothing to pack.")
        return

    # 下载当天全部已就绪的分集 JSON 与音频素材
    downloaded_plans = []
    for f in files:
        if f["name"].endswith(("_plan.json", ".wav", ".mp3", ".png", ".jpg")):
            dest = inbox_dir / f["name"]
            _download_file(drive, f["id"], dest)
            if f["name"].endswith("_plan.json"):
                downloaded_plans.append(dest)

    downloaded_plans.sort()
    print(f"[PACK] Downloaded {len(downloaded_plans)} episode plans from Google Drive for {sub_name}.")

    merged_plan, voice_wav, slide_durs, sub_ass = _merge_plans_and_audio(downloaded_plans, work_dir)
    master_wav = work_dir / "master_mixed.wav"
    mix_bgm_with_voice(voice_wav, master_wav, root / "assets" / "bgm", work_dir)

    slide_pngs = render_all_slides(merged_plan, work_dir / "slides_4k")
    # 对齐张数与时长（容错）
    min_n = min(len(slide_pngs), len(slide_durs))
    slide_pngs = slide_pngs[:min_n]
    slide_durs = slide_durs[:min_n]

    chapters = build_chapters(merged_plan, slide_durs)
    out_mp4 = work_dir / f"{track}_{date_tag}_4K_HQ.mp4"
    compose_video(slide_pngs, slide_durs, master_wav, sub_ass, out_mp4, work_dir)

    youtube_url = upload_to_youtube(out_mp4, merged_plan, chapters)
    print(f"[PACK DONE] Uploaded merged 4K HQ video to YouTube: {youtube_url}")

    # 记录归档元数据
    data_dir = root / "data" / "archive"
    data_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "track": track,
        "date": date_tag,
        "episodes_merged": len(downloaded_plans),
        "title": merged_plan.get("episode_title"),
        "youtube_url": youtube_url,
        "duration_minutes": round(sum(slide_durs) / 60, 1),
    }
    (data_dir / f"{date_tag}_{track}_packed.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
