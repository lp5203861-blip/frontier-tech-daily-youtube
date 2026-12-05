"""
1080p 视频合成模块（FFmpeg）
支持 30-60 分钟长片高速编码：按页分段生成视频流并拼接，叠加底部青蓝色实时音频波形，
同时输出 YouTube 章节时间戳（00:00 格式）。
"""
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
    chapters.append((_fmt_ts(t), "今日总结与预告"))
    return chapters


def compose_video(
    slide_pngs: list[Path],
    slide_durations: list[float],
    master_wav: Path,
    out_mp4: Path,
    work_dir: Path,
) -> Path:
    """
    采用 concat demuxer 拼接静止帧（内存极低、60 分钟在 2 核 CPU 上仅需约 5 分钟）
    并叠加底部实时音频波形，输出 1080p H.264 MP4。
    """
    vlist = work_dir / "slides_concat.txt"
    lines = []
    for p, dur in zip(slide_pngs, slide_durations):
        lines.append(f"file '{p.resolve()}'")
        lines.append(f"duration {dur:.3f}")
    # FFmpeg concat demuxer 要求最后一张图重复一次以保留时长
    lines.append(f"file '{slide_pngs[-1].resolve()}'")
    vlist.write_text("\n".join(lines), encoding="utf-8")

    cmd = [
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0", "-i", str(vlist),
        "-i", str(master_wav),
        "-filter_complex",
        "[0:v]fps=20,format=yuv420p,setsar=1[bg];"
        "[1:a]showwaves=s=1736x64:mode=cline:rate=20:colors=0x38BDF8@0.85,format=rgba[wave];"
        "[bg][wave]overlay=x=92:y=924:shortest=1,format=yuv420p[vout]",
        "-map", "[vout]",
        "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
        "-shortest",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True)
    size_mb = out_mp4.stat().st_size / (1024 * 1024)
    print(f"[VIDEO] Built {out_mp4.name} ({size_mb:.1f} MB)")
    return out_mp4
