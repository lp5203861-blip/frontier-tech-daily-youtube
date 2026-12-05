"""
双人中文 AI 语音合成模块（基于免费无额度限制的 Edge-TTS）
按页生成独立音轨并测量精确时长，最后拼接并进行 -16 LUFS 广播级响度标准化。
"""
import asyncio
import subprocess
from pathlib import Path
import edge_tts

VOICE_MAP = {
    "陆远": "zh-CN-YunxiNeural",     # 沉稳干练男声
    "苏晴": "zh-CN-XiaoxiaoNeural",  # 清澈自然女声
}


async def _synth_turn(text: str, voice: str, out_path: Path):
    communicate = edge_tts.Communicate(text=text, voice=voice, rate="+6%")
    await communicate.save(str(out_path))


def _probe_duration(media_path: Path) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(media_path),
    ]).decode().strip()
    return float(out)


async def _build_segment_audio(turns: list[dict], seg_path: Path, tmp_dir: Path, prefix: str) -> float:
    part_files = []
    for idx, turn in enumerate(turns):
        text = turn.get("text", "").strip()
        if not text:
            continue
        voice = VOICE_MAP.get(turn.get("speaker", "陆远"), VOICE_MAP["陆远"])
        part_mp3 = tmp_dir / f"{prefix}_t{idx:03d}.mp3"
        await _synth_turn(text, voice, part_mp3)
        part_files.append(part_mp3)

    list_file = tmp_dir / f"{prefix}_concat.txt"
    list_file.write_text(
        "\n".join(f"file '{p.resolve()}'" for p in part_files),
        encoding="utf-8",
    )
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
        "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(seg_path),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return _probe_duration(seg_path)


def synthesize_all_segments(plan: dict, work_dir: Path) -> tuple[Path, Path, list[float]]:
    """
    返回: (normalized_master_wav, final_mp3, per_slide_durations)
    幻灯片顺序：Cover -> [Topic1 News, Topic1 Insight, ...] -> Outro
    """
    tmp_dir = work_dir / "tts_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    segments_turns = [plan["intro_dialogue"]]
    for t in plan["topics"]:
        segments_turns.append(t["dialogue_news"])
        segments_turns.append(t["dialogue_insight"])
    segments_turns.append(plan["outro_dialogue"])

    seg_wavs = []
    seg_durs = []

    async def _run_all():
        for i, turns in enumerate(segments_turns, 1):
            seg_wav = tmp_dir / f"seg_{i:02d}.wav"
            dur = await _build_segment_audio(turns, seg_wav, tmp_dir, f"seg_{i:02d}")
            seg_wavs.append(seg_wav)
            seg_durs.append(dur)
            print(f"[TTS] Slide {i:02d}: {dur:.2f}s")

    asyncio.run(_run_all())

    # 拼接总音轨（每页间留 0.4s 呼吸停顿）
    silence_wav = tmp_dir / "silence_04s.wav"
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-t", "0.4", "-i", "anullsrc=r=44100:cl=stereo",
        "-c:a", "pcm_s16le", str(silence_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    concat_lines = []
    adjusted_durs = []
    for i, (w, d) in enumerate(zip(seg_wavs, seg_durs)):
        concat_lines.append(f"file '{w.resolve()}'")
        if i < len(seg_wavs) - 1:
            concat_lines.append(f"file '{silence_wav.resolve()}'")
            adjusted_durs.append(d + 0.4)
        else:
            adjusted_durs.append(d)

    master_list = tmp_dir / "master_concat.txt"
    master_list.write_text("\n".join(concat_lines), encoding="utf-8")

    raw_master = work_dir / "master_raw.wav"
    master_wav = work_dir / "master_norm.wav"
    final_mp3 = work_dir / "daily_briefing.mp3"

    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(master_list),
        "-c:a", "pcm_s16le", str(raw_master),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # 广播级响度标准化
    subprocess.run([
        "ffmpeg", "-y", "-i", str(raw_master),
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(master_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    subprocess.run([
        "ffmpeg", "-y", "-i", str(master_wav),
        "-c:a", "libmp3lame", "-b:a", "128k", str(final_mp3),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    print(f"[TTS] Master audio complete: {sum(adjusted_durs)/60:.1f} min")
    return master_wav, final_mp3, adjusted_durs
