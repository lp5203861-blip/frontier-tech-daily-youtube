"""
广播级多层编曲 BGM + 章节玻璃提示音 + 自动人声闪避混音引擎
支持两套专属曲风：
- style="tech"  : 暗黑极简科技氛围三层编曲（Sub-bass + 立体声电影 Pad + 玻璃琶音）
- style="anime" : 国风热血史诗燃曲三层编曲（五声调式 D minor 史诗低音 + 战鼓低频脉冲 + 古风五声拨弦律动）
若对应的自定义目录（assets/bgm 或 assets/bgm_anime）放有你的 .mp3/.wav（如 Google Flow 原创配乐），自动优先使用！
"""
import math
import struct
import subprocess
import wave
from pathlib import Path


def generate_studio_bgm(out_wav: Path, loop_seconds: int = 32, sr: int = 44100, style: str = "tech") -> Path:
    if style == "anime":
        # 国风五声热血史诗进行（D 小调五声：D F G A C）：Dm -> Bb -> C -> Dm 热血推进感
        chords = [
            (73.42, [146.83, 220.00, 293.66, 349.23], [587.33, 698.46, 880.00, 783.99, 698.46, 587.33, 523.25, 587.33]),
            (58.27, [116.54, 174.61, 233.08, 293.66], [466.16, 587.33, 698.46, 587.33, 523.25, 466.16, 440.00, 466.16]),
            (65.41, [130.81, 196.00, 261.63, 329.63], [523.25, 659.25, 783.99, 880.00, 783.99, 659.25, 587.33, 523.25]),
            (73.42, [146.83, 220.00, 293.66, 440.00], [587.33, 880.00, 783.99, 698.46, 587.33, 698.46, 880.00, 1174.66]),
        ]
        step_dur = 0.25  # 更紧凑的 120 BPM 十六分/八分热血拨弦律动
    else:
        chords = [
            (73.42, [146.83, 220.00, 261.63, 329.63], [587.33, 659.25, 880.00, 659.25]),
            (58.27, [116.54, 174.61, 220.00, 293.66], [466.16, 587.33, 698.46, 587.33]),
            (87.31, [174.61, 220.00, 261.63, 329.63], [523.25, 659.25, 783.99, 659.25]),
            (65.41, [130.81, 196.00, 220.00, 293.66], [523.25, 587.33, 783.99, 587.33]),
        ]
        step_dur = 0.5

    chord_dur = loop_seconds / len(chords)
    total_samples = int(loop_seconds * sr)

    raw_wav = out_wav.with_suffix(".raw.wav")
    with wave.open(str(raw_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)

        buf = bytearray()
        two_pi = 2.0 * math.pi
        for n in range(total_samples):
            t = n / sr
            c_idx = int(t // chord_dur) % len(chords)
            local_t = t % chord_dur
            sub_f, pad_freqs, arp_notes = chords[c_idx]

            env = 1.0
            if local_t < 0.8:
                env = local_t / 0.8
            elif local_t > chord_dur - 0.8:
                env = (chord_dur - local_t) / 0.8

            lfo_l = 0.82 + 0.18 * math.sin(two_pi * 0.125 * t)
            lfo_r = 0.82 + 0.18 * math.cos(two_pi * 0.125 * t)

            # Layer 1: Sub-bass (+ 动漫模式加史诗低音战鼓脉冲)
            sub = 0.28 * math.sin(two_pi * sub_f * t) * env
            drum = 0.0
            if style == "anime":
                beat_t = t % 0.5
                drum_freq = 95.0 * math.exp(-beat_t * 14.0) + 42.0
                drum = 0.24 * math.sin(two_pi * drum_freq * beat_t) * math.exp(-beat_t * 9.5)

            # Layer 2: 宽立体声氛围弦乐 Pad
            pad_l = 0.0
            pad_r = 0.0
            for i, f in enumerate(pad_freqs):
                w = 0.16 if i < 2 else 0.11
                pad_l += w * math.sin(two_pi * f * t)
                pad_r += w * math.sin(two_pi * (f * 1.0035) * t + 0.5 * i)
            pad_l *= env * lfo_l
            pad_r *= env * lfo_r

            # Layer 3: 科技玻璃琶音 / 国风古筝拨弦律动
            step_idx = int(local_t // step_dur)
            step_t = local_t % step_dur
            arp_f = arp_notes[step_idx % len(arp_notes)]
            decay = 9.0 if style == "anime" else 6.5
            arp_env = math.exp(-step_t * decay) * (1.0 - math.exp(-step_t * 180.0))
            if style == "anime":
                # 叠加二次谐波模拟拨弦明亮度
                arp_sig = (0.11 * math.sin(two_pi * arp_f * t) + 0.045 * math.sin(two_pi * arp_f * 2.0 * t)) * arp_env
            else:
                arp_sig = 0.095 * math.sin(two_pi * arp_f * t) * arp_env
            pan = 0.68 if (step_idx % 2 == 0) else 0.32

            s_l = max(-0.95, min(0.95, (sub + drum + pad_l + arp_sig * pan) * 0.52))
            s_r = max(-0.95, min(0.95, (sub + drum + pad_r + arp_sig * (1.0 - pan)) * 0.52))
            buf += struct.pack("<hh", int(s_l * 32767), int(s_r * 32767))
            if len(buf) >= 44100 * 4:
                wf.writeframes(buf)
                buf.clear()
        if buf:
            wf.writeframes(buf)

    lp_freq = "2600" if style == "anime" else "1800"
    subprocess.run([
        "ffmpeg", "-y", "-i", str(raw_wav),
        "-af", f"lowpass=f={lp_freq},aecho=0.8:0.88:55|105:0.30|0.20",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(out_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    raw_wav.unlink(missing_ok=True)
    return out_wav


def generate_transition_chime(out_wav: Path, sr: int = 48000) -> Path:
    """生成 0.45 秒高级玻璃感章节转场提示音"""
    dur = 0.45
    total = int(dur * sr)
    two_pi = 2.0 * math.pi
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        buf = bytearray()
        for n in range(total):
            t = n / sr
            env = math.exp(-t * 8.5) * (1.0 - math.exp(-t * 220.0))
            sig = (0.55 * math.sin(two_pi * 587.33 * t) + 0.45 * math.sin(two_pi * 880.0 * t)) * env * 0.16
            val = int(max(-0.95, min(0.95, sig)) * 32767)
            buf += struct.pack("<hh", val, val)
        wf.writeframes(buf)
    return out_wav


def mix_bgm_with_voice(
    voice_wav: Path,
    out_wav: Path,
    assets_bgm_dir: Path,
    work_dir: Path,
    style: str = "tech",
) -> Path:
    """将人声与 BGM 混音（48kHz 立体声 + 自动人声闪避 + -16 LUFS 标准化）"""
    custom_files = []
    if assets_bgm_dir.exists():
        custom_files = sorted(
            [p for p in assets_bgm_dir.iterdir() if p.suffix.lower() in {".mp3", ".wav", ".m4a", ".flac"}]
        )

    if custom_files:
        bgm_source = custom_files[0]
        print(f"[BGM:{style}] Using custom track: {bgm_source.name}")
    else:
        bgm_source = work_dir / f"studio_{style}_bgm.wav"
        generate_studio_bgm(bgm_source, style=style)
        print(f"[BGM:{style}] Generated 3-layer studio {style} BGM: {bgm_source.name}")

    vol = "0.14" if style == "anime" else "0.11"
    cmd = [
        "ffmpeg", "-y",
        "-i", str(voice_wav),
        "-stream_loop", "-1", "-i", str(bgm_source),
        "-filter_complex",
        f"[0:a]aresample=48000,aformat=channel_layouts=stereo,asplit=2[v_main][v_sc];"
        f"[1:a]aresample=48000,aformat=channel_layouts=stereo,volume={vol}[bgm_raw];"
        "[bgm_raw][v_sc]sidechaincompress=threshold=0.018:ratio=5:attack=30:release=380[bgm_duck];"
        "[v_main][bgm_duck]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
        "loudnorm=I=-16:TP=-1.5:LRA=11[aout]",
        "-map", "[aout]",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
        str(out_wav),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"[BGM:{style}] Mixed 48kHz audio with studio auto-ducking -> {out_wav.name}")
    return out_wav
