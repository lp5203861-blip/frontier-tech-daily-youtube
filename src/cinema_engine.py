"""
去 AI 味·4 态真动态电影感剪辑引擎（零静图循环 · 影视飓风 × 极客湾极简风）
每 7–10 秒自动切换 4 种真动态视觉模式，彻底消灭“几张静图来回轮播”：
- 模式 A：真实网页平滑滚屏实录（调用云电脑原生 Chromium 抓取官方原文/GitHub 真实长页并平滑滚动浏览）
- 模式 B：极客湾风动态数据图表（扁平极简飙升柱状图 + 实时递增数值，零霓虹发光）
- 模式 C：苹果发布会风动能大字（纯黑大留白 + 关键洞察逐行弹入 + 细红线扫过）
- 模式 D：左图右数分屏聚焦（左 58% 实拍/本周期专属 AI 模板图微推 + 右 42% 核心要点与建议逐条滑入）
同时保留：专属极简无缝片头/片尾、Glass and Alloy 高潮 BGM、-14 LUFS / -1.0 dBTP 限幅、
faster-whisper 真实语音毫秒级白字字幕、动态 shot_*.mp4 溶镜拼接与自定义 YouTube 封面生成。
"""
import math
import re
import shutil
import wave
import urllib.request
import subprocess
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont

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


def _find_chromium() -> str | None:
    for name in ("chromium", "chromium-browser", "google-chrome"):
        p = shutil.which(name)
        if p:
            return p
    return None


def capture_tall_webpage(url: str, dest: Path) -> Image.Image | None:
    """用云电脑原生 Chromium 截取官方原文/GitHub 真实长页（1920x2800），内置白屏与 Cookie 遮罩自动拦截。"""
    chrome = _find_chromium()
    if not chrome or not url or not url.startswith("http"):
        return None
    try:
        subprocess.run([
            chrome, "--headless=new", "--no-sandbox", "--disable-gpu",
            "--disable-dev-shm-usage", "--hide-scrollbars",
            "--window-size=1920,2800", "--virtual-time-budget=8000",
            f"--screenshot={dest}", url,
        ], timeout=25, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if dest.exists() and dest.stat().st_size > 25_000:
            im = Image.open(dest).convert("RGB")
            if im.width >= 1200 and im.height >= 1400:
                top_crop = np.asarray(im.crop((0, 0, im.width, min(1080, im.height))), dtype=np.float32)
                gray = top_crop.mean(axis=2)
                if gray.mean() > 215.0 or (gray > 240.0).mean() > 0.65:
                    print(f"[WEB QA] Skipping blank/overbright webpage capture: {url[:60]}")
                    return None
                h0, w0 = gray.shape
                center_box = gray[int(h0 * 0.25):int(h0 * 0.68), int(w0 * 0.28):int(w0 * 0.72)]
                border_mean = (gray[:int(h0 * 0.15), :].mean() + gray[:, :int(w0 * 0.12)].mean()) / 2.0
                if center_box.mean() > 232.0 and border_mean < 165.0:
                    print(f"[WEB QA] Skipping webpage with bright center Cookie modal: {url[:60]}")
                    return None
                return im
    except Exception:
        pass
    return None


def fetch_og_image(url: str, dest: Path) -> Path | None:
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
            dest.write_bytes(r2.read(8_000_000))
        with Image.open(dest) as im:
            if im.width < 600 or im.height < 320:
                dest.unlink(missing_ok=True)
                return None
        return dest
    except Exception:
        dest.unlink(missing_ok=True)
        return None


def load_cover_img(path: Path, scale: float = 1.15) -> Image.Image:
    im = Image.open(path).convert("RGB")
    tw, th = int(W * scale), int(H * scale)
    src_r, dst_r = im.width / im.height, tw / th
    if src_r > dst_r:
        nh, nw = th, int(th * src_r)
    else:
        nw, nh = tw, int(tw / src_r)
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    return im.crop(((nw - tw) // 2, (nh - th) // 2, (nw + tw) // 2, (nh + th) // 2))


def ken_burns(src: Image.Image, prog: float, z0: float = 1.0, z1: float = 1.08, dx0: float = 0.0, dx1: float = 0.0, tw: int = W, th: int = H) -> Image.Image:
    p = max(0.0, min(1.0, prog))
    z = z0 + (z1 - z0) * p
    cw, ch = int(min(src.width, tw / z)), int(min(src.height, th / z))
    cx = src.width / 2 + (dx0 + (dx1 - dx0) * p) * max(0, src.width - cw) * 0.45
    cy = src.height / 2
    x0 = int(max(0, min(src.width - cw, cx - cw / 2)))
    y0 = int(max(0, min(src.height - ch, cy - ch / 2)))
    return src.crop((x0, y0, x0 + cw, y0 + ch)).resize((tw, th), Image.Resampling.BILINEAR)


def make_subtle_vignette() -> Image.Image:
    y, x = np.ogrid[:H, :W]
    nx = (x - W / 2) / (W / 2)
    ny = (y - H / 2) / (H / 2)
    r2 = nx * nx * 0.75 + ny * ny * 1.15
    alpha = np.clip((r2 - 0.42) * 160, 0, 160).astype(np.uint8)
    bottom_grad = np.clip(((y - H * 0.74) / (H * 0.26)) * 165, 0, 165).astype(np.uint8)
    alpha = np.maximum(alpha, bottom_grad)
    arr = np.zeros((H, W, 4), dtype=np.uint8)
    arr[:, :, 0], arr[:, :, 1], arr[:, :, 2], arr[:, :, 3] = 8, 9, 12, alpha
    return Image.fromarray(arr, mode="RGBA")


def _wrap_zh(text: str, max_chars: int = 18, max_lines: int = 3) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    lines = [text[i : i + max_chars] for i in range(0, len(text), max_chars)]
    return lines[:max_lines]


def _transcribe_realtime_whisper(vo_wav: Path) -> list[tuple[float, float, str, str]]:
    """使用本地离线 faster-whisper 提取真实语音毫秒级短句时间戳，彻底根治字幕漂移。"""
    try:
        from faster_whisper import WhisperModel
        model = WhisperModel("base", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(
            str(vo_wav), language="zh", vad_filter=True, word_timestamps=True, beam_size=1
        )
        out: list[tuple[float, float, str, str]] = []
        for seg in segments:
            words = list(seg.words or [])
            if not words:
                txt = (seg.text or "").strip()
                if txt:
                    out.append((INTRO_DUR + float(seg.start), INTRO_DUR + float(seg.end), txt, ""))
                continue
            buf_txt, buf_st, buf_ed = "", None, None
            for w in words:
                wt = (w.word or "").strip()
                if not wt:
                    continue
                if buf_st is None:
                    buf_st = float(w.start)
                buf_txt += wt
                buf_ed = float(w.end)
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
        print(f"[SUB] faster-whisper unavailable ({e}); falling back to VAD alignment.")
        return []


def split_into_realtime_clauses(plan: dict, vo_dur: float, vo_wav: Path) -> list[tuple[float, float, str, str]]:
    whisper_subs = _transcribe_realtime_whisper(vo_wav)
    if whisper_subs:
        return whisper_subs

    turns = list(plan.get("intro_dialogue", []))
    for topic in plan.get("topics", []):
        turns.extend(topic.get("dialogue_news", []))
        turns.extend(topic.get("dialogue_insight", []))
    turns.extend(plan.get("outro_dialogue", []))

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

    weights = [max(len(z), 4) for z, _ in clauses]
    tot_w = sum(weights)
    out, cur = [], INTRO_DUR
    for (z, e), w in zip(clauses, weights):
        d = vo_dur * (w / tot_w)
        out.append((cur, cur + d, z, e))
        cur += d
    return out


def mix_cinema_audio(vo_wav: Path, bgm_mp3: Path, total_sec: float, cut_times: list[float], work_dir: Path) -> Path:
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
        env = np.exp(-t * 3.6) * (1 - np.exp(-t * 240))
        return np.sin(2 * np.pi * np.cumsum(freq) / sr) * env * 0.72

    def make_whoosh(dur=0.34):
        t = np.linspace(0, dur, int(sr * dur), endpoint=False)
        raw = np.random.default_rng(19).normal(0, 1.0, len(t))
        smooth = np.convolve(raw, np.ones(20) / 20, mode="same")
        return smooth * (np.sin(np.pi * t / dur) ** 1.6) * 0.68

    add_sfx(1.25, make_boom(1.15), 0.60)
    add_sfx(INTRO_DUR - 0.35, make_whoosh(0.38), 0.45)
    for ct in cut_times:
        add_sfx(ct - 0.14, make_whoosh(0.30), 0.30)
    add_sfx(total_sec - OUTRO_DUR - 0.12, make_whoosh(0.36), 0.42)
    add_sfx(total_sec - OUTRO_DUR + 0.08, make_boom(1.1), 0.50)

    sfx_wav = work_dir / "cinema_sfx.wav"
    pcm = (np.clip(buf, -0.85, 0.85) * 32767.0).astype(np.int16)
    with wave.open(str(sfx_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())

    vo_padded = work_dir / "cinema_vo_padded.wav"
    delay_ms = int(INTRO_DUR * 1000)
    subprocess.run([
        "ffmpeg", "-y", "-i", str(vo_wav),
        "-af", f"highpass=f=80,loudnorm=I=-14:TP=-1.5:LRA=9,adelay={delay_ms}|{delay_ms},apad=whole_dur={total_sec:.3f}",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(vo_padded),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    bgm_wav = work_dir / "cinema_bgm_loop.wav"
    fade_out_st = max(0.0, total_sec - 2.4)
    if bgm_mp3.exists():
        subprocess.run([
            "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(bgm_mp3),
            "-t", f"{total_sec:.3f}", "-vn",
            "-af", f"loudnorm=I=-14:TP=-1.5:LRA=8,afade=t=in:st=0:d=0.35,afade=t=out:st={fade_out_st:.3f}:d=2.3",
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
        "[1:a]volume=0.42[bgm_lvl];"
        "[bgm_lvl][vo_sc]sidechaincompress=threshold=0.025:ratio=6:attack=18:release=300:makeup=1[bgm_duck];"
        "[vo_main][bgm_duck][2:a]amix=inputs=3:duration=longest:dropout_transition=0:normalize=0,"
        "alimiter=limit=0.78:level=disabled[out]"
    )
    subprocess.run([
        "ffmpeg", "-y", "-i", str(vo_padded), "-i", str(bgm_wav), "-i", str(sfx_wav),
        "-filter_complex", fc, "-map", "[out]",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(master_wav),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return master_wav


def draw_clean_subtitle(overlay: Image.Image, text_zh: str, text_en: str):
    d = ImageDraw.Draw(overlay)
    f_zh, f_en = font(42), font(22)
    w_zh = d.textbbox((0, 0), text_zh, font=f_zh)[2]
    x_zh, y_zh = (W - w_zh) // 2, H - 116
    d.text((x_zh + 2, y_zh + 3), text_zh, font=f_zh, fill=(0, 0, 0, 200))
    d.text((x_zh, y_zh), text_zh, font=f_zh, fill=(250, 250, 252, 255))
    if text_en:
        w_en = d.textbbox((0, 0), text_en, font=f_en)[2]
        x_en, y_en = (W - w_en) // 2, H - 62
        d.text((x_en + 1, y_en + 2), text_en, font=f_en, fill=(0, 0, 0, 185))
        d.text((x_en, y_en), text_en, font=f_en, fill=(203, 213, 225, 225))


def _prepare_dynamic_video_bed(shot_videos: list[Path], body_dur: float, work_dir: Path) -> Path | None:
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

    seq_clips, acc, i, xfade_d = [], 0.0, 0, 0.35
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
        fc_parts, offset, prev = [], seq_clips[0][1] - xfade_d, "[0:v]"
        for idx in range(1, len(seq_clips)):
            out_lbl = f"[v{idx}]" if idx < len(seq_clips) - 1 else "[vout]"
            fc_parts.append(f"{prev}[{idx}:v]xfade=transition=fade:duration={xfade_d:.2f}:offset={max(0.1, offset):.3f}{out_lbl}")
            prev = out_lbl
            offset += seq_clips[idx][1] - xfade_d
        subprocess.run(
            ["ffmpeg", "-y"] + inputs + [
                "-filter_complex", ";".join(fc_parts), "-map", "[vout]", "-t", f"{body_dur:.3f}",
                "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", str(bed_mp4),
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    return bed_mp4


def _render_four_state_frame(
    mode: int,
    seg_p: float,
    topic: dict,
    t_idx: int,
    photo: Image.Image | None,
    webpage_tall: Image.Image | None,
    obsidian: Image.Image,
    vignette: Image.Image,
) -> Image.Image:
    """4 态真动态视觉模块：网页平滑滚屏 / 极客湾动态柱状图 / 苹果风动能大字 / 左图右数分屏。"""
    headline = (topic.get("headline") or "前沿科技深度解析").strip()
    src_name = (topic.get("source_name") or "OFFICIAL SOURCE").strip()
    ins = (topic.get("insights") or [{}])[0]
    adv = (topic.get("advice") or [{}])[0]
    ins_title = (ins.get("title") or headline)[:26]
    ins_body = (ins.get("body") or "")[:54]
    adv_title = (adv.get("title") or "核心观察")[:26]
    adv_body = (adv.get("body") or "")[:54]

    # Mode 0: Real Webpage Smooth-Scroll Live Capture (when tall webpage exists; else falls back to Mode 3)
    if mode == 0 and webpage_tall is not None:
        max_scroll = max(0, webpage_tall.height - H)
        y_top = int(ease_in_out_cubic(seg_p) * min(max_scroll, 1450))
        crop = webpage_tall.crop((0, y_top, min(W, webpage_tall.width), y_top + H)).resize((W, H), Image.Resampling.BILINEAR)
        # Subtle editorial darken + top browser URL bar
        bg = Image.alpha_composite(crop.convert("RGBA"), vignette)
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        d.rectangle([(0, 0), (W, 64)], fill=(12, 13, 18, 225))
        d.text((48, 18), f"LIVE SOURCE  ·  {src_name}  ·  {(topic.get('source_url') or '')[:64]}", font=font(22), fill=(212, 212, 216, 235))
        # Subtle reading indicator line sweeping down
        ry = int(140 + 520 * ease_out_cubic(min(1.0, seg_p * 1.15)))
        d.rectangle([(48, ry), (54, ry + 86)], fill=(225, 29, 72, 235))
        return Image.alpha_composite(bg, ov)

    # Mode 1: Geekerwan Dynamic Animated Bar Chart & Rolling Telemetry
    if mode == 1:
        bg = obsidian.copy().convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        d.text((110, 110), f"DATA FOCUS // {headline[:28]}", font=font(40), fill=(250, 250, 252, 255))
        d.text((110, 166), f"一手信源：{src_name}  ·  关键维度动态评估", font=font(24), fill=(161, 161, 170, 230))

        palette = [(225, 29, 72, 255), (250, 250, 252, 240), (161, 161, 170, 235)]
        custom = topic.get("chart_metrics") or []
        if isinstance(custom, list) and len(custom) >= 2:
            metrics = [
                (str(m.get("label", ""))[:22], max(5, min(100, int(m.get("value", 75)))), palette[i % 3], i * 0.14)
                for i, m in enumerate(custom[:3])
            ]
        else:
            metrics = [
                ("技术突破与行业影响度", 92, (225, 29, 72, 255), 0.00),
                ("工程落地与开发者相关度", 84, (250, 250, 252, 240), 0.14),
                ("长期架构演进权重", 78, (161, 161, 170, 235), 0.28),
            ]
        max_w = 1320
        for idx, (label, target_val, col, delay) in enumerate(metrics):
            p_bar = ease_out_cubic(max(0.0, min(1.0, (seg_p - delay) / 0.45)))
            y0 = 285 + idx * 170
            d.text((110, y0), label, font=font(30), fill=(228, 228, 231, 245))
            d.rounded_rectangle([(110, y0 + 50), (110 + max_w, y0 + 114)], radius=8, fill=(24, 24, 27, 255))
            bw = int(max_w * (target_val / 100.0) * p_bar)
            if bw > 10:
                d.rounded_rectangle([(110, y0 + 50), (110 + bw, y0 + 114)], radius=8, fill=col)
            d.text((110 + max_w + 36, y0 + 56), f"{int(target_val * p_bar)}%", font=font(44), fill=col)
        return Image.alpha_composite(bg, ov)

    # Mode 2: Apple Keynote Minimalist Kinetic Typography
    if mode == 2:
        bg = obsidian.copy().convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        p_in = ease_out_cubic(min(1.0, seg_p / 0.28))
        d.text((140, 200), f"0{t_idx + 1}  ·  CORE INSIGHT", font=font(26), fill=(225, 29, 72, int(255 * p_in)))
        lines = _wrap_zh(ins_title, max_chars=14, max_lines=2)
        y = 266
        for idx, ln in enumerate(lines):
            lp = ease_out_cubic(max(0.0, min(1.0, (seg_p - idx * 0.12) / 0.30)))
            dy = int(34 * (1.0 - lp))
            d.text((140, y + dy), ln, font=font(86), fill=(250, 250, 252, int(255 * lp)))
            y += 116
        bar_w = int(340 * ease_out_cubic(max(0.0, (seg_p - 0.18) / 0.30)))
        d.rectangle([(140, y + 18), (140 + bar_w, y + 23)], fill=(225, 29, 72, 255))
        if ins_body:
            bp = ease_out_cubic(max(0.0, min(1.0, (seg_p - 0.25) / 0.30)))
            by = y + 54
            for bln in _wrap_zh(ins_body, max_chars=30, max_lines=2):
                d.text((140, by), bln, font=font(34), fill=(161, 161, 170, int(245 * bp)))
                by += 52
        return Image.alpha_composite(bg, ov)

    # Mode 3: Split-Screen Focus (Left 58% Real Photo/AI Template Micro-Push + Right 42% Sliding Takeaways)
    bg = obsidian.copy().convert("RGBA")
    left_w = int(W * 0.56)
    if photo is not None:
        left_crop = ken_burns(photo, seg_p, 1.00, 1.09, -0.08, 0.08, tw=left_w, th=H)
        bg.paste(left_crop, (0, 0))
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    # Clean divider hairline
    d.rectangle([(left_w, 0), (left_w + 3, H)], fill=(39, 39, 42, 255))
    rx = left_w + 68
    p1 = ease_out_cubic(min(1.0, seg_p / 0.28))
    d.text((rx, 136), f"TOPIC 0{t_idx + 1}  ·  {src_name[:22]}", font=font(24), fill=(225, 29, 72, int(255 * p1)))
    hy = 186
    for hln in _wrap_zh(headline, max_chars=13, max_lines=3):
        d.text((rx, hy), hln, font=font(46), fill=(250, 250, 252, int(255 * p1)))
        hy += 64

    p2 = ease_out_cubic(max(0.0, min(1.0, (seg_p - 0.20) / 0.30)))
    if p2 > 0.02:
        dy2 = int(28 * (1.0 - p2))
        d.rectangle([(rx, hy + 24 + dy2), (rx + 5, hy + 130 + dy2)], fill=(225, 29, 72, int(255 * p2)))
        d.text((rx + 26, hy + 20 + dy2), ins_title[:18], font=font(30), fill=(250, 250, 252, int(255 * p2)))
        by2 = hy + 68 + dy2
        for bln in _wrap_zh(ins_body or adv_body, max_chars=21, max_lines=2):
            d.text((rx + 26, by2), bln, font=font(24), fill=(161, 161, 170, int(240 * p2)))
            by2 += 38

    p3 = ease_out_cubic(max(0.0, min(1.0, (seg_p - 0.45) / 0.30)))
    if p3 > 0.02 and adv_body:
        dy3 = int(28 * (1.0 - p3))
        ay = hy + 178 + dy3
        d.rectangle([(rx, ay), (rx + 5, ay + 100)], fill=(161, 161, 170, int(230 * p3)))
        d.text((rx + 26, ay - 4), adv_title[:18], font=font(28), fill=(244, 244, 245, int(245 * p3)))
        ay2 = ay + 42
        for aln in _wrap_zh(adv_body, max_chars=21, max_lines=2):
            d.text((rx + 26, ay2), aln, font=font(24), fill=(161, 161, 170, int(235 * p3)))
            ay2 += 38

    return Image.alpha_composite(Image.alpha_composite(bg, vignette), ov)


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
    vo_dur = probe_dur(vo_wav)
    total_sec = INTRO_DUR + vo_dur + OUTRO_DUR
    n_frames = int(total_sec * FPS)

    photo_pool: list[Image.Image] = []
    for p in real_photos:
        try:
            photo_pool.append(load_cover_img(p, 1.15))
        except Exception:
            pass

    og_dir = work_dir / "og_photos"
    og_dir.mkdir(exist_ok=True)
    web_dir = work_dir / "web_scroll"
    web_dir.mkdir(exist_ok=True)
    web_pages: list[Image.Image | None] = []

    topics = merged_plan.get("topics", [])
    if track not in ("drama", "anime"):
        for idx, topic in enumerate(topics, 1):
            if len(photo_pool) < max(len(topics), 4):
                fetched = fetch_og_image(topic.get("source_url", ""), og_dir / f"og_{idx:02d}.jpg")
                if fetched:
                    try:
                        photo_pool.append(load_cover_img(fetched, 1.15))
                    except Exception:
                        pass
            wp = capture_tall_webpage(topic.get("source_url", ""), web_dir / f"web_{idx:02d}.png")
            web_pages.append(wp)
    else:
        web_pages = [None] * len(topics)

    n_topics = max(len(topics), 1)
    sec_per_topic = vo_dur / n_topics
    # Switch dynamic visual mode every ~8.5 seconds so zero static frames linger!
    seg_dur = 8.5
    cut_times = [INTRO_DUR + k * seg_dur for k in range(1, int(vo_dur // seg_dur) + 1)]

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
            "ffmpeg", "-i", str(bed_mp4), "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-",
        ], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    proc = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE)
    body_end = INTRO_DUR + vo_dur
    ep_title = (merged_plan.get("episode_title") or "前沿科技深度观察")[:26]
    sub_idx = 0

    for f_idx in range(n_frames):
        t = f_idx / FPS
        while sub_idx < len(subs) and subs[sub_idx][1] < t:
            sub_idx += 1
        cur_sub = subs[sub_idx] if (sub_idx < len(subs) and subs[sub_idx][0] <= t <= subs[sub_idx][1]) else None

        if t < INTRO_DUR:
            first_bg = ken_burns(photo_pool[0], 0.0, 1.00, 1.08) if photo_pool else obsidian
            base = obsidian.copy().convert("RGBA")
            ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(ov)
            if t < 3.3:
                p = ease_out_cubic(min(1.0, t / 1.2))
                a = int(255 * p)
                bw = d.textbbox((0, 0), "FRONTIER LAB", font=font(84))[2]
                d.text(((W - bw) // 2, H // 2 - 86), "FRONTIER LAB", font=font(84), fill=(250, 250, 252, a))
                lw = int(220 * ease_out_cubic(max(0.0, (t - 0.6) / 0.8)))
                d.rectangle([(W // 2 - lw, H // 2 + 24), (W // 2 + lw, H // 2 + 27)], fill=(225, 29, 72, a))
                bw2 = d.textbbox((0, 0), ep_title, font=font(28))[2]
                d.text(((W - bw2) // 2, H // 2 + 48), ep_title, font=font(28), fill=(161, 161, 170, a))
                frame = Image.alpha_composite(base, ov).convert("RGB")
            else:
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

        elif t < body_end:
            tb = t - INTRO_DUR
            t_idx = min(n_topics - 1, int(tb // sec_per_topic))
            topic = topics[t_idx] if topics else {}

            dyn_frame = None
            if bed_proc and bed_proc.stdout:
                raw_f = bed_proc.stdout.read(frame_bytes)
                if len(raw_f) == frame_bytes:
                    dyn_frame = Image.frombytes("RGB", (W, H), raw_f)

            if dyn_frame is not None:
                comp = Image.alpha_composite(dyn_frame.convert("RGBA"), vignette)
            else:
                seg_idx = int(tb // seg_dur)
                seg_p = (tb - seg_idx * seg_dur) / seg_dur
                # Rotate through 4 dynamic visual states (Split -> Webpage Scroll -> Kinetic Type -> Data Chart)
                mode_seq = [3, 0, 2, 1]
                mode = mode_seq[seg_idx % len(mode_seq)]
                wp = web_pages[t_idx] if t_idx < len(web_pages) else None
                ph = photo_pool[(t_idx + seg_idx) % len(photo_pool)] if photo_pool else None
                comp = _render_four_state_frame(mode, seg_p, topic, t_idx, ph, wp, obsidian, vignette)

            ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(ov)
            prog = tb / max(0.1, vo_dur)
            d.rectangle([(0, 0), (W, 4)], fill=(39, 39, 42, 180))
            d.rectangle([(0, 0), (int(W * prog), 4)], fill=(250, 250, 252, 235))
            if cur_sub:
                draw_clean_subtitle(ov, cur_sub[2], cur_sub[3])
            frame = Image.alpha_composite(comp, ov).convert("RGB")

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
            lw = int(200 * p_in)
            d.rectangle([(W // 2 - lw, H // 2 + 34), (W // 2 + lw, H // 2 + 37)], fill=(225, 29, 72, a))
            bw2 = d.textbbox((0, 0), "前沿科技实验室", font=font(26))[2]
            d.text(((W - bw2) // 2, H // 2 + 56), "前沿科技实验室", font=font(26), fill=(161, 161, 170, a))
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
    tw, th = 1280, 720
    if first_photo and first_photo.exists():
        try:
            im = Image.open(first_photo).convert("RGB")
            sr, dr = im.width / im.height, tw / th
            nh, nw = (th, int(th * sr)) if sr > dr else (int(tw / sr), tw)
            im = im.resize((nw, nh), Image.Resampling.LANCZOS)
            bg = im.crop(((nw - tw) // 2, (nh - th) // 2, (nw + tw) // 2, (nh + th) // 2)).convert("RGBA")
        except Exception:
            bg = Image.new("RGBA", (tw, th), (9, 9, 11, 255))
    else:
        bg = Image.new("RGBA", (tw, th), (9, 9, 11, 255))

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
    y = 228
    for ln in [title[i : i + 9] for i in range(0, min(len(title), 18), 9)]:
        d.text((106, y + 3), ln, font=font(86), fill=(0, 0, 0, 180))
        d.text((104, y), ln, font=font(86), fill=(250, 250, 252, 255))
        y += 110
    sub = (merged_plan.get("date") or "").strip()
    if sub:
        d.text((104, 496), f"{sub}  ·  深度动态解析", font=font(30), fill=(244, 244, 245, 220))
    Image.alpha_composite(comp, ov).convert("RGB").save(out_jpg, format="JPEG", quality=92, optimize=True)
    return out_jpg

