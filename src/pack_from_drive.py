"""
纯美化打包 + 直传 YouTube 引擎 v9.1（零外部 AI API Key · 双卡口自检 · 本地资产镜像 · 15秒质检切片）：
- W3: 在 [QA GATE HOLD] 自动输出 15 秒 1080p60 (<4 MB) 动效质检试看切片 + EBU R128 响度审计 + 声画毫秒同步偏差表
- W4: 自动增量镜像 Google Drive `AI-Video-BGM-Pool` 与仓库 SFX 到 `/data/assets/` 本地秒读
- W6: 渲染前后自动执行 `/data` 75% 空间红线守卫
- L5: 所有质检 JSON 均走原子落盘 (atomic_write_json)
"""
from __future__ import annotations

import datetime
import io
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

from cinema_engine import (
    atomic_write_json,
    enforce_disk_guard,
    generate_youtube_thumbnail,
    generate_youtube_thumbnail_pair,
    probe_dur,
    render_cinema_video,
)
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
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = drive.files().get_media(fileId=file_id)
    with io.FileIO(str(dest), "wb") as fh:
        downloader = MediaIoBaseDownload(fh, req)
        done = False
        while not done:
            _, done = downloader.next_chunk()


def _sync_local_assets(drive, root: Path) -> dict:
    """W4: 将 Drive `AI-Video-BGM-Pool` 与仓库 `assets/sfx/` 增量镜像到 `/data/assets/` 本地库。"""
    assets_base = Path("/data/assets") if (Path("/data").exists() and os.access("/data", os.W_OK)) else (root / "build_tmp" / "local_assets")
    bgm_dir = assets_base / "bgm"
    sfx_dir = assets_base / "sfx"
    bgm_dir.mkdir(parents=True, exist_ok=True)
    sfx_dir.mkdir(parents=True, exist_ok=True)

    synced_sfx = 0
    repo_sfx = root / "assets" / "sfx"
    if repo_sfx.exists():
        for f in repo_sfx.glob("*.wav"):
            dst = sfx_dir / f.name
            if not dst.exists() or dst.stat().st_size != f.stat().st_size:
                shutil.copy2(f, dst)
                synced_sfx += 1

    synced_bgm = 0
    try:
        pool_id = _find_folder(drive, "AI-Video-BGM-Pool")
        if pool_id:
            subs = drive.files().list(
                q=f"'{pool_id}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false",
                fields="files(id, name)",
                pageSize=20,
            ).execute().get("files", [])
            for sub in subs:
                sub_dir = bgm_dir / sub["name"]
                sub_dir.mkdir(parents=True, exist_ok=True)
                tracks = drive.files().list(
                    q=f"'{sub['id']}' in parents and trashed=false",
                    fields="files(id, name, size)",
                    pageSize=50,
                ).execute().get("files", [])
                for tr in tracks:
                    if not tr["name"].lower().endswith((".mp3", ".wav", ".m4a")):
                        continue
                    dst = sub_dir / tr["name"]
                    expected_sz = int(tr.get("size") or 0)
                    if dst.exists() and (expected_sz == 0 or dst.stat().st_size == expected_sz):
                        continue
                    _download_file(drive, tr["id"], dst)
                    synced_bgm += 1
    except Exception as e:
        print(f"[ASSETS] Optional Drive BGM mirror skipped: {e}")

    print(f"[ASSETS] Local mirror ready at {assets_base} (new_bgm={synced_bgm}, new_sfx={synced_sfx})", flush=True)
    return {"assets_base": str(assets_base), "new_bgm": synced_bgm, "new_sfx": synced_sfx}


def _measure_ebur128(media_path: Path) -> dict:
    """W3/W4: 采集精确的 EBU R128 集成响度 (LUFS) 与真峰值 (dBTP)。"""
    try:
        res = subprocess.run(
            ["ffmpeg", "-hide_banner", "-i", str(media_path), "-af", "ebur128=peak=true", "-f", "null", "-"],
            capture_output=True, text=True, timeout=180,
        )
        stderr = res.stderr or ""
        i_matches = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", stderr)
        tp_matches = re.findall(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", stderr)
        return {
            "integrated_lufs": float(i_matches[-1]) if i_matches else None,
            "true_peak_dbtp": float(tp_matches[-1]) if tp_matches else None,
        }
    except Exception as e:
        print(f"[AUDIO QA] ebur128 failed: {e}")
        return {"integrated_lufs": None, "true_peak_dbtp": None}


def _generate_qa_preview_clip(out_mp4: Path, preview_mp4: Path, work_dir: Path) -> bool:
    """W3: 切出 15 秒 1080p60 轻量化质检试看切片 (<4 MB)：0-5s片头 + 中段5s转场 + 结尾5s收尾。"""
    try:
        dur = probe_dur(out_mp4)
        if dur < 16.0:
            starts = [0.0]
            seg_durs = [min(dur, 15.0)]
        else:
            mid = max(5.5, dur * 0.50 - 2.5)
            end_st = max(mid + 5.5, dur - 5.2)
            starts = [0.0, mid, end_st]
            seg_durs = [5.0, 5.0, 5.0]

        parts: list[Path] = []
        for i, (st, sd) in enumerate(zip(starts, seg_durs)):
            p = work_dir / f"qa_prev_{i}.mp4"
            subprocess.run([
                "ffmpeg", "-y", "-ss", f"{st:.2f}", "-t", f"{sd:.2f}", "-i", str(out_mp4),
                "-vf", "scale=1920:1080:flags=lanczos", "-r", "60",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
                "-maxrate", "1800k", "-bufsize", "3600k", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
                str(p),
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            parts.append(p)

        lst = work_dir / "qa_prev_concat.txt"
        lst.write_text("\n".join(f"file '{p.resolve()}'" for p in parts), encoding="utf-8")
        tmp_prev = preview_mp4.with_suffix(".tmp.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
            "-c", "copy", "-movflags", "+faststart", str(tmp_prev),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.replace(tmp_prev, preview_mp4)
        sz_mb = round(preview_mp4.stat().st_size / (1024 * 1024), 2)
        print(f"[QA PREVIEW] Generated 15s 1080p60 QA preview -> {preview_mp4.name} ({sz_mb} MB)", flush=True)
        return True
    except Exception as e:
        print(f"[QA PREVIEW] Failed: {e}")
        return False


def _merge_plans_and_voice(ep_files: list[Path], work_dir: Path) -> tuple[dict, Path]:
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
        raise RuntimeError("[HARD GATE] No native dual-host MP3/WAV audio found in Drive inbox! edge-tts fallback is permanently disabled.")
    else:
        print(f"[TTS] Merging {len(audio_segments)} native natural-voice audio segments.")
        concat_txt = work_dir / "ext_audio_concat.txt"
        concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in audio_segments), encoding="utf-8")
        voice_wav = work_dir / "ext_voice_48k.wav"
        subprocess.run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(voice_wav),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    tight_wav = work_dir / "voice_tight_48k.wav"
    ok, _ = _run_ffmpeg_skill("silence.py", [str(voice_wav), "-o", str(tight_wav), "--speech-aware", "--overwrite", "--json-brief"])
    if ok and tight_wav.exists() and tight_wav.stat().st_size > 100_000:
        voice_wav = tight_wav

    return merged_plan, voice_wav




def _prune_old_archive_previews(data_dir: Path, keep_latest: int = 3, keep_days: int = 7):
    """防 Git 仓库膨胀：自动清理超过 keep_days 天且非最新 keep_latest 期的预览切片。"""
    previews = sorted(data_dir.glob("*_qa_preview.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    cutoff = datetime.datetime.now().timestamp() - keep_days * 86400
    for old_p in previews[keep_latest:]:
        try:
            if old_p.stat().st_mtime < cutoff:
                old_p.unlink(missing_ok=True)
                print(f"[ARCHIVE PRUNE] Removed stale QA preview: {old_p.name}")
        except Exception:
            pass


def _cleanup_old_build_cache(build_tmp_root: Path, keep_days: int = 3):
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
    date_tag = (os.environ.get("PACK_DATE") or "").strip() or today

    work_dir = root / "build_tmp" / f"pack_{track}_{date_tag}"
    inbox_dir = work_dir / "inbox"
    inbox_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = work_dir / f"{track}_{date_tag}_cinema_HQ.mp4"

    # W6: 启动前先巡检 /data 75% 红线
    cache_root = Path("/data/cache") if Path("/data").exists() else (work_dir / "_local_cache")
    enforce_disk_guard(cache_root, max_pct=75.0, keep_days=3)

    drive = _get_drive_service()
    asset_sync_info = _sync_local_assets(drive, root)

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
    if merged_plan.get("use_theme_bgm"):
        bible_p = root / "config" / "prompt_style_bible.json"
        if bible_p.exists():
            try:
                th_cfg = (json.loads(bible_p.read_text(encoding="utf-8")).get("themes") or {}).get(merged_plan.get("theme") or "", {})
                pool_sub = th_cfg.get("bgm_pool_folder")
                if pool_sub:
                    cands = sorted((Path(asset_sync_info["assets_base"]) / "bgm" / pool_sub).glob("*.mp3"))
                    if cands:
                        bgm_mp3 = cands[0]
                        print(f"[BGM] Selected theme-matched BGM: {bgm_mp3.name}")
            except Exception:
                pass
    shot_videos.sort()
    reuse_existing = os.environ.get("REUSE_EXISTING_MP4", "").lower() == "true"
    chapters = []
    if reuse_existing and out_mp4.exists() and out_mp4.stat().st_size > 1_000_000:
        print(f"[REUSE] Reusing already-rendered MP4 for QA/publish: {out_mp4}")
    else:
        chapters = render_cinema_video(merged_plan, voice_wav, real_photos, bgm_mp3, out_mp4, work_dir, track=track, shot_videos=shot_videos)

    # 卡口 2：终审自检官全套采样 — 12/12 合规 + 4x3 12格图 + W3 15秒动效切片 + EBU R128 + 声画同步偏差表
    data_dir = root / "data" / "archive"
    data_dir.mkdir(parents=True, exist_ok=True)
    _prune_old_archive_previews(data_dir, keep_latest=3, keep_days=7)
    check_ok, check_summary = _run_ffmpeg_skill("check.py", [str(out_mp4), "--platform", "youtube", "--json-brief"])
    look_png = data_dir / f"{date_tag}_{track}_look.png"
    _run_ffmpeg_skill("look.py", [str(out_mp4), "--tiles", "4x3", "-o", str(look_png), "--overwrite", "--json-brief"])
    preview_mp4 = data_dir / f"{date_tag}_{track}_qa_preview.mp4"
    preview_ok = _generate_qa_preview_clip(out_mp4, preview_mp4, work_dir)
    ebur_stats = _measure_ebur128(out_mp4)
    sync_audit_path = work_dir / "sync_audit.json"
    sync_audit = json.loads(sync_audit_path.read_text(encoding="utf-8")) if sync_audit_path.exists() else {}
    thumb_a = data_dir / f"{date_tag}_{track}_thumb_A.jpg"
    thumb_b = data_dir / f"{date_tag}_{track}_thumb_B.jpg"
    generate_youtube_thumbnail_pair(merged_plan, real_photos[0] if real_photos else None, thumb_a, thumb_b)
    thumb_variant = os.environ.get("THUMB_VARIANT", "A").strip().upper()
    signoff_file = next((f for f in files if f["name"] == "APPROVED_TO_PUBLISH.json"), None)
    if signoff_file:
        try:
            signoff_dst = inbox_dir / "APPROVED_TO_PUBLISH.json"
            _download_file(drive, signoff_file["id"], signoff_dst)
            s_data = json.loads(signoff_dst.read_text(encoding="utf-8"))
            if str(s_data.get("thumb_variant") or "").strip().upper() in ("A", "B"):
                thumb_variant = str(s_data["thumb_variant"]).strip().upper()
        except Exception:
            pass
    thumb_jpg = thumb_b if thumb_variant == "B" else thumb_a

    # 卡口 3：终审自检官 + 大管家双签发布门禁（APPROVED_TO_PUBLISH.json），未签发绝不上传！
    has_publish_signoff = any(f["name"] == "APPROVED_TO_PUBLISH.json" for f in files) or os.environ.get("FORCE_PUBLISH", "").lower() == "true"
    if not has_publish_signoff:
        staging_record = {
            "engine": "v9.1_4k60_10bit_turbo",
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
            "ebur128": ebur_stats,
            "sync_audit": sync_audit,
            "local_assets_mirror": asset_sync_info,
            "look_sheet": look_png.name if look_png.exists() else None,
            "qa_preview_mp4": preview_mp4.name if preview_ok and preview_mp4.exists() else None,
            "thumb_A_editorial": thumb_a.name if thumb_a.exists() else None,
            "thumb_B_data_shock": thumb_b.name if thumb_b.exists() else None,
            "staged_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "next_action": "Final Output QA Inspector & Master Orchestrator inspect 4x3 look_sheet + 15s qa_preview_mp4 + sync_audit + ebur128; sign APPROVED_TO_PUBLISH.json in Drive and re-run with reuse_existing=true to publish.",
        }
        atomic_write_json(data_dir / f"{date_tag}_{track}_qa_staging.json", staging_record)
        print("[QA GATE HOLD] Staged MP4 + 4x3 look sheet + 15s 1080p60 QA preview + sync/ebur128 audits. Upload blocked until APPROVED_TO_PUBLISH.json is signed.")
        return

    dur_min = round(probe_dur(out_mp4) / 60, 1)
    youtube_url = upload_to_youtube(out_mp4, merged_plan, chapters, thumb_path=thumb_jpg)
    _cleanup_old_build_cache(root / "build_tmp", keep_days=0)
    shutil.rmtree(work_dir, ignore_errors=True)
    shutil.rmtree(cache_root / "scenes", ignore_errors=True)
    (cache_root / "scenes").mkdir(parents=True, exist_ok=True)
    enforce_disk_guard(cache_root, max_pct=70.0, keep_days=1)
    print(f"[PACK DONE] Dual-approved & uploaded cinema HQ {track} video to YouTube: {youtube_url}")

    record = {
        "engine": "v9.1_4k60_10bit_turbo",
        "track": track,
        "date": date_tag,
        "parts_merged": len(downloaded_plans),
        "real_photos_used": len(real_photos),
        "title": merged_plan.get("episode_title"),
        "youtube_url": youtube_url,
        "duration_minutes": dur_min,
        "ffmpeg_skill_check_ok": check_ok,
        "ffmpeg_skill_check_summary": check_summary[:300],
        "ebur128": ebur_stats,
        "sync_audit": sync_audit,
        "look_sheet": look_png.name if look_png.exists() else None,
        "qa_preview_mp4": preview_mp4.name if preview_ok and preview_mp4.exists() else None,
        "dual_qa_approved": True,
        "completed_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    atomic_write_json(data_dir / f"{date_tag}_{track}_packed.json", record)


if __name__ == "__main__":
    main()
