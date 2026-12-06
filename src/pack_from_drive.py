"""
纯美化打包 + 直传 YouTube 引擎（零外部 AI API Key！）
从 Google Drive 的 `daily-video-inbox` 目录拉取 Gemini 当天生成的分集素材：
- 优先使用 Gemini 原生双人自然对话音频（NotebookLM 同源真人感）+ 真实实拍照片 (real_*.jpg)
- 混合架构：
  1. 剪辑前：调用云电脑本地 ffmpeg-skill (silence.py --speech-aware) 智能剪除多余拖沓静音，拉紧口播节奏
  2. 核心渲染：原生去 AI 味极简电影感动态剪辑引擎（Glass and Alloy 高潮 BGM + 专属无缝片头/极简片尾 + 干净白字实时字幕）
  3. 上传前：调用 ffmpeg-skill (check.py --platform youtube + look.py --tiles 3x2) 零重编码合规质检并留存 6 格审片图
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

import shutil
from cinema_engine import render_cinema_video, probe_dur, generate_youtube_thumbnail
from upload_youtube import upload_to_youtube

FFMPEG_SKILL_DIR = Path.home() / ".claude/skills/ffmpeg-skill/scripts"


def _run_ffmpeg_skill(script_name: str, args: list[str]) -> tuple[bool, str]:
    script = FFMPEG_SKILL_DIR / script_name
    if not script.exists():
        print(f"[FFMPEG-SKILL] {script} not found; skipping optional step.")
        return False, ""
    cmd = ["python3", str(script)] + args
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        out = (res.stdout or "").strip()
        if res.returncode == 0:
            print(f"[FFMPEG-SKILL] {script_name} OK: {out[:240]}")
            return True, out
        print(f"[FFMPEG-SKILL] {script_name} WARN (rc={res.returncode}): {(res.stderr or out)[:240]}")
        return False, out
    except Exception as e:
        print(f"[FFMPEG-SKILL] {script_name} skipped due to error: {e}")
        return False, ""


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


def _merge_plans_and_voice(ep_files: list[Path], work_dir: Path) -> tuple[dict, Path]:
    from tts_engine import synthesize_all_segments

    merged_plan = None
    all_topics = []
    audio_segments = []

    for ep_idx, ep_file in enumerate(ep_files, 1):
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
            audio_segments.append(norm_w)

    merged_plan["topics"] = all_topics

    if not audio_segments:
        print("[TTS] No external native WAV found in Drive inbox; falling back to edge-tts.")
        voice_wav, _, _ = synthesize_all_segments(merged_plan, work_dir)
    else:
        print(f"[TTS] Merging {len(audio_segments)} native natural-voice audio segments.")
        concat_txt = work_dir / "ext_audio_concat.txt"
        concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in audio_segments), encoding="utf-8")
        voice_wav = work_dir / "ext_voice_48k.wav"
        subprocess.run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(voice_wav),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # 卡口 1：用 ffmpeg-skill silence.py 智能剪掉多余拖沓静音，拉紧口播节奏
    tight_wav = work_dir / "voice_tight_48k.wav"
    ok, _ = _run_ffmpeg_skill("silence.py", [str(voice_wav), "-o", str(tight_wav), "--speech-aware", "--overwrite", "--json-brief"])
    if ok and tight_wav.exists() and tight_wav.stat().st_size > 100_000:
        voice_wav = tight_wav

    return merged_plan, voice_wav



def _cleanup_old_build_cache(build_tmp_root: Path, keep_days: int = 3):
    """仅在 YouTube 上传成功后自动清理超过 keep_days 天的旧渲染缓存，防止 20G 持久盘爆满。"""
    if not build_tmp_root.exists():
        return
    cutoff = datetime.datetime.now().timestamp() - keep_days * 86400
    removed = 0
    for child in build_tmp_root.iterdir():
        if child.is_dir() and child.name.startswith("pack_"):
            try:
                if child.stat().st_mtime < cutoff:
                    shutil.rmtree(child, ignore_errors=True)
                    removed += 1
            except Exception:
                pass
    if removed:
        print(f"[CLEANUP] Removed {removed} build_tmp folder(s) older than {keep_days} days.")


def main():
    root = Path(__file__).resolve().parent.parent
    track = os.environ.get("PACK_TRACK", "daily").strip()
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")
    date_tag = os.environ.get("PACK_DATE", today)

    work_dir = root / "build_tmp" / f"pack_{track}_{date_tag}"
    inbox_dir = work_dir / "inbox"
    inbox_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = work_dir / f"{track}_{date_tag}_cinema_HQ.mp4"

    drive = _get_drive_service()
    root_folder = _find_folder(drive, "daily-video-inbox")
    if not root_folder:
        print("[INFO] Google Drive folder 'daily-video-inbox' not found yet. Exiting cleanly.")
        return

    sub_name = f"{date_tag}" if track == "daily" else f"{track}-{date_tag}"
    target_folder = _find_folder(drive, sub_name, parent_id=root_folder) or root_folder

    res = drive.files().list(
        q=f"'{target_folder}' in parents and trashed=false",
        fields="files(id, name, mimeType)",
        orderBy="name",
        pageSize=100,
    ).execute()
    files = res.get("files", [])
    # 绿灯门禁：大管家指令为第一位，必须有 READY_TO_PACK.json（或手动 FORCE_PACK=true）才允许打包，严防半成品抢跑
    has_greenlight = any(f["name"] == "READY_TO_PACK.json" for f in files)
    if not has_greenlight and os.environ.get("FORCE_PACK", "").lower() != "true":
        print(f"[GATE] Waiting for Master Orchestrator green-light (READY_TO_PACK.json not found in {sub_name}). Exiting cleanly.")
        return

    plan_files = [f for f in files if f["name"].endswith("_plan.json")]
    if not plan_files:
        print(f"[INFO] No queued *_plan.json found for {track} ({date_tag}). Nothing to pack.")
        return

    downloaded_plans = []
    real_photos = []
    shot_videos = []
    for f in files:
        name = f["name"]
        if name.endswith(("_plan.json", ".wav", ".mp3", ".mp4", ".png", ".jpg", ".jpeg", ".webp")):
            dest = inbox_dir / name
            _download_file(drive, f["id"], dest)
            if name.endswith("_plan.json"):
                downloaded_plans.append(dest)
            elif name.lower().endswith(".mp4"):
                shot_videos.append(dest)
            elif name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                real_photos.append(dest)

    downloaded_plans.sort()
    real_photos.sort()
    print(f"[PACK] Downloaded {len(downloaded_plans)} plan(s) and {len(real_photos)} real photo(s) for {sub_name}.")

    merged_plan, voice_wav = _merge_plans_and_voice(downloaded_plans, work_dir)
    bgm_mp3 = root / "assets/bgm/glass_and_alloy.mp3"
    shot_videos.sort()
    reuse_existing = os.environ.get("REUSE_EXISTING_MP4", "").lower() == "true"
    chapters = []
    if reuse_existing and out_mp4.exists() and out_mp4.stat().st_size > 1_000_000:
        print(f"[REUSE] Reusing already-rendered MP4 for QA/publish: {out_mp4}")
    else:
        chapters = render_cinema_video(merged_plan, voice_wav, real_photos, bgm_mp3, out_mp4, work_dir, track=track, shot_videos=shot_videos)

    # 卡口 2：终审自检官采样 — YouTube 12/12 合规质检 + 高密度 4x3（12 格）审片接触表
    data_dir = root / "data" / "archive"
    data_dir.mkdir(parents=True, exist_ok=True)
    check_ok, check_summary = _run_ffmpeg_skill("check.py", [str(out_mp4), "--platform", "youtube", "--json-brief"])
    look_png = data_dir / f"{date_tag}_{track}_look.png"
    _run_ffmpeg_skill("look.py", [str(out_mp4), "--tiles", "4x3", "-o", str(look_png), "--overwrite", "--json-brief"])
    thumb_jpg = generate_youtube_thumbnail(merged_plan, real_photos[0] if real_photos else None, work_dir / 'thumbnail.jpg')

    # 卡口 3：终审自检官 + 大管家双签发布门禁（APPROVED_TO_PUBLISH.json），未签发绝不上传！
    has_publish_signoff = any(f["name"] == "APPROVED_TO_PUBLISH.json" for f in files) or os.environ.get("FORCE_PUBLISH", "").lower() == "true"
    if not has_publish_signoff:
        staging_record = {
            "status": "AWAITING_INSPECTOR_AND_BUTLER_APPROVAL",
            "track": track,
            "date": date_tag,
            "parts_merged": len(downloaded_plans),
            "real_photos_used": len(real_photos),
            "title": merged_plan.get("episode_title"),
            "staged_mp4": str(out_mp4),
            "duration_minutes": round(probe_dur(out_mp4) / 60, 1),
            "ffmpeg_skill_check_ok": check_ok,
            "ffmpeg_skill_check_summary": check_summary[:500],
            "look_sheet": look_png.name if look_png.exists() else None,
            "staged_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "next_action": "Final Output QA Inspector & Master Orchestrator inspect 4x3 look_sheet + check_ok; sign APPROVED_TO_PUBLISH.json in Drive and re-run with reuse_existing=true to publish.",
        }
        (data_dir / f"{date_tag}_{track}_qa_staging.json").write_text(
            json.dumps(staging_record, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"[QA GATE HOLD] Rendered MP4 & 4x3 look sheet staged for Final Output QA Inspector + Master Orchestrator review. Upload blocked until APPROVED_TO_PUBLISH.json is signed.")
        return

    youtube_url = upload_to_youtube(out_mp4, merged_plan, chapters, thumb_path=thumb_jpg)
    _cleanup_old_build_cache(root / 'build_tmp', keep_days=3)
    print(f"[PACK DONE] Dual-approved & uploaded cinema HQ {track} video to YouTube: {youtube_url}")

    record = {
        "track": track,
        "date": date_tag,
        "parts_merged": len(downloaded_plans),
        "real_photos_used": len(real_photos),
        "title": merged_plan.get("episode_title"),
        "youtube_url": youtube_url,
        "duration_minutes": round(probe_dur(out_mp4) / 60, 1),
        "ffmpeg_skill_check_ok": check_ok,
        "ffmpeg_skill_check_summary": check_summary[:300],
        "look_sheet": look_png.name if look_png.exists() else None,
        "dual_qa_approved": True,
        "completed_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    (data_dir / f"{date_tag}_{track}_packed.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()

