"""
4K UHD (3840x2160) 视频合成模块（FFmpeg）
集成：原生 4K 黑科技视觉页 + 底部实时青蓝音频波形 + 烧录中英双语 ASS 字幕 + 自动闪避 BGM 音轨
"""
import os
import subprocess
from pathlib import Path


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
    """
    4K (3840x2160) 高效编码：12fps 兼顾丝滑动态波形与 GitHub Actions 2核 CPU 渲染速度，
    同时硬烧录 4K 矢量中英双语字幕（字迹与画面同级锐利）。
    """
    fps = int(os.environ.get("VIDEO_FPS", "12"))
    vlist = work_dir / "slides_concat.txt"
    lines = []
    for p, dur in zip(slide_pngs, slide_durations):
        lines.append(f"file '{p.resolve()}'")
        lines.append(f"duration {dur:.3f}")
    lines.append(f"file '{slide_pngs[-1].resolve()}'")
    vlist.write_text("\n".join(lines), encoding="utf-8")

    ass_escaped = (
        str(subtitles_ass.resolve())
        .replace("\\", "/")
        .replace(":", "\\:")
        .replace("'", "\\'")
    )

    cmd = [
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0", "-i", str(vlist),
        "-i", str(master_wav),
        "-filter_complex",
        f"[0:v]fps={fps},format=yuv420p,setsar=1[bg];"
        f"[1:a]showwaves=s=3472x76:mode=cline:rate={fps}:colors=0x38BDF8@0.85,format=rgba[wave];"
        f"[bg][wave]overlay=x=184:y=1984:shortest=1[with_wave];"
        f"[with_wave]ass=filename='{ass_escaped}',format=yuv420p[vout]",
        "-map", "[vout]",
        "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        "-shortest",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True)
    size_mb = out_mp4.stat().st_size / (1024 * 1024)
    print(f"[VIDEO 4K] Built {out_mp4.name} (3840x2160, {size_mb:.1f} MB)")
    return out_mp4
