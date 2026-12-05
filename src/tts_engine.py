"""
双人中文 AI 语音合成 + 毫秒级 4K 中英双语 ASS 字幕 + 章节玻璃提示音合成模块
优化：
- 角色差异化语速与声线质感（陆远沉稳磁性，苏晴清亮灵动）
- 说话人切换自动插入 0.16s 自然接话气口，避免生硬粘连
- 切换新页面时自动插入轻柔玻璃感提示音（Chime），增强节目听觉层次
"""
import asyncio
import subprocess
from pathlib import Path
import edge_tts
from bgm_engine import generate_transition_chime

VOICE_PROFILES = {
    "陆远": {"voice": "zh-CN-YunxiNeural", "rate": "+3%", "pitch": "-2Hz"},
    "苏晴": {"voice": "zh-CN-XiaoxiaoNeural", "rate": "+6%", "pitch": "+1Hz"},
}


async def _synth_turn(text: str, speaker: str, out_path: Path):
    prof = VOICE_PROFILES.get(speaker, VOICE_PROFILES["陆远"])
    communicate = edge_tts.Communicate(
        text=text, voice=prof["voice"], rate=prof["rate"], pitch=prof["pitch"]
    )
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
    tmp_dir = work_dir / "tts_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    segments_turns = [plan["intro_dialogue"]]
    for t in plan["topics"]:
        segments_turns.append(t["dialogue_news"])
        segments_turns.append(t["dialogue_insight"])
    segments_turns.append(plan["outro_dialogue"])

    # 生成 0.16s 自然换人气口 & 0.45s 章节玻璃提示音
    breath_wav = tmp_dir / "breath_016s.wav"
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-t", "0.16", "-i", "anullsrc=r=48000:cl=stereo",
        "-c:a", "pcm_s16le", str(breath_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    chime_wav = tmp_dir / "chime_045s.wav"
    generate_transition_chime(chime_wav, sr=48000)

    concat_files = []
    slide_durs = []
    sub_events = []

    async def _run_all():
        cursor = 0.0
        for s_idx, turns in enumerate(segments_turns, 1):
            seg_start = cursor
            prev_speaker = None
            for t_idx, turn in enumerate(turns):
                text = turn.get("text", "").strip()
                if not text:
                    continue
                speaker = turn.get("speaker", "陆远")
                if prev_speaker and prev_speaker != speaker:
                    concat_files.append(breath_wav)
                    cursor += 0.16
                prev_speaker = speaker

                part_mp3 = tmp_dir / f"s{s_idx:02d}_t{t_idx:03d}.mp3"
                part_wav = tmp_dir / f"s{s_idx:02d}_t{t_idx:03d}.wav"
                await _synth_turn(text, speaker, part_mp3)
                subprocess.run([
                    "ffmpeg", "-y", "-i", str(part_mp3),
                    "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(part_wav),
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
                concat_files.append(chime_wav)
                cursor += 0.45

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
        "-af", "highpass=f=85,loudnorm=I=-16:TP=-1.5:LRA=11",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(voice_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    sub_ass = work_dir / "subtitles.ass"
    write_bilingual_ass(sub_events, sub_ass)
    print(f"[TTS] 48kHz voice track complete: {sum(slide_durs)/60:.1f} min")
    return voice_wav, slide_durs, sub_ass
