"""
4K UHD 30fps 电影级转场视频合成模块（FFmpeg 分段零 OOM 架构）
特性：
- 原生 3840x2160 @ 30fps
- 每页切换自动生成 0.8 秒电影级 30fps xfade 转场（smoothleft / dissolve / smoothup / fade）
- 分段预渲染后无损拼接，彻底避免长视频多流同帧爆内存（适合 GitHub Actions 免费云端机）
- 叠加 30fps 丝滑实时青蓝音频波形 + 4K 中英双语硬字幕 + 自动闪避 BGM
"""
import os
import subprocess
from pathlib import Path

TRANSITIONS = ["smoothleft", "dissolve", "smoothup", "fade", "smoothleft", "dissolve"]


def _fmt_ts(seconds: float) -> str:
    sec = int(round(seconds))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def build_chapters(plan: dict, slide_durations: list[float]) -> list[tuple[str, str]]:
    chapters = [(_fmt_ts(0), "开场导览")]
    t = slide_durations[0]
    idx = 1
    for i, topic in enumerate(plan.get("topics", []), 1):
        chapters.append((_fmt_ts(t), f"{i:02d}｜{topic.get('short_title', '前沿动态')}"))
        t += slide_durations[idx]
        idx += 1
        chapters.append((_fmt_ts(t), f"{i:02d} 见解与建议｜{topic.get('short_title', '')}"))
        t += slide_durations[idx]
        idx += 1
    chapters.append((_fmt_ts(t), "本期总结与预告"))
    return chapters


def compose_video(
    slide_pngs: list[Path],
    slide_durations: list[float],
    master_wav: Path,
    subtitles_ass: Path,
    out_mp4: Path,
    work_dir: Path,
) -> Path:
    fps = int(os.environ.get("VIDEO_FPS", "30"))
    fade_dur = 0.8
    seg_dir = work_dir / "video_segs_30fps"
    seg_dir.mkdir(parents=True, exist_ok=True)

    piece_files = []
    n = len(slide_pngs)

    for i, (png, dur) in enumerate(zip(slide_pngs, slide_durations)):
        has_next = i < n - 1
        body_dur = max(0.5, dur - fade_dur) if has_next else max(0.5, dur)

        # 1. 静态主体段（极速编码，30fps）
        body_mp4 = seg_dir / f"body_{i:02d}.mp4"
        subprocess.run([
            "ffmpeg", "-y",
            "-loop", "1", "-framerate", str(fps), "-t", f"{body_dur:.3f}", "-i", str(png),
            "-vf", "format=yuv420p,setsar=1",
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "stillimage", "-crf", "18",
            "-r", str(fps), "-an", str(body_mp4),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        piece_files.append(body_mp4)

        # 2. 电影级 0.8s xfade 转场段（仅 24 帧，低内存极速渲染）
        if has_next:
            nxt_png = slide_pngs[i + 1]
            tr_name = TRANSITIONS[i % len(TRANSITIONS)]
            tr_mp4 = seg_dir / f"trans_{i:02d}.mp4"
            subprocess.run([
                "ffmpeg", "-y",
                "-loop", "1", "-framerate", str(fps), "-t", f"{fade_dur:.3f}", "-i", str(png),
                "-loop", "1", "-framerate", str(fps), "-t", f"{fade_dur:.3f}", "-i", str(nxt_png),
                "-filter_complex",
                f"[0:v]format=yuv420p,setsar=1[a];[1:v]format=yuv420p,setsar=1[b];"
                f"[a][b]xfade=transition={tr_name}:duration={fade_dur:.3f}:offset=0,format=yuv420p[v]",
                "-map", "[v]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                "-r", str(fps), "-an", str(tr_mp4),
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            piece_files.append(tr_mp4)

    # 3. 无损串联基础 4K 30fps 视频流
    concat_txt = seg_dir / "pieces_concat.txt"
    concat_txt.write_text(
        "\n".join(f"file '{p.resolve()}'" for p in piece_files),
        encoding="utf-8",
    )
    base_video = seg_dir / "base_4k_30fps.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
        "-c", "copy", str(base_video),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # 4. 终混：叠加 30fps 实时青蓝波形 + 硬烧录 4K 中英双语 ASS 字幕 + 混音音轨
    ass_escaped = (
        str(subtitles_ass.resolve())
        .replace("\\", "/")
        .replace(":", "\\:")
        .replace("'", "\\'")
    )
    cmd = [
        "ffmpeg", "-y",
        "-i", str(base_video),
        "-i", str(master_wav),
        "-filter_complex",
        f"[1:a]showwaves=s=3472x76:mode=cline:rate={fps}:colors=0x38BDF8@0.85,format=rgba[wave];"
        f"[0:v][wave]overlay=x=184:y=1984:shortest=1[with_wave];"
        f"[with_wave]ass=filename='{ass_escaped}',format=yuv420p[vout]",
        "-map", "[vout]",
        "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-r", str(fps),
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        "-shortest",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True)
    size_mb = out_mp4.stat().st_size / (1024 * 1024)
    print(f"[VIDEO 4K 30FPS] Built {out_mp4.name} (3840x2160@{fps}fps, {size_mb:.1f} MB)")
    return out_mp4
