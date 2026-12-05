"""
无版权暗黑科技氛围 BGM 生成与混音模块：
1. 若仓库 assets/bgm/ 目录下放入了你自己的 .mp3/.wav 音频，自动优先循环使用；
2. 若未放自定义音频，自动合成一段温暖低沉的暗黑科技环境铺底音乐（Dm9 -> Bbmaj7 -> Fmaj7 -> C6 柔和合成器 Pad），
   并自动通过 FFmpeg sidechaincompress 人声闪避混音，保证 100% 无 YouTube 版权风险且不抢人声。
"""
import math
import struct
import subprocess
import wave
from pathlib import Path


def generate_ambient_pad(out_wav: Path, loop_seconds: int = 32, sr: int = 44100) -> Path:
    """生成 32 秒无缝循环的温暖暗黑科技环境 Pad（无刺耳高频，适合长播客铺底）"""
    # 柔和的现代科技感四和弦进行（Hz）：Dm9, Bbmaj7, Fmaj7, Asus2
    chords = [
        [73.42, 146.83, 220.00, 261.63, 329.63],   # Dm9
        [58.27, 116.54, 174.61, 220.00, 293.66],   # Bbmaj7
        [87.31, 174.61, 220.00, 261.63, 329.63],   # Fmaj7
        [55.00, 110.00, 164.81, 220.00, 246.94],   # Asus2
    ]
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
            # 每个和弦柔和淡入淡出，避免切换咔哒声
            env = 1.0
            if local_t < 1.2:
                env = local_t / 1.2
            elif local_t > chord_dur - 1.2:
                env = (chord_dur - local_t) / 1.2
            # 缓慢呼吸感 LFO
            lfo_l = 0.78 + 0.22 * math.sin(two_pi * 0.125 * t)
            lfo_r = 0.78 + 0.22 * math.cos(two_pi * 0.125 * t)

            val_l = 0.0
            val_r = 0.0
            freqs = chords[c_idx]
            for i, f in enumerate(freqs):
                w = 0.30 if i == 0 else (0.20 if i == 1 else 0.14)
                # 轻微左右声道失谐制造宽广空间感
                val_l += w * math.sin(two_pi * f * t)
                val_r += w * math.sin(two_pi * (f * 1.0025) * t + 0.4 * i)

            s_l = max(-0.95, min(0.95, val_l * env * lfo_l * 0.45))
            s_r = max(-0.95, min(0.95, val_r * env * lfo_r * 0.45))
            buf += struct.pack("<hh", int(s_l * 32767), int(s_r * 32767))
            if len(buf) >= 44100 * 4:
                wf.writeframes(buf)
                buf.clear()
        if buf:
            wf.writeframes(buf)

    # 低通滤波 + 轻微空气感混响，让声音更像 Apple Keynote 背景铺底
    subprocess.run([
        "ffmpeg", "-y", "-i", str(raw_wav),
        "-af", "lowpass=f=680,aecho=0.8:0.85:60|110:0.25|0.18",
        "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(out_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    raw_wav.unlink(missing_ok=True)
    return out_wav


def mix_bgm_with_voice(voice_wav: Path, out_wav: Path, assets_bgm_dir: Path, work_dir: Path) -> Path:
    """将人声与 BGM 混音（人声清晰优先，BGM 自动闪避低电平铺底）"""
    custom_files = []
    if assets_bgm_dir.exists():
        custom_files = sorted(
            [p for p in assets_bgm_dir.iterdir() if p.suffix.lower() in {".mp3", ".wav", ".m4a", ".flac"}]
        )

    if custom_files:
        bgm_source = custom_files[0]
        print(f"[BGM] Using custom track: {bgm_source.name}")
    else:
        bgm_source = work_dir / "ambient_tech_bgm.wav"
        generate_ambient_pad(bgm_source)
        print(f"[BGM] Generated royalty-free ambient tech pad: {bgm_source.name}")

    # 循环 BGM 并压低至约 -22 dB，结合 sidechaincompress 实现说话时自动闪避
    cmd = [
        "ffmpeg", "-y",
        "-i", str(voice_wav),
        "-stream_loop", "-1", "-i", str(bgm_source),
        "-filter_complex",
        "[0:a]asplit=2[v_main][v_sc];"
        "[1:a]aresample=44100,aformat=channel_layouts=stereo,volume=0.095[bgm_raw];"
        "[bgm_raw][v_sc]sidechaincompress=threshold=0.02:ratio=4:attack=35:release=350[bgm_duck];"
        "[v_main][bgm_duck]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
        "loudnorm=I=-16:TP=-1.5:LRA=11[aout]",
        "-map", "[aout]",
        "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le",
        str(out_wav),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"[BGM] Mixed final audio with auto-ducking -> {out_wav.name}")
    return out_wav
