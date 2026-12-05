"""
广播级多层编曲暗黑科技 BGM + 章节玻璃提示音 + 自动人声闪避混音引擎
1. 若仓库 assets/bgm/ 目录下放有自定义 .mp3/.wav，自动优先循环使用；
2. 否则自动合成三层编曲的电影级科技氛围配乐：
   - Layer 1: 温暖低频 Sub-bass 稳住底盘
   - Layer 2: 宽广立体声四和弦电影氛围 Pad (Dm9 -> Bbmaj7 -> Fmaj7 -> Csus2)
   - Layer 3: 轻柔五声音阶科技玻璃琶音点缀（低音量，不抢人声）
3. 混音时通过 FFmpeg sidechaincompress 实现说话自动闪避 + -16 LUFS 广播级响度标准化。
"""
import math
import struct
import subprocess
import wave
from pathlib import Path


def generate_studio_bgm(out_wav: Path, loop_seconds: int = 32, sr: int = 44100) -> Path:
    """合成 32 秒无缝循环的三层编曲电影级暗黑科技 BGM"""
    chords = [
        # (sub_bass, pad_freqs, arp_notes)
        (73.42, [146.83, 220.00, 261.63, 329.63], [587.33, 659.25, 880.00, 659.25]),  # Dm9
        (58.27, [116.54, 174.61, 220.00, 293.66], [466.16, 587.33, 698.46, 587.33]),  # Bbmaj7
        (87.31, [174.61, 220.00, 261.63, 329.63], [523.25, 659.25, 783.99, 659.25]),  # Fmaj7
        (65.41, [130.81, 196.00, 220.00, 293.66], [523.25, 587.33, 783.99, 587.33]),  # C6/9
    ]
    chord_dur = loop_seconds / len(chords)
    step_dur = 0.5  # 120 BPM 八分音符感柔和脉冲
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

            # 平滑和弦包络
            env = 1.0
            if local_t < 1.0:
                env = local_t / 1.0
            elif local_t > chord_dur - 1.0:
                env = (chord_dur - local_t) / 1.0

            # 缓慢呼吸感立体声 LFO
            lfo_l = 0.80 + 0.20 * math.sin(two_pi * 0.125 * t)
            lfo_r = 0.80 + 0.20 * math.cos(two_pi * 0.125 * t)

            # Layer 1: Sub-bass
            sub = 0.26 * math.sin(two_pi * sub_f * t) * env

            # Layer 2: 宽立体声氛围 Pad
            pad_l = 0.0
            pad_r = 0.0
            for i, f in enumerate(pad_freqs):
                w = 0.16 if i < 2 else 0.11
                pad_l += w * math.sin(two_pi * f * t)
                pad_r += w * math.sin(two_pi * (f * 1.003) * t + 0.5 * i)
            pad_l *= env * lfo_l
            pad_r *= env * lfo_r

            # Layer 3: 轻柔科技感玻璃琶音（每 0.5s 轻点一次，柔和指数衰减）
            step_idx = int(local_t // step_dur)
            step_t = local_t % step_dur
            arp_f = arp_notes[step_idx % len(arp_notes)]
            arp_env = math.exp(-step_t * 6.5) * (1.0 - math.exp(-step_t * 140.0))
            arp_sig = 0.095 * math.sin(two_pi * arp_f * t) * arp_env
            pan = 0.65 if (step_idx % 2 == 0) else 0.35

            s_l = max(-0.95, min(0.95, (sub + pad_l + arp_sig * pan) * 0.52))
            s_r = max(-0.95, min(0.95, (sub + pad_r + arp_sig * (1.0 - pan)) * 0.52))
            buf += struct.pack("<hh", int(s_l * 32767), int(s_r * 32767))
            if len(buf) >= 44100 * 4:
                wf.writeframes(buf)
                buf.clear()
        if buf:
            wf.writeframes(buf)

    # 温暖低通 + 电影空间混响
    subprocess.run([
        "ffmpeg", "-y", "-i", str(raw_wav),
        "-af", "lowpass=f=1800,aecho=0.8:0.88:55|105:0.28|0.18",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(out_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    raw_wav.unlink(missing_ok=True)
    return out_wav


def generate_transition_chime(out_wav: Path, sr: int = 48000) -> Path:
    """生成 0.45 秒高级玻璃感章节转场提示音（柔和双音和弦）"""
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


def mix_bgm_with_voice(voice_wav: Path, out_wav: Path, assets_bgm_dir: Path, work_dir: Path) -> Path:
    """将人声与三层 BGM 混音（48kHz 立体声 + 自动人声闪避 + -16 LUFS 标准化）"""
    custom_files = []
    if assets_bgm_dir.exists():
        custom_files = sorted(
            [p for p in assets_bgm_dir.iterdir() if p.suffix.lower() in {".mp3", ".wav", ".m4a", ".flac"}]
        )

    if custom_files:
        bgm_source = custom_files[0]
        print(f"[BGM] Using custom track: {bgm_source.name}")
    else:
        bgm_source = work_dir / "studio_tech_bgm.wav"
        generate_studio_bgm(bgm_source)
        print(f"[BGM] Generated 3-layer studio tech BGM: {bgm_source.name}")

    cmd = [
        "ffmpeg", "-y",
        "-i", str(voice_wav),
        "-stream_loop", "-1", "-i", str(bgm_source),
        "-filter_complex",
        "[0:a]aresample=48000,aformat=channel_layouts=stereo,asplit=2[v_main][v_sc];"
        "[1:a]aresample=48000,aformat=channel_layouts=stereo,volume=0.11[bgm_raw];"
        "[bgm_raw][v_sc]sidechaincompress=threshold=0.018:ratio=5:attack=30:release=380[bgm_duck];"
        "[v_main][bgm_duck]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
        "loudnorm=I=-16:TP=-1.5:LRA=11[aout]",
        "-map", "[aout]",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
        str(out_wav),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"[BGM] Mixed 48kHz audio with studio auto-ducking -> {out_wav.name}")
    return out_wav
