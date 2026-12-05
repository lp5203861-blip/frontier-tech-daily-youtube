"""
双人中文 AI 语音合成 + 毫秒级中英双语 ASS 字幕生成模块
按句合成 Edge-TTS 语音并记录精确时间轴，输出：
1) 标准化人声主音轨 master_voice.wav
2) 4K 专属排版的中英双语 subtitles.ass（中文粗白 + 英文青灰，底部半透明胶囊底）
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


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _esc_ass(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", " ").strip()


def write_bilingual_ass(events: list[dict], out_ass: Path):
    """生成 4K (3840x2160) 影视级中英双语 ASS 字幕文件"""
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 3840
PlayResY: 2160
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: ZH,Noto Sans CJK SC,58,&H00F8FAFC,&H0038BDF8,&H00070A0F,&HA8070A0F,-1,0,0,0,100,100,1,0,3,12,0,2,180,180,256,1
Style: EN,Noto Sans CJK SC,38,&H00CBD5E1,&H0038BDF8,&H00070A0F,&H96070A0F,0,0,0,0,100,100,0.5,0,3,8,0,2,220,220,192,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    for ev in events:
        st = _fmt_ass_time(ev["start"])
        ed = _fmt_ass_time(ev["end"])
        spk = ev["speaker"]
        zh = _esc_ass(f"{spk}：{ev['zh']}")
        en = _esc_ass(ev.get("en", ""))
        lines.append(f"Dialogue: 1,{st},{ed},ZH,{spk},0,0,0,,{zh}")
        if en:
            lines.append(f"Dialogue: 0,{st},{ed},EN,{spk},0,0,0,,{en}")
    out_ass.write_text("\n".join(lines), encoding="utf-8")
    print(f"[SUB] Wrote bilingual 4K ASS subtitles ({len(events)} turns) -> {out_ass.name}")


def synthesize_all_segments(plan: dict, work_dir: Path) -> tuple[Path, list[float], Path]:
    """
    返回: (voice_wav, per_slide_durations, subtitles_ass)
    """
    tmp_dir = work_dir / "tts_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    segments_turns = [plan["intro_dialogue"]]
    for t in plan["topics"]:
        segments_turns.append(t["dialogue_news"])
        segments_turns.append(t["dialogue_insight"])
    segments_turns.append(plan["outro_dialogue"])

    silence_wav = tmp_dir / "silence_04s.wav"
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-t", "0.4", "-i", "anullsrc=r=44100:cl=stereo",
        "-c:a", "pcm_s16le", str(silence_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    concat_files = []
    slide_durs = []
    sub_events = []

    async def _run_all():
        cursor = 0.0
        for s_idx, turns in enumerate(segments_turns, 1):
            seg_start = cursor
            for t_idx, turn in enumerate(turns):
                text = turn.get("text", "").strip()
                if not text:
                    continue
                speaker = turn.get("speaker", "陆远")
                voice = VOICE_MAP.get(speaker, VOICE_MAP["陆远"])
                part_mp3 = tmp_dir / f"s{s_idx:02d}_t{t_idx:03d}.mp3"
                part_wav = tmp_dir / f"s{s_idx:02d}_t{t_idx:03d}.wav"
                await _synth_turn(text, voice, part_mp3)
                subprocess.run([
                    "ffmpeg", "-y", "-i", str(part_mp3),
                    "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(part_wav),
                ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                dur = _probe_duration(part_wav)
                concat_files.append(part_wav)
                sub_events.append({
                    "start": cursor,
                    "end": cursor + dur,
                    "speaker": speaker,
                    "zh": text,
                    "en": turn.get("en", "").strip(),
                })
                cursor += dur

            if s_idx < len(segments_turns):
                concat_files.append(silence_wav)
                cursor += 0.4

            slide_dur = cursor - seg_start
            slide_durs.append(slide_dur)
            print(f"[TTS] Slide {s_idx:02d}: {slide_dur:.2f}s")

    asyncio.run(_run_all())

    master_list = tmp_dir / "master_concat.txt"
    master_list.write_text(
        "\n".join(f"file '{p.resolve()}'" for p in concat_files),
        encoding="utf-8",
    )

    raw_voice = work_dir / "voice_raw.wav"
    voice_wav = work_dir / "voice_norm.wav"
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(master_list),
        "-c:a", "pcm_s16le", str(raw_voice),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    subprocess.run([
        "ffmpeg", "-y", "-i", str(raw_voice),
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(voice_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    sub_ass = work_dir / "subtitles.ass"
    write_bilingual_ass(sub_events, sub_ass)
    print(f"[TTS] Voice track complete: {sum(slide_durs)/60:.1f} min")
    return voice_wav, slide_durs, sub_ass
