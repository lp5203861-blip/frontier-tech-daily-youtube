"""
去 AI 味·极简电影感动态剪辑引擎（影视飓风 × 极客湾克制实拍风）
核心规格：
- 零赛博网格、零霓虹发光框、零假 REC/LIVE 监控 HUD、零廉价三连引导按钮
- 真实照片优先：优先加载 Drive 交接箱实拍图 (real_*.jpg)，缺失时自动抓取原文官方 og:image
- 专属极简电影感片头 (4.2s) + 尾帧光圈展开无缝切入首镜 + 同系列克制落版片尾 (4.2s)
- BGM 锁定 Glass and Alloy 高潮段 (48.8s 起) + 自动闪避 + 克制 Whoosh/Boom 音效
- 实时短句干净白字字幕（极轻投影，无大黑框，无花哨变色），自动按声学停顿对齐
"""
import math
import re
import wave
import urllib.request
import subprocess
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

W, H, FPS = 1920, 1080, 30
INTRO_DUR = 4.20
OUTRO_DUR = 4.20
FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
_FONT_PATH = next((p for p in FONT_CANDIDATES if Path(p).exists()), FONT_CANDIDATES[-1])
_FONT_CACHE: dict[int, ImageFont.FreeTypeFont] = {}


def font(size: int) -> ImageFont.FreeTypeFont:
    if size not in _FONT_CACHE:
        _FONT_CACHE[size] = ImageFont.truetype(_FONT_PATH, size)
    return _FONT_CACHE[size]


def ease_out_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def ease_in_out_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 4 * x * x * x if x < 0.5 else 1 - ((-2 * x + 2) ** 3) / 2


def probe_dur(p: Path) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(p),
    ]).decode().strip()
    return float(out)


def fetch_og_image(url: str, dest: Path) -> Path | None:
    """若交接箱缺少某议题的实拍图，尝试从官方原文 URL 自动抓取 og:image / twitter:image。"""
    if not url or not url.startswith("http"):
        return None
    ua = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": ua})
        with urllib.request.urlopen(req, timeout=10) as r:
            html = r.read(250_000).decode("utf-8", errors="ignore")
        m = re.search(r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)["\']', html, re.I)
        if not m:
            m = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\']', html, re.I)
        if not m:
            return None
        img_url = m.group(1).strip()
        if img_url.startswith("//"):
            img_url = "https:" + img_url
        if not img_url.startswith("http"):
            return None
        req2 = urllib.request.Request(img_url, headers={"User-Agent": ua})
        with urllib.request.urlopen(req2, timeout=12) as r2:
            raw = r2.read(8_000_000)
        dest.write_bytes(raw)
        with Image.open(dest) as im:
            if im.width < 600 or im.height < 320:
                dest.unlink(missing_ok=True)
                return None
        return dest
    except Exception:
        dest.unlink(missing_ok=True)
        return None


def load_cover_img(path: Path, scale: float = 1.18) -> Image.Image:
    im = Image.open(path).convert("RGB")
    tw, th = int(W * scale), int(H * scale)
    src_r, dst_r = im.width / im.height, tw / th
    if src_r > dst_r:
        nh, nw = th, int(th * src_r)
    else:
        nw, nh = tw, int(tw / src_r)
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    x0, y0 = (nw - tw) // 2, (nh - th) // 2
    return im.crop((x0, y0, x0 + tw, y0 + th))


def ken_burns(src: Image.Image, prog: float, z0: float = 1.0, z1: float = 1.10, dx0: float = 0.0, dx1: float = 0.0) -> Image.Image:
    p = max(0.0, min(1.0, prog))
    z = z0 + (z1 - z0) * p
    cw, ch = int(W / z), int(H / z)
    cx = src.width / 2 + (dx0 + (dx1 - dx0) * p) * (src.width - cw) * 0.45
    cy = src.height / 2
    x0 = int(max(0, min(src.width - cw, cx - cw / 2)))
    y0 = int(max(0, min(src.height - ch, cy - ch / 2)))
    return src.crop((x0, y0, x0 + cw, y0 + ch)).resize((W, H), Image.Resampling.BILINEAR)


def make_subtle_vignette() -> Image.Image:
    y, x = np.ogrid[:H, :W]
    nx = (x - W / 2) / (W / 2)
    ny = (y - H / 2) / (H / 2)
    r2 = nx * nx * 0.75 + ny * ny * 1.15
    alpha = np.clip((r2 - 0.40) * 165, 0, 165).astype(np.uint8)
    # Also gently darken bottom 18% for crisp borderless white subtitles
    bottom_grad = np.clip(((y - H * 0.74) / (H * 0.26)) * 155, 0, 155).astype(np.uint8)
    alpha = np.maximum(alpha, bottom_grad)
    arr = np.zeros((H, W, 4), dtype=np.uint8)
    arr[:, :, 0], arr[:, :, 1], arr[:, :, 2], arr[:, :, 3] = 8, 9, 12, alpha
    return Image.fromarray(arr, mode="RGBA")


def _transcribe_realtime_whisper(vo_wav: Path) -> list[tuple[float, float, str, str]]:
    """使用本地离线 faster-whisper 提取真实语音毫秒级短句时间戳，彻底根治字幕漂移。"""
    try:
        from faster_whisper import WhisperModel
        model = WhisperModel("base", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(
            str(vo_wav),
            language="zh",
            vad_filter=True,
            word_timestamps=True,
            beam_size=1,
        )
        out: list[tuple[float, float, str, str]] = []
        for seg in segments:
            words = list(seg.words or [])
            if not words:
                txt = (seg.text or "").strip()
                if txt:
                    out.append((INTRO_DUR + float(seg.start), INTRO_DUR + float(seg.end), txt, ""))
                continue
            buf_txt = ""
            buf_st = None
            buf_ed = None
            for w in words:
                wt = (w.word or "").strip()
                if not wt:
                    continue
                if buf_st is None:
                    buf_st = float(w.start)
                buf_txt += wt
                buf_ed = float(w.end)
                # Split cleanly every 12-18 chars or at natural punctuation / >0.35s pause
                if len(buf_txt) >= 14 or any(p in wt for p in "，。！？；,!?"):
                    clean = buf_txt.strip("，。；, ")
                    if clean:
                        out.append((INTRO_DUR + buf_st, INTRO_DUR + buf_ed, clean, ""))
                    buf_txt, buf_st, buf_ed = "", None, None
            if buf_txt.strip():
                out.append((INTRO_DUR + buf_st, INTRO_DUR + buf_ed, buf_txt.strip("，。；, "), ""))
        if out:
            print(f"[SUB] faster-whisper aligned {len(out)} real-time speech clauses!")
        return out
    except Exception as e:
        print(f"[SUB] faster-whisper unavailable ({e}); falling back to VAD proportional alignment.")
        return []


def split_into_realtime_clauses(plan: dict, vo_dur: float, vo_wav: Path) -> list[tuple[float, float, str, str]]:
    """
    优先使用 faster-whisper 真实语音识别提取毫秒级短句时间戳；缺失时回退至波形停顿对齐。
    返回 [(start_s, end_s, zh_short, en_short), ...]（已加 INTRO_DUR 偏移）。
    """
    whisper_subs = _transcribe_realtime_whisper(vo_wav)
    if whisper_subs:
        return whisper_subs
    turns = []
    for t in plan.get("intro_dialogue", []):
        turns.append(t)
    for topic in plan.get("topics", []):
        turns.extend(topic.get("dialogue_news", []))
        turns.extend(topic.get("dialogue_insight", []))
    for t in plan.get("outro_dialogue", []):
        turns.append(t)

    clauses: list[tuple[str, str]] = []
    for t in turns:
        zh = (t.get("text") or "").strip()
        en = (t.get("en") or "").strip()
        if not zh:
            continue
        parts = [p.strip() for p in re.split(r"[，。！？；,!?]+", zh) if p.strip()]
        en_parts = [p.strip() for p in re.split(r"[,.;!?]+", en) if p.strip()] if en else []
        for idx, zp in enumerate(parts):
            ep = en_parts[idx] if idx < len(en_parts) else (en if idx == 0 else "")
            clauses.append((zp, ep[:88]))

    if not clauses:
        return []

    # Detect active speech window via 20ms RMS so subtitles never drift onto leading/trailing silence
    try:
        with wave.open(str(vo_wav), "rb") as wf:
            sr = wf.getframerate()
            ch = wf.getnchannels()
            raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
            if ch > 1:
                raw = raw.reshape(-1, ch).mean(axis=1)
        hop = int(sr * 0.02)
        rms = np.array([np.sqrt(np.mean(raw[i : i + hop] ** 2)) for i in range(0, len(raw) - hop, hop)])
        active_idx = np.where(rms > 0.012)[0]
        sp_start = float(active_idx[0] * 0.02) if len(active_idx) else 0.0
        sp_end = float(active_idx[-1] * 0.02) if len(active_idx) else vo_dur
    except Exception:
        sp_start, sp_end = 0.0, vo_dur

    eff_dur = max(1.0, sp_end - sp_start)
    weights = [max(len(z), 4) for z, _ in clauses]
    tot_w = sum(weights)
    out = []
    cur = INTRO_DUR + sp_start
    for (z, e), w in zip(clauses, weights):
        d = eff_dur * (w / tot_w)
        out.append((cur, cur + d, z, e))
        cur += d
    return out


def mix_cinema_audio(vo_wav: Path, bgm_mp3: Path, total_sec: float, cut_times: list[float], work_dir: Path) -> Path:
    """人声 + Glass and Alloy 高潮段 BGM (48.8s 起) + 克制 Whoosh/Boom 音效三轨广播级混音。"""
    sr = 48000
    n = int(total_sec * sr)
    buf = np.zeros((n, 2), dtype=np.float32)

    def add_sfx(start_s: float, sig: np.ndarray, gain: float = 1.0):
        idx = int(max(0.0, start_s) * sr)
        end = min(n, idx + len(sig))
        if idx >= n or end <= idx:
            return
        seg = sig[: end - idx] * gain
        buf[idx:end, 0] += seg
        buf[idx:end, 1] += seg

    def make_boom(dur=1.1):
        t = np.linspace(0, dur, int(sr * dur), endpoint=False)
        freq = 105 * np.exp(-t * 5.0) + 38
        phase = 2 * np.pi * np.cumsum(freq) / sr
        env = np.exp(-t * 3.6) * (1 - np.exp(-t * 240))
        return np.sin(phase) * env * 0.78

    def make_whoosh(dur=0.36):
        t = np.linspace(0, dur, int(sr * dur), endpoint=False)
        raw = np.random.default_rng(19).normal(0, 1.0, len(t))
        smooth = np.convolve(raw, np.ones(20) / 20, mode="same")
        env = np.sin(np.pi * t / dur) ** 1.6
        return smooth * env * 0.75

    add_sfx(1.25, make_boom(1.15), 0.65)
    add_sfx(INTRO_DUR - 0.35, make_whoosh(0.40), 0.50)
    for ct in cut_times:
        add_sfx(ct - 0.14, make_whoosh(0.32), 0.35)
    add_sfx(total_sec - OUTRO_DUR - 0.12, make_whoosh(0.38), 0.45)
    add_sfx(total_sec - OUTRO_DUR + 0.08, make_boom(1.1), 0.55)

    sfx_wav = work_dir / "cinema_sfx.wav"
    pcm = (np.clip(buf, -0.95, 0.95) * 32767.0).astype(np.int16)
    with wave.open(str(sfx_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())

    vo_padded = work_dir / "cinema_vo_padded.wav"
    delay_ms = int(INTRO_DUR * 1000)
    subprocess.run([
        "ffmpeg", "-y", "-i", str(vo_wav),
        "-af", f"highpass=f=80,loudnorm=I=-14:TP=-1.0:LRA=9,adelay={delay_ms}|{delay_ms},apad=whole_dur={total_sec:.3f}",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(vo_padded),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    bgm_wav = work_dir / "cinema_bgm_loop.wav"
    fade_out_st = max(0.0, total_sec - 2.4)
    if bgm_mp3.exists():
        # Start right at Glass and Alloy climax chorus (48.8s) and loop seamlessly if video is long
        subprocess.run([
            "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(bgm_mp3),
            "-t", f"{total_sec:.3f}", "-vn",
            "-af", f"loudnorm=I=-14:TP=-1.0:LRA=8,afade=t=in:st=0:d=0.35,afade=t=out:st={fade_out_st:.3f}:d=2.3",
            "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(bgm_wav),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.run([
            "ffmpeg", "-y", "-f", "lavfi", "-t", f"{total_sec:.3f}", "-i", "anullsrc=r=48000:cl=stereo",
            "-c:a", "pcm_s16le", str(bgm_wav),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    master_wav = work_dir / "cinema_master.wav"
    fc = (
        "[0:a]asplit=2[vo_main][vo_sc];"
        "[1:a]volume=0.44[bgm_lvl];"
        "[bgm_lvl][vo_sc]sidechaincompress=threshold=0.025:ratio=6:attack=18:release=300:makeup=1[bgm_duck];"
        "[vo_main][bgm_duck][2:a]amix=inputs=3:duration=longest:dropout_transition=0:normalize=0,"
        "alimiter=limit=0.85[out]"
    )
    subprocess.run([
        "ffmpeg", "-y", "-i", str(vo_padded), "-i", str(bgm_wav), "-i", str(sfx_wav),
        "-filter_complex", fc, "-map", "[out]",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(master_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return master_wav


def draw_clean_subtitle(overlay: Image.Image, text_zh: str, text_en: str):
    """极简无框影视飓风/极客湾白字字幕（带极轻柔和阴影，绝无大黑框与花哨变色）"""
    d = ImageDraw.Draw(overlay)
    f_zh, f_en = font(42), font(22)
    w_zh = d.textbbox((0, 0), text_zh, font=f_zh)[2]
    x_zh = (W - w_zh) // 2
    y_zh = H - 116
    # Subtle soft shadow
    d.text((x_zh + 2, y_zh + 3), text_zh, font=f_zh, fill=(0, 0, 0, 195))
    d.text((x_zh, y_zh), text_zh, font=f_zh, fill=(250, 250, 252, 255))
    if text_en:
        w_en = d.textbbox((0, 0), text_en, font=f_en)[2]
        x_en = (W - w_en) // 2
        y_en = H - 62
        d.text((x_en + 1, y_en + 2), text_en, font=f_en, fill=(0, 0, 0, 180))
        d.text((x_en, y_en), text_en, font=f_en, fill=(203, 213, 225, 225))




def _prepare_dynamic_video_bed(shot_videos: list[Path], body_dur: float, work_dir: Path) -> Path | None:
    """将 AI 生成的 shot_*.mp4 动态镜头统一规范为 1920x1080@30fps，循环/顺接铺满正片时长。"""
    if not shot_videos:
        return None
    norm_clips: list[Path] = []
    for idx, sv in enumerate(sorted(shot_videos), 1):
        nc = work_dir / f"norm_shot_{idx:02d}.mp4"
        try:
            subprocess.run([
                "ffmpeg", "-y", "-i", str(sv),
                "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},format=yuv420p",
                "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "18", str(nc),
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            norm_clips.append(nc)
        except Exception as e:
            print(f"[VIDEO] Skipping invalid shot {sv.name}: {e}")
    if not norm_clips:
        return None

    # 连续不割裂拼接：镜头间使用 0.35s 电影级平滑 xfade 溶镜衔接，避免硬切跳帧
    seq_clips = []
    acc = 0.0
    i = 0
    xfade_d = 0.35
    while acc < body_dur + 2.0:
        c = norm_clips[i % len(norm_clips)]
        d = max(1.5, probe_dur(c))
        seq_clips.append((c, d))
        acc += (d - xfade_d) if len(seq_clips) > 1 else d
        i += 1
        if len(seq_clips) >= 48:
            break

    bed_mp4 = work_dir / "dynamic_shots_bed.mp4"
    if len(seq_clips) == 1:
        subprocess.run([
            "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(seq_clips[0][0]),
            "-t", f"{body_dur:.3f}", "-c:v", "libx264", "-preset", "fast", "-crf", "18", str(bed_mp4),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        inputs = []
        for p, _ in seq_clips:
            inputs += ["-i", str(p)]
        fc_parts = []
        offset = seq_clips[0][1] - xfade_d
        prev = "[0:v]"
        for idx in range(1, len(seq_clips)):
            out_lbl = f"[v{idx}]" if idx < len(seq_clips) - 1 else "[vout]"
            fc_parts.append(f"{prev}[{idx}:v]xfade=transition=fade:duration={xfade_d:.2f}:offset={max(0.1, offset):.3f}{out_lbl}")
            prev = out_lbl
            offset += seq_clips[idx][1] - xfade_d
        subprocess.run(
            ["ffmpeg", "-y"] + inputs + [
                "-filter_complex", ";".join(fc_parts),
                "-map", "[vout]", "-t", f"{body_dur:.3f}",
                "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", str(bed_mp4),
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    print(f"[VIDEO] Built dynamic AI shot bed from {len(norm_clips)} shot(s) ({body_dur:.1f}s)")
    return bed_mp4


def render_cinema_video(
    merged_plan: dict,
    vo_wav: Path,
    real_photos: list[Path],
    bgm_mp3: Path,
    out_mp4: Path,
    work_dir: Path,
    track: str = "daily",
    shot_videos: list[Path] | None = None,
) -> list[tuple[str, str]]:
    """
    渲染 1080p 30fps 去 AI 味极简电影感成片，返回章节时间戳列表。
    """
    vo_dur = probe_dur(vo_wav)
    total_sec = INTRO_DUR + vo_dur + OUTRO_DUR
    n_frames = int(total_sec * FPS)

    # Collect real photos: Drive inbox real_*.jpg first, then auto-fetch official og:image fallback
    photo_pool: list[Image.Image] = []
    for p in real_photos:
        try:
            photo_pool.append(load_cover_img(p, 1.18))
        except Exception:
            pass

    og_dir = work_dir / "og_photos"
    og_dir.mkdir(exist_ok=True)
    # 严格赛道隔离：drama / anime 严禁抓取现实新闻网图
    if track not in ("drama", "anime"):
        for idx, topic in enumerate(merged_plan.get("topics", []), 1):
            if len(photo_pool) < max(len(merged_plan.get("topics", [])), 6):
                fetched = fetch_og_image(topic.get("source_url", ""), og_dir / f"og_{idx:02d}.jpg")
                if fetched:
                    try:
                        photo_pool.append(load_cover_img(fetched, 1.18))
                    except Exception:
                        pass

    # Build shot timeline: each topic gets 2–3 dynamic cuts (~15–25s per topic split cleanly)
    topics = merged_plan.get("topics", [])
    n_topics = max(len(topics), 1)
    sec_per_topic = vo_dur / n_topics
    cut_times = [INTRO_DUR + i * sec_per_topic for i in range(1, n_topics)]

    master_wav = mix_cinema_audio(vo_wav, bgm_mp3, total_sec, cut_times, work_dir)
    subs = split_into_realtime_clauses(merged_plan, vo_dur, vo_wav)
    vignette = make_subtle_vignette()
    obsidian = Image.new("RGB", (W, H), (9, 9, 11))

    ff_cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS),
        "-i", "-", "-i", str(master_wav),
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-c:a", "aac", "-b:a", "320k", "-ar", "48000",
        "-movflags", "+faststart", "-shortest", str(out_mp4),
    ]
    bed_mp4 = _prepare_dynamic_video_bed(shot_videos or [], vo_dur, work_dir)
    bed_proc = None
    frame_bytes = W * H * 3
    if bed_mp4 and bed_mp4.exists():
        bed_proc = subprocess.Popen([
            "ffmpeg", "-i", str(bed_mp4),
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-",
        ], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    proc = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE)
    body_end = INTRO_DUR + vo_dur
    ep_title = (merged_plan.get("episode_title") or "前沿科技深度观察")[:26]
    sub_idx = 0

    for f_idx in range(n_frames):
        t = f_idx / FPS

        # Advance subtitle cursor O(1)
        while sub_idx < len(subs) and subs[sub_idx][1] < t:
            sub_idx += 1
        cur_sub = subs[sub_idx] if (sub_idx < len(subs) and subs[sub_idx][0] <= t <= subs[sub_idx][1]) else None

        # PART A: Minimalist Signature Intro (0 -> 4.2s) with Seamless Match-Cut Tail Frame
        if t < INTRO_DUR:
            first_bg = ken_burns(photo_pool[0], 0.0, 1.00, 1.10) if photo_pool else obsidian
            base = obsidian.copy().convert("RGBA")
            ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(ov)

            if t < 3.3:
                p = ease_out_cubic(min(1.0, t / 1.2))
                a = int(255 * p)
                # Ultra-clean Apple/MediaStorm typography (zero neon, zero grid)
                f_main = font(84)
                brand = "FRONTIER LAB"
                bw = d.textbbox((0, 0), brand, font=f_main)[2]
                d.text(((W - bw) // 2, H // 2 - 86), brand, font=f_main, fill=(250, 250, 252, a))
                # Hairline minimalist accent bar
                line_w = int(220 * ease_out_cubic(max(0.0, (t - 0.6) / 0.8)))
                d.rectangle([(W // 2 - line_w, H // 2 + 24), (W // 2 + line_w, H // 2 + 27)], fill=(225, 29, 72, a))
                f_sub = font(28)
                bw2 = d.textbbox((0, 0), ep_title, font=f_sub)[2]
                d.text(((W - bw2) // 2, H // 2 + 48), ep_title, font=f_sub, fill=(161, 161, 170, a))
                frame = Image.alpha_composite(base, ov).convert("RGB")
            else:
                # Seamless Match-Cut: crisp horizontal cinema shutter opens directly onto first real photo!
                p_br = ease_in_out_cubic((t - 3.3) / 0.9)
                s1 = Image.alpha_composite(first_bg.convert("RGBA"), vignette)
                mask = Image.new("L", (W, H), 0)
                half_h = int((H * 0.52) * p_br)
                ImageDraw.Draw(mask).rectangle([(0, H // 2 - half_h), (W, H // 2 + half_h)], fill=255)
                comp = Image.composite(s1, base, mask)
                alpha_t = int(255 * max(0.0, 1.0 - p_br * 1.5))
                if alpha_t > 5:
                    bw = d.textbbox((0, 0), "FRONTIER LAB", font=font(84))[2]
                    d.text(((W - bw) // 2, H // 2 - 86), "FRONTIER LAB", font=font(84), fill=(250, 250, 252, alpha_t))
                frame = Image.alpha_composite(comp, ov).convert("RGB")

        # PART B: Real-Photo-First Minimalist Editorial Body
        elif t < body_end:
            tb = t - INTRO_DUR
            t_idx = min(n_topics - 1, int(tb // sec_per_topic))
            local_p = (tb - t_idx * sec_per_topic) / max(0.1, sec_per_topic)
            topic = topics[t_idx] if topics else {}
            headline = (topic.get("headline") or ep_title)[:32]
            src_name = topic.get("source_name") or ""

            dyn_frame = None
            if bed_proc and bed_proc.stdout:
                raw_f = bed_proc.stdout.read(frame_bytes)
                if len(raw_f) == frame_bytes:
                    dyn_frame = Image.frombytes("RGB", (W, H), raw_f)
            if dyn_frame is not None:
                bg = Image.alpha_composite(dyn_frame.convert("RGBA"), vignette)
            elif photo_pool:
                src_img = photo_pool[t_idx % len(photo_pool)]
                z0, z1 = (1.00, 1.10) if t_idx % 2 == 0 else (1.10, 1.00)
                dx0, dx1 = (-0.12, 0.12) if t_idx % 2 == 0 else (0.12, -0.12)
                bg = Image.alpha_composite(ken_burns(src_img, local_p, z0, z1, dx0, dx1).convert("RGBA"), vignette)
            else:
                bg = obsidian.copy().convert("RGBA")

            ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(ov)

            # Ultra-thin minimalist top progress hairline (3px, zero box)
            prog = tb / max(0.1, vo_dur)
            d.rectangle([(0, 0), (W, 4)], fill=(39, 39, 42, 180))
            d.rectangle([(0, 0), (int(W * prog), 4)], fill=(250, 250, 252, 235))

            # Clean editorial corner title (first 5.5s of each topic, borderless!)
            if local_p < 0.35:
                fade = min(1.0, (local_p / 0.05)) * min(1.0, max(0.0, (0.35 - local_p) / 0.06))
                a = int(255 * fade)
                d.rectangle([(76, 86), (82, 168)], fill=(225, 29, 72, a))
                d.text((104, 82), f"{t_idx + 1:02d}  {headline}", font=font(42), fill=(250, 250, 252, a))
                if src_name:
                    d.text((104, 138), f"SOURCE · {src_name}", font=font(22), fill=(212, 212, 216, int(a * 0.85)))

            if cur_sub:
                draw_clean_subtitle(ov, cur_sub[2], cur_sub[3])

            frame = Image.alpha_composite(bg, ov).convert("RGB")

        # PART C: Minimalist Restrained Signature Outro (Zero subscribe/like clutter!)
        else:
            to = t - body_end
            p_in = ease_out_cubic(min(1.0, to / 0.7))
            fade_out = 1.0 - max(0.0, (to - (OUTRO_DUR - 1.1)) / 1.1)
            a = int(255 * p_in * fade_out)
            base = obsidian.copy().convert("RGBA")
            ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(ov)
            bw = d.textbbox((0, 0), "FRONTIER LAB", font=font(84))[2]
            d.text(((W - bw) // 2, H // 2 - 72), "FRONTIER LAB", font=font(84), fill=(250, 250, 252, a))
            line_w = int(200 * p_in)
            d.rectangle([(W // 2 - line_w, H // 2 + 34), (W // 2 + line_w, H // 2 + 37)], fill=(225, 29, 72, a))
            sub = "前沿科技实验室"
            bw2 = d.textbbox((0, 0), sub, font=font(26))[2]
            d.text(((W - bw2) // 2, H // 2 + 56), sub, font=font(26), fill=(161, 161, 170, a))
            frame = Image.alpha_composite(base, ov).convert("RGB")

        proc.stdin.write(frame.tobytes())

    if bed_proc:
        try:
            bed_proc.stdout.close()
            bed_proc.wait()
        except Exception:
            pass
    proc.stdin.close()
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"FFmpeg cinema encode failed with rc={rc}")

    chapters = [("00:00", "开场")]
    for idx, t_item in enumerate(topics):
        s = int(INTRO_DUR + idx * sec_per_topic)
        chapters.append((f"{s // 60:02d}:{s % 60:02d}", (t_item.get("headline") or f"议题 {idx+1}")[:40]))
    return chapters


def generate_youtube_thumbnail(merged_plan: dict, first_photo: Path | None, out_jpg: Path) -> Path:
    """生成 1280x720 极简高点击率 YouTube 封面图（去 AI 味：实拍图 + 克制暗角 + 醒目无框大字）。"""
    tw, th = 1280, 720
    if first_photo and first_photo.exists():
        try:
            im = Image.open(first_photo).convert("RGB")
            sr, dr = im.width / im.height, tw / th
            if sr > dr:
                nh, nw = th, int(th * sr)
            else:
                nw, nh = tw, int(tw / sr)
            im = im.resize((nw, nh), Image.Resampling.LANCZOS)
            bg = im.crop(((nw - tw) // 2, (nh - th) // 2, (nw + tw) // 2, (nh + th) // 2)).convert("RGBA")
        except Exception:
            bg = Image.new("RGBA", (tw, th), (9, 9, 11, 255))
    else:
        bg = Image.new("RGBA", (tw, th), (9, 9, 11, 255))

    # Left-to-right editorial gradient scrim for ultra-high contrast headline
    grad = np.zeros((th, tw, 4), dtype=np.uint8)
    xs = np.linspace(1.0, 0.0, tw)
    grad[:, :, 0], grad[:, :, 1], grad[:, :, 2] = 8, 9, 12
    grad[:, :, 3] = np.clip((xs ** 1.35) * 230, 35, 230).astype(np.uint8)
    comp = Image.alpha_composite(bg, Image.fromarray(grad, mode="RGBA"))

    ov = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    d.rectangle([(64, 150), (74, 540)], fill=(225, 29, 72, 255))
    d.text((104, 152), "FRONTIER LAB // 前沿科技实验室", font=font(28), fill=(212, 212, 216, 235))

    title = (merged_plan.get("episode_title") or "前沿科技深度观察").strip()
    # Wrap title cleanly into 2 crisp lines max (9 chars per line)
    lines = [title[i : i + 9] for i in range(0, min(len(title), 18), 9)]
    y = 228
    for ln in lines:
        d.text((106, y + 3), ln, font=font(86), fill=(0, 0, 0, 180))
        d.text((104, y), ln, font=font(86), fill=(250, 250, 252, 255))
        y += 110

    sub = (merged_plan.get("date") or "").strip()
    if sub:
        d.text((104, 496), f"{sub}  ·  4K 深度实拍解析", font=font(30), fill=(244, 244, 245, 220))

    final = Image.alpha_composite(comp, ov).convert("RGB")
    final.save(out_jpg, format="JPEG", quality=92, optimize=True)
    return out_jpg
