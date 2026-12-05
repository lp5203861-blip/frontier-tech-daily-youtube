"""
电影级 4K UHD 30fps 高码率视频合成模块（CRF 17 近无损 + 48kHz 320k 音质 + 1.0s 电影级转场）
采用分段零 OOM 架构，适配 GitHub Actions 公开库无限算力，追求极致画质与通透暗部渐变。
"""
import os
import subprocess
from pathlib import Path

TRANSITIONS = ["smoothleft", "dissolve", "smoothup", "fadeblack", "smoothleft", "dissolve"]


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
    crf = os.environ.get("VIDEO_CRF", "17")          # CRF 17 近视觉无损，防止 YouTube 二压糊字/暗部色带
    preset = os.environ.get("VIDEO_PRESET", "medium") # 更精细运动与纹理压缩
    fade_dur = 1.0
    seg_dir = work_dir / "video_segs_hq"
    seg_dir.mkdir(parents=True, exist_ok=True)

    piece_files = []
    n = len(slide_pngs)

    for i, (png, dur) in enumerate(zip(slide_pngs, slide_durations)):
        has_next = i < n - 1
        body_dur = max(0.5, dur - fade_dur) if has_next else max(0.5, dur)

        # 1. 高质量静态主体段（CRF 14 近无损中间层，30fps）
        body_mp4 = seg_dir / f"body_{i:02d}.mp4"
        subprocess.run([
            "ffmpeg", "-y",
            "-loop", "1", "-framerate", str(fps), "-t", f"{body_dur:.3f}", "-i", str(png),
            "-vf", "format=yuv420p,setsar=1",
            "-c:v", "libx264", "-preset", "fast", "-tune", "stillimage", "-crf", "14",
            "-r", str(fps), "-an", str(body_mp4),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        piece_files.append(body_mp4)

        # 2. 1.0 秒 30fps 电影级转场段（smoothleft / dissolve / smoothup / fadeblack）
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
                "-c:v", "libx264", "-preset", "fast", "-crf", "14",
                "-r", str(fps), "-an", str(tr_mp4),
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            piece_files.append(tr_mp4)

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

    ass_escaped = (
        str(subtitles_ass.resolve())
        .replace("\\", "/")
        .replace(":", "\\:")
        .replace("'", "\\'")
    )

    # 3. 终混：双层柔光青蓝音频波形（主线 + 轻微高斯辉光）+ 4K 中英双语硬字幕 + 48kHz 320k 高音质
    cmd = [
        "ffmpeg", "-y",
        "-i", str(base_video),
        "-i", str(master_wav),
        "-filter_complex",
        f"[1:a]showwaves=s=3472x84:mode=cline:rate={fps}:colors=0x38BDF8@0.92,format=rgba,split=2[w_sharp][w_blur_in];"
        f"[w_blur_in]gblur=sigma=8[w_glow];"
        f"[0:v][w_glow]overlay=x=184:y=1978:shortest=1[v_g];"
        f"[v_g][w_sharp]overlay=x=184:y=1978:shortest=1[v_w];"
        f"[v_w]ass=filename='{ass_escaped}',format=yuv420p[vout]",
        "-map", "[vout]",
        "-map", "1:a",
        "-c:v", "libx264", "-preset", preset, "-crf", crf,
        "-profile:v", "high", "-level", "5.2",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-r", str(fps),
        "-ar", "48000", "-c:a", "aac", "-b:a", "320k",
        "-movflags", "+faststart",
        "-shortest",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True)
    size_mb = out_mp4.stat().st_size / (1024 * 1024)
    print(f"[VIDEO 4K HQ] Built {out_mp4.name} (3840x2160@{fps}fps, CRF={crf}, 320k AAC, {size_mb:.1f} MB)")
    return out_mp4
