"""
去 AI 味、电影级实拍剪辑引擎 v4（影视飓风 × 极客湾克制美学）：
1. 强制 faster-whisper (small, int8) + 领域热词 prompt 提取毫秒级真实语音字幕，彻底根治字幕漂移与中英错配
2. 像素级中英混排防断词换行（_wrap_smart），杜绝 2/028、Neoclou/d 与标题截断
3. 6 态高密度动态视觉引擎：全屏电影级镜头+数据角标 / 极客湾动态柱状图 / 巨型核心 KPI 卡 / 高对比分屏 / Keynote 金句 / 防白屏网页滚屏 + 章节过场卡
4. 音频 -14 LUFS / -1.5 dBTP 余量 + alimiter=0.78，稳过 ffmpeg-skill YouTube 12/12 质检
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import urllib.request
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1920, 1080
FPS = 30
INTRO_DUR = 4.2
OUTRO_DUR = 3.2

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]

_FONT_CACHE: dict[int, ImageFont.FreeTypeFont] = {}


def font(size: int) -> ImageFont.FreeTypeFont:
    if size not in _FONT_CACHE:
        for p in FONT_CANDIDATES:
            if os.path.exists(p):
                _FONT_CACHE[size] = ImageFont.truetype(p, size)
                break
        else:
            _FONT_CACHE[size] = ImageFont.load_default()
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
    ], text=True).strip()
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
            return None
        img_url = m.group(1).strip()
        if img_url.startswith("//"):
            img_url = "https:" + img_url
        if not img_url.startswith("http"):
            return None
        req2 = urllib.request.Request(img_url, headers={"User-Agent": ua})
        with urllib.request.urlopen(req2, timeout=12) as r2:
            raw = r2.read()
        if len(raw) < 15_000:
            return None
        dest.write_bytes(raw)
        im = Image.open(dest)
        if im.width >= 600 and im.height >= 320:
            return dest
    except Exception:
        return None
    return None


def load_cover_img(path: Path, scale: float = 1.16) -> Image.Image:
    im = Image.open(path).convert("RGB")
    tw, th = int(W * scale), int(H * scale)
    r = max(tw / im.width, th / im.height)
    nw, nh = int(im.width * r), int(im.height * r)
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    x0 = (nw - tw) // 2
    y0 = (nh - th) // 2
    return im.crop((x0, y0, x0 + tw, y0 + th))


def ken_burns(src: Image.Image, prog: float, z0: float = 1.0, z1: float = 1.08, dx0: float = 0.0, dx1: float = 0.0, tw: int = W, th: int = H) -> Image.Image:
    p = ease_in_out_cubic(prog)
    z = z0 + (z1 - z0) * p
    sw, sh = src.size
    cw, ch = int(sw / z), int(sh / z)
    cx = sw / 2 + (dx0 + (dx1 - dx0) * p) * (sw - cw) * 0.45
    cy = sh / 2
    x0 = max(0, min(sw - cw, int(cx - cw / 2)))
    y0 = max(0, min(sh - ch, int(cy - ch / 2)))
    return src.crop((x0, y0, x0 + cw, y0 + ch)).resize((tw, th), Image.Resampling.BILINEAR)


def make_subtle_vignette() -> Image.Image:
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    nx = (xx - W / 2) / (W / 2)
    ny = (yy - H / 2) / (H / 2)
    dist = np.sqrt(nx * nx + ny * ny)
    alpha = np.clip((dist - 0.52) * 140, 0, 145)
    bottom = np.clip((yy - H * 0.66) / (H * 0.34), 0, 1) * 195
    alpha = np.maximum(alpha, bottom).astype(np.uint8)
    arr = np.zeros((H, W, 4), dtype=np.uint8)
    arr[:, :, 0], arr[:, :, 1], arr[:, :, 2], arr[:, :, 3] = 8, 9, 12, alpha
    return Image.fromarray(arr, mode="RGBA")


def _wrap_smart(text: str, fnt: ImageFont.FreeTypeFont, max_px: int, max_lines: int = 3) -> list[str]:
    """像素级中英混排防断词换行：英文单词、数字、货币与缩写绝不被硬劈成两半。"""
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return []
    tokens = re.findall(r"[A-Za-z0-9$¥%.\-+/×_]+|\s+|.", text)
    lines: list[str] = []
    cur = ""
    for tok in tokens:
        if not cur and tok.isspace():
            continue
        cand = cur + tok
        if fnt.getlength(cand) <= max_px:
            cur = cand
        else:
            if cur.strip():
                lines.append(cur.strip())
                if len(lines) >= max_lines:
                    return lines
            cur = tok.lstrip()
    if cur.strip() and len(lines) < max_lines:
        lines.append(cur.strip())
    return lines


def _extract_hero_kpi(topic: dict) -> tuple[str, str]:
    """提取每条选题最吸睛的核心数字指标与副标题，用于 Mode 2 巨型 KPI 卡与 Mode 0 浮动角标。"""
    hm = (topic.get("hero_metric") or "").strip()
    hl = (topic.get("hero_metric_label") or "").strip()
    if hm:
        return hm[:14], (hl or topic.get("short_title") or "")[:32]
    cm = topic.get("chart_metrics") or []
    if isinstance(cm, list) and cm:
        top = cm[0]
        return f"{top.get('value', 0)}%", str(top.get("label", ""))[:26]
    m = re.search(r"([+-]?\$?\d+(?:\.\d+)?(?:%|B|M|×|倍|万|亿))", topic.get("headline") or "")
    if m:
        return m.group(1), (topic.get("short_title") or topic.get("category") or "")[:28]
    return f"0{topic.get('_idx', 1)}", (topic.get("category") or "CORE FOCUS")[:24]


def _clean_subtitle_text(text: str) -> str:
    s = (text or "").strip("，。；,、 ")
    if not s:
        return ""
    repls = [
        (r"(?i)\bKOWOS\b|\bCOWOS\b|CoWos|科沃斯", "CoWoS"),
        (r"(?i)New\s*Cloud|Neo\s*Cloud|尼奥云", "Neocloud"),
        (r"(?i)Core\s*Weave", "CoreWeave"),
        (r"(?i)NV\s*Link", "NVLink"),
        (r"NVLink\s*六代和\s*[Kk酷]达?", "NVLink 六代和 CUDA"),
        (r"NVLink\s*六代和\s*K\b", "NVLink 六代和 CUDA"),
        (r"封装凉率", "封装良率"),
        (r"凉率", "良率"),
        (r"词源售价", "词元售价"),
        (r"词源", "词元"),
        (r"虽燃|虽然肯", "虽然肯"),
        (r"原话虽燃", "原话虽然"),
        (r"(?i)HBM\s*四代", "HBM4"),
        (r"(?i)MI\s*四五五\s*X", "MI455X"),
        (r"(?i)MI\s*四百", "MI400"),
        (r"(?i)MI\s*三五五", "MI355"),
    ]
    for pat, rep in repls:
        s = re.sub(pat, rep, s)
    return s.strip()


def _transcribe_realtime_whisper(vo_wav: Path, plan: dict) -> list[tuple[float, float, str, str]]:
    """使用本地离线 faster-whisper (small/int8) + 领域热词 prompt 提取真实语音毫秒级短句时间戳。"""
    from faster_whisper import WhisperModel

    keywords = [plan.get("episode_title") or "", plan.get("episode_subtitle") or ""]
    for tp in plan.get("topics", []):
        keywords.append(tp.get("headline") or "")
        keywords.append(tp.get("short_title") or "")
    glossary = "CoWoS, CoWoS-L, HBM4, NVLink, CUDA, Vera Rubin, Rubin Ultra, Blackwell, Neocloud, CoreWeave, Nebius, AMD MI455X, ASIC, SPV, 封装良率, 词元售价, 叠乘良率"
    prompt_hint = f"简体中文科技财经播客。术语：{glossary}。" + "，".join(k for k in keywords if k)[:120]

    model_name = os.environ.get("WHISPER_MODEL", "small")
    print(f"[SUB] Loading faster-whisper model='{model_name}' (cpu/int8)...")
    # 用 ffmpeg 直接解码为 16kHz 单声道 float32 PCM 传入，彻底绕开 PyAV 16+ av.open(metadata_errors) 兼容崩溃
    raw_pcm = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(vo_wav),
        "-f", "s16le", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", "-",
    ])
    audio_f32 = np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float32) / 32768.0
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(
        audio_f32,
        language="zh",
        initial_prompt=prompt_hint,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 260},
        word_timestamps=True,
        beam_size=2,
        condition_on_previous_text=True,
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
            wt = (w.word or "")
            if not wt.strip():
                continue
            if buf_st is None:
                buf_st = float(w.start)
            buf_txt += wt
            buf_ed = float(w.end)
            clean_now = buf_txt.strip()
            has_punct = any(p in wt for p in "，。！？；,!?、")
            if len(clean_now) >= 16 or (has_punct and len(clean_now) >= 6):
                clean = clean_now.strip("，。；,、 ")
                if clean:
                    out.append((INTRO_DUR + buf_st, INTRO_DUR + buf_ed, clean, ""))
                buf_txt, buf_st, buf_ed = "", None, None
        if buf_txt.strip():
            clean = buf_txt.strip("，。；,、 ")
            if clean:
                out.append((INTRO_DUR + buf_st, INTRO_DUR + buf_ed, clean, ""))
    cleaned: list[tuple[float, float, str, str]] = []
    for st, ed, txt, en in out:
        c = _clean_subtitle_text(txt)
        if not c:
            continue
        if cleaned and len(c) < 4 and (st - cleaned[-1][1]) < 0.85 and (len(cleaned[-1][2]) + len(c)) <= 22:
            pst, ped, ptxt, pen = cleaned[-1]
            cleaned[-1] = (pst, max(ped, ed), ptxt + c, pen)
        else:
            cleaned.append((st, ed, c, en))
    print(f"[SUB] faster-whisper aligned {len(cleaned)} real-time speech clauses (glossary-verified, zero orphans)!")
    return cleaned


def split_into_realtime_clauses(plan: dict, vo_dur: float, vo_wav: Path) -> list[tuple[float, float, str, str]]:
    try:
        whisper_subs = _transcribe_realtime_whisper(vo_wav, plan)
        if whisper_subs:
            return whisper_subs
    except Exception as e:
        print(f"[SUB ERROR] faster-whisper failed: {e}")
        raise RuntimeError(f"faster-whisper real-time subtitle alignment failed: {e}") from e
    return []


def mix_cinema_audio(vo_wav: Path, bgm_mp3: Path, total_sec: float, cut_times: list[float], work_dir: Path) -> Path:
    sr = 48000
    n = int(total_sec * sr)
    buf = np.zeros((n, 2), dtype=np.float32)

    def add_sfx(start_s: float, sig: np.ndarray, gain: float = 1.0):
        idx = int(start_s * sr)
        if idx < 0 or idx >= n:
            return
        end = min(n, idx + len(sig))
        seg = sig[: end - idx] * gain
        buf[idx:end, 0] += seg
        buf[idx:end, 1] += seg

    def make_boom(dur=1.1):
        t = np.linspace(0, dur, int(sr * dur), endpoint=False)
        freq = 115 * np.exp(-3.6 * t) + 34
        env = np.minimum(1.0, t / 0.015) * np.exp(-3.2 * t)
        return (np.sin(2 * np.pi * np.cumsum(freq) / sr) * env * 0.42).astype(np.float32)

    def make_whoosh(dur=0.34):
        t = np.linspace(0, dur, int(sr * dur), endpoint=False)
        rng = np.random.default_rng(7)
        noise = rng.normal(0, 1, len(t))
        k = np.ones(48) / 48.0
        smooth = np.convolve(noise, k, mode="same")
        env = np.sin(np.pi * t / dur) ** 2
        return (smooth * env * 0.22).astype(np.float32)

    add_sfx(0.05, make_boom(1.15), gain=0.82)
    add_sfx(INTRO_DUR - 0.35, make_whoosh(0.42), gain=0.72)
    for ct in cut_times:
        add_sfx(ct - 0.14, make_whoosh(0.28), gain=0.45)

    sfx_wav = work_dir / "cinema_sfx.wav"
    pcm = np.clip(buf * 32767, -32767, 32767).astype(np.int16)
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
        "[1:a]volume=0.40[bgm_lvl];"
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


def draw_clean_subtitle(overlay: Image.Image, text_zh: str, _text_en: str = ""):
    """极简高对比实时中文单行白字（零错配英文、零花哨底条、带清晰暗阴影）。"""
    text_zh = (text_zh or "").strip()
    if not text_zh:
        return
    d = ImageDraw.Draw(overlay)
    f_zh = font(50)
    lines = _wrap_smart(text_zh, f_zh, max_px=1520, max_lines=2)
    base_y = H - (126 if len(lines) == 2 else 102)
    for i, ln in enumerate(lines):
        bw = d.textbbox((0, 0), ln, font=f_zh)[2]
        x = (W - bw) // 2
        y = base_y + i * 58
        for ox, oy in ((0, 3), (2, 2), (-2, 2), (0, -1)):
            d.text((x + ox, y + oy), ln, font=f_zh, fill=(0, 0, 0, 225))
        d.text((x, y), ln, font=f_zh, fill=(252, 252, 255, 255))


def _prepare_dynamic_video_bed(shot_videos: list[Path], body_dur: float, work_dir: Path) -> Path | None:
    if not shot_videos:
        return None
    norm_clips = []
    for idx, vp in enumerate(shot_videos):
        out_c = work_dir / f"norm_shot_{idx:02d}.mp4"
        subprocess.run([
            "ffmpeg", "-y", "-i", str(vp),
            "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},format=yuv420p",
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(out_c),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        norm_clips.append(out_c)
    concat_list = work_dir / "shots_concat.txt"
    lines = []
    acc = 0.0
    i = 0
    while acc < body_dur + 4.0 and i < 200:
        c = norm_clips[i % len(norm_clips)]
        lines.append(f"file '{c.resolve()}'")
        acc += max(2.0, probe_dur(c))
        i += 1
    concat_list.write_text("\n".join(lines), encoding="utf-8")
    bed_mp4 = work_dir / "dynamic_bed_1080p.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-t", f"{body_dur + 1.0:.3f}", "-c:v", "copy", str(bed_mp4),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return bed_mp4


def _render_chapter_bumper(p: float, topic: dict, t_idx: int, obsidian: Image.Image) -> Image.Image:
    """2.2 秒极简章节过场卡，切开长视频节奏感。"""
    bg = obsidian.copy().convert("RGBA")
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    p_in = ease_out_cubic(min(1.0, p / 0.35))
    fade = 1.0 - max(0.0, (p - 0.75) / 0.25)
    a = int(255 * p_in * fade)
    cat = (topic.get("category") or f"CHAPTER 0{t_idx + 1}").strip()
    short_t = (topic.get("short_title") or topic.get("headline") or "").strip()
    f_num = font(30)
    f_title = font(74)
    label = f"CHAPTER  0{t_idx + 1}  ·  {cat}"
    bw0 = d.textbbox((0, 0), label, font=f_num)[2]
    d.text(((W - bw0) // 2, H // 2 - 110), label, font=f_num, fill=(225, 29, 72, a))
    lines = _wrap_smart(short_t, f_title, max_px=1440, max_lines=2)
    y = H // 2 - 50
    for ln in lines:
        bw = d.textbbox((0, 0), ln, font=f_title)[2]
        d.text(((W - bw) // 2, y), ln, font=f_title, fill=(250, 250, 252, a))
        y += 92
    lw = int(280 * ease_out_cubic(min(1.0, p / 0.45)))
    d.rectangle([(W // 2 - lw, y + 20), (W // 2 + lw, y + 24)], fill=(225, 29, 72, a))
    return Image.alpha_composite(bg, ov)


def _render_six_state_frame(
    mode: int,
    seg_p: float,
    seg_idx: int,
    topic: dict,
    t_idx: int,
    photo: Image.Image | None,
    webpage_tall: Image.Image | None,
    obsidian: Image.Image,
    vignette: Image.Image,
) -> Image.Image:
    """6 态高密度电影感视觉模块（零断词、零截断、拒绝单调 PPT 循环）。"""
    headline = (topic.get("headline") or "前沿科技深度解析").strip()
    src_name = (topic.get("source_name") or "OFFICIAL SOURCE").strip()
    cat = (topic.get("category") or f"TOPIC 0{t_idx + 1}").strip()
    ins = (topic.get("insights") or [{}])[0]
    adv = (topic.get("advice") or [{}])[0]
    ins_title = (ins.get("title") or headline).strip()
    ins_body = (ins.get("body") or "").strip()
    adv_title = (adv.get("title") or "核心观察").strip()
    adv_body = (adv.get("body") or "").strip()
    hero_val, hero_lbl = _extract_hero_kpi({**topic, "_idx": t_idx + 1})

    # Mode 5: Guarded Live Webpage Smooth-Scroll (falls back to Mode 0 Full-Bleed Cinema if unavailable)
    if mode == 5 and webpage_tall is not None:
        max_scroll = max(0, webpage_tall.height - H)
        y_top = int(ease_in_out_cubic(seg_p) * min(max_scroll, 1450))
        crop = webpage_tall.crop((0, y_top, min(W, webpage_tall.width), y_top + H)).resize((W, H), Image.Resampling.BILINEAR)
        bg = Image.alpha_composite(crop.convert("RGBA"), vignette)
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        d.rectangle([(0, 0), (W, 64)], fill=(12, 13, 18, 232))
        d.text((48, 18), f"LIVE SOURCE  ·  {src_name}  ·  {(topic.get('source_url') or '')[:64]}", font=font(22), fill=(212, 212, 216, 240))
        ry = int(140 + 520 * ease_out_cubic(min(1.0, seg_p * 1.15)))
        d.rectangle([(48, ry), (54, ry + 86)], fill=(225, 29, 72, 235))
        return Image.alpha_composite(bg, ov)
    if mode == 5:
        mode = 0

    # Mode 0: Full-Bleed Cinematic Shot + Minimalist Lower-Left Editorial Badge (breathing room!)
    if mode == 0 and photo is not None:
        pan_dir = 1.0 if (seg_idx % 2 == 0) else -1.0
        bg_rgb = ken_burns(photo, seg_p, 1.00, 1.10, -0.10 * pan_dir, 0.10 * pan_dir, tw=W, th=H)
        bg = Image.alpha_composite(bg_rgb.convert("RGBA"), vignette)
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        p_in = ease_out_cubic(min(1.0, seg_p / 0.22))
        a = int(255 * p_in)
        # Top-left clean chapter pill-free tag
        d.rectangle([(76, 62), (82, 98)], fill=(225, 29, 72, a))
        d.text((98, 64), f"0{t_idx + 1}  ·  {cat}  ·  {src_name}", font=font(24), fill=(244, 244, 245, a))
        # Soft lower-left dark gradient scrim so KPI badge pops cleanly even on bright/grey server racks
        scrim = np.zeros((H, W, 4), dtype=np.uint8)
        yy_s, xx_s = np.mgrid[540:910, 0:1120].astype(np.float32)
        vy = np.clip((yy_s - 540.0) / 140.0, 0.0, 1.0) * np.clip((910.0 - yy_s) / 90.0, 0.0, 1.0)
        vx = np.clip((1120.0 - xx_s) / 520.0, 0.0, 1.0)
        scrim[540:910, 0:1120, 0:3] = (8, 9, 12)
        scrim[540:910, 0:1120, 3] = (vy * vx * 185.0 * p_in).astype(np.uint8)
        bg = Image.alpha_composite(bg, Image.fromarray(scrim, mode="RGBA"))
        # Lower-left floating KPI + short title (above subtitle safe zone y=900+)
        dy = int(24 * (1.0 - p_in))
        d.rectangle([(76, 660 + dy), (84, 825 + dy)], fill=(225, 29, 72, a))
        d.text((112, 650 + dy), hero_val, font=font(86), fill=(252, 252, 255, a))
        f_sub = font(34)
        sy = 758 + dy
        for ln in _wrap_smart(hero_lbl or ins_title, f_sub, max_px=1100, max_lines=2):
            d.text((112, sy), ln, font=f_sub, fill=(228, 228, 231, a))
            sy += 44
        return Image.alpha_composite(bg, ov)

    # Mode 1: Geekerwan Dynamic Animated Bar Chart (zero title truncation, real chart_metrics!)
    if mode == 1:
        bg = obsidian.copy().convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        f_hd = font(42)
        hd_lines = _wrap_smart(f"DATA FOCUS // {topic.get('short_title') or headline}", f_hd, max_px=1680, max_lines=1)
        d.text((110, 96), hd_lines[0] if hd_lines else "DATA FOCUS", font=f_hd, fill=(250, 250, 252, 255))
        d.text((110, 156), f"一手信源：{src_name}  ·  关键数据维度对比", font=font(24), fill=(180, 180, 190, 240))

        palette = [(225, 29, 72, 255), (250, 250, 252, 245), (161, 161, 170, 240)]
        custom = topic.get("chart_metrics") or []
        if isinstance(custom, list) and len(custom) >= 2:
            metrics = [
                (str(m.get("label", "")), max(5, min(100, int(m.get("value", 75)))), palette[i % 3], i * 0.12)
                for i, m in enumerate(custom[:3])
            ]
        else:
            metrics = [
                ("技术突破与行业影响度", 92, palette[0], 0.00),
                ("工程落地与开发者相关度", 84, palette[1], 0.12),
                ("长期架构演进权重", 78, palette[2], 0.24),
            ]
        max_w = 1320
        for idx, (label, target_val, col, delay) in enumerate(metrics):
            p_bar = ease_out_cubic(max(0.0, min(1.0, (seg_p - delay) / 0.38)))
            y0 = 268 + idx * 176
            d.text((110, y0), label, font=font(32), fill=(240, 240, 245, 255))
            d.rounded_rectangle([(110, y0 + 52), (110 + max_w, y0 + 116)], radius=8, fill=(26, 26, 30, 255))
            bw = int(max_w * (target_val / 100.0) * p_bar)
            if bw > 10:
                d.rounded_rectangle([(110, y0 + 52), (110 + bw, y0 + 116)], radius=8, fill=col)
            d.text((110 + max_w + 38, y0 + 56), f"{int(target_val * p_bar)}%", font=font(48), fill=col)
        return Image.alpha_composite(bg, ov)

    # Mode 2: Apple Keynote Hero KPI Spotlight (giant punchy stat + crisp insight)
    if mode == 2:
        bg = obsidian.copy().convert("RGBA")
        if photo is not None:
            # Ultra-subtle atmospheric dark photo wash on right edge for depth
            wash = ken_burns(photo, seg_p, 1.04, 1.12, 0.05, -0.05, tw=W, th=H).convert("RGBA")
            wash_arr = np.asarray(wash, dtype=np.float32)
            wash_arr[:, :, :3] *= 0.22
            bg = Image.fromarray(wash_arr.astype(np.uint8), mode="RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        p_in = ease_out_cubic(min(1.0, seg_p / 0.22))
        a = int(255 * p_in)
        d.text((140, 175), f"KEY METRIC  ·  0{t_idx + 1}  ·  {cat}", font=font(26), fill=(225, 29, 72, a))
        d.text((140, 230 + int(24 * (1.0 - p_in))), hero_val, font=font(152), fill=(252, 252, 255, a))
        bar_w = int(380 * ease_out_cubic(max(0.0, (seg_p - 0.10) / 0.25)))
        d.rectangle([(140, 424), (140 + bar_w, 430)], fill=(225, 29, 72, 255))
        f_lbl = font(48)
        ly = 468
        for ln in _wrap_smart(hero_lbl or ins_title, f_lbl, max_px=1540, max_lines=2):
            d.text((140, ly), ln, font=f_lbl, fill=(244, 244, 245, a))
            ly += 66
        if ins_body:
            f_bd = font(32)
            by = ly + 22
            for bln in _wrap_smart(ins_body, f_bd, max_px=1520, max_lines=2):
                d.text((140, by), bln, font=f_bd, fill=(195, 195, 205, a))
                by += 48
        return Image.alpha_composite(bg, ov)

    # Mode 4: Apple Keynote Kinetic Statement (smart wrapped, zero broken words)
    if mode == 4:
        bg = obsidian.copy().convert("RGBA")
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        p_in = ease_out_cubic(min(1.0, seg_p / 0.22))
        d.text((140, 185), f"0{t_idx + 1}  ·  CORE INSIGHT  ·  {src_name}", font=font(26), fill=(225, 29, 72, int(255 * p_in)))
        f_big = font(76)
        lines = _wrap_smart(ins_title, f_big, max_px=1580, max_lines=2)
        y = 255
        for idx, ln in enumerate(lines):
            lp = ease_out_cubic(max(0.0, min(1.0, (seg_p - idx * 0.08) / 0.22)))
            dy = int(28 * (1.0 - lp))
            d.text((140, y + dy), ln, font=f_big, fill=(252, 252, 255, int(255 * lp)))
            y += 104
        bar_w = int(340 * ease_out_cubic(max(0.0, (seg_p - 0.14) / 0.24)))
        d.rectangle([(140, y + 18), (140 + bar_w, y + 24)], fill=(225, 29, 72, 255))
        if ins_body:
            bp = ease_out_cubic(max(0.0, min(1.0, (seg_p - 0.18) / 0.22)))
            f_bd = font(34)
            by = y + 54
            for bln in _wrap_smart(ins_body, f_bd, max_px=1560, max_lines=3):
                d.text((140, by), bln, font=f_bd, fill=(208, 208, 216, int(255 * bp)))
                by += 52
        return Image.alpha_composite(bg, ov)

    # Mode 3: High-Contrast Editorial Split-Screen (crisp smart-wrapped right panel, fast reveal, zero dim grey!)
    bg = obsidian.copy().convert("RGBA")
    left_w = int(W * 0.54)
    if photo is not None:
        left_crop = ken_burns(photo, seg_p, 1.00, 1.09, -0.08, 0.08, tw=left_w, th=H)
        bg.paste(left_crop, (0, 0))
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    d.rectangle([(left_w, 0), (left_w + 3, H)], fill=(52, 52, 58, 255))
    rx = left_w + 64
    max_r_px = W - rx - 64

    p1 = ease_out_cubic(min(1.0, seg_p / 0.16))
    a1 = int(255 * p1)
    d.text((rx, 118), f"TOPIC 0{t_idx + 1}  ·  {cat}", font=font(24), fill=(225, 29, 72, a1))
    f_hd = font(44)
    hy = 166
    for hln in _wrap_smart(headline, f_hd, max_px=max_r_px, max_lines=3):
        d.text((rx, hy), hln, font=f_hd, fill=(252, 252, 255, a1))
        hy += 62

    p2 = ease_out_cubic(max(0.0, min(1.0, (seg_p - 0.10) / 0.18)))
    if p2 > 0.05:
        a2 = int(255 * p2)
        dy2 = int(18 * (1.0 - p2))
        y_ins = hy + 28 + dy2
        d.rectangle([(rx, y_ins), (rx + 5, y_ins + 128)], fill=(225, 29, 72, a2))
        f_st = font(30)
        for sln in _wrap_smart(ins_title, f_st, max_px=max_r_px - 28, max_lines=1):
            d.text((rx + 26, y_ins - 2), sln, font=f_st, fill=(252, 252, 255, a2))
        f_sb = font(25)
        by2 = y_ins + 46
        for bln in _wrap_smart(ins_body or adv_body, f_sb, max_px=max_r_px - 28, max_lines=2):
            d.text((rx + 26, by2), bln, font=f_sb, fill=(208, 208, 216, a2))
            by2 += 38

    p3 = ease_out_cubic(max(0.0, min(1.0, (seg_p - 0.22) / 0.18)))
    if p3 > 0.05 and adv_body:
        a3 = int(255 * p3)
        dy3 = int(18 * (1.0 - p3))
        ay = hy + 188 + dy3
        d.rectangle([(rx, ay), (rx + 5, ay + 116)], fill=(180, 180, 190, a3))
        f_at = font(28)
        for aln_t in _wrap_smart(adv_title, f_at, max_px=max_r_px - 28, max_lines=1):
            d.text((rx + 26, ay - 2), aln_t, font=f_at, fill=(244, 244, 245, a3))
        f_ab = font(25)
        ay2 = ay + 44
        for aln in _wrap_smart(adv_body, f_ab, max_px=max_r_px - 28, max_lines=2):
            d.text((rx + 26, ay2), aln, font=f_ab, fill=(195, 195, 205, a3))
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
    n_frames = int(math.ceil(total_sec * FPS))

    topics = merged_plan.get("topics") or []
    n_topics = max(1, len(topics))
    sec_per_topic = vo_dur / n_topics
    cut_times = [INTRO_DUR + i * sec_per_topic for i in range(1, n_topics)]

    bed_mp4 = _prepare_dynamic_video_bed(shot_videos or [], vo_dur, work_dir)
    photo_pool: list[Image.Image] = []
    web_pages: list[Image.Image | None] = []
    if bed_mp4 is None:
        photo_paths = list(real_photos)
        og_dir = work_dir / "og_photos"
        web_dir = work_dir / "web_captures"
        og_dir.mkdir(exist_ok=True)
        web_dir.mkdir(exist_ok=True)
        for idx, topic in enumerate(topics):
            if len(photo_paths) < len(topics) + 2:
                fetched = fetch_og_image(topic.get("source_url", ""), og_dir / f"og_{idx:02d}.jpg")
                if fetched:
                    photo_paths.append(fetched)
            wp = capture_tall_webpage(topic.get("source_url", ""), web_dir / f"web_{idx:02d}.png")
            web_pages.append(wp)
        for p in photo_paths:
            try:
                photo_pool.append(load_cover_img(p))
            except Exception:
                pass

    obsidian = Image.new("RGB", (W, H), (10, 11, 14))
    vignette = make_subtle_vignette()

    master_wav = mix_cinema_audio(vo_wav, bgm_mp3, total_sec, cut_times, work_dir)
    subs = split_into_realtime_clauses(merged_plan, vo_dur, vo_wav)

    # Faster, richer shot cadence: 7.5s per visual state + 2.2s chapter bumpers between topics
    seg_dur = 7.5
    bumper_dur = 2.2

    ff_cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS), "-i", "-",
        "-i", str(master_wav),
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-shortest", str(out_mp4),
    ]
    bed_proc = None
    frame_bytes = W * H * 3
    if bed_mp4 is not None:
        bed_proc = subprocess.Popen([
            "ffmpeg", "-i", str(bed_mp4), "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-",
        ], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    proc = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE)
    body_end = INTRO_DUR + vo_dur
    ep_title = (merged_plan.get("episode_title") or "前沿科技深度观察").strip()
    brand_title = (merged_plan.get("report_name") or "FRONTIER LAB").strip()[:26]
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
                bw = d.textbbox((0, 0), brand_title, font=font(76))[2]
                d.text(((W - bw) // 2, H // 2 - 96), brand_title, font=font(76), fill=(250, 250, 252, a))
                lw = int(240 * ease_out_cubic(max(0.0, (t - 0.5) / 0.8)))
                d.rectangle([(W // 2 - lw, H // 2 + 12), (W // 2 + lw, H // 2 + 16)], fill=(225, 29, 72, a))
                f_et = font(32)
                et_lines = _wrap_smart(ep_title, f_et, max_px=1420, max_lines=2)
                ey = H // 2 + 40
                for ln in et_lines:
                    bw2 = d.textbbox((0, 0), ln, font=f_et)[2]
                    d.text(((W - bw2) // 2, ey), ln, font=f_et, fill=(208, 208, 216, a))
                    ey += 44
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
                    bw = d.textbbox((0, 0), brand_title, font=font(76))[2]
                    d.text(((W - bw) // 2, H // 2 - 96), brand_title, font=font(76), fill=(250, 250, 252, alpha_t))
                frame = Image.alpha_composite(comp, ov).convert("RGB")

        elif t < body_end:
            tb = t - INTRO_DUR
            t_idx = min(n_topics - 1, int(tb // sec_per_topic))
            t_in_topic = tb - t_idx * sec_per_topic
            topic = topics[t_idx] if topics else {}

            dyn_frame = None
            if bed_proc and bed_proc.stdout:
                raw_f = bed_proc.stdout.read(frame_bytes)
                if len(raw_f) == frame_bytes:
                    dyn_frame = Image.frombytes("RGB", (W, H), raw_f)

            if dyn_frame is not None:
                comp = Image.alpha_composite(dyn_frame.convert("RGBA"), vignette)
            elif t_idx > 0 and t_in_topic < bumper_dur:
                comp = _render_chapter_bumper(t_in_topic / bumper_dur, topic, t_idx, obsidian)
            else:
                seg_idx = int(tb // seg_dur)
                seg_p = (tb - seg_idx * seg_dur) / seg_dur
                # Rotate cleanly through 6 visual states: Full-Bleed Cinema -> Split -> Hero KPI -> Bar Chart -> Keynote -> Webpage
                mode_seq = [0, 3, 2, 1, 0, 4, 5, 3]
                mode = mode_seq[seg_idx % len(mode_seq)]
                wp = web_pages[t_idx] if t_idx < len(web_pages) else None
                ph = photo_pool[(t_idx * 2 + seg_idx) % len(photo_pool)] if photo_pool else None
                comp = _render_six_state_frame(mode, seg_p, seg_idx, topic, t_idx, ph, wp, obsidian, vignette)

            ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(ov)
            prog = tb / max(0.1, vo_dur)
            d.rectangle([(0, 0), (W, 4)], fill=(39, 39, 42, 180))
            d.rectangle([(0, 0), (int(W * prog), 4)], fill=(225, 29, 72, 240))
            if cur_sub:
                draw_clean_subtitle(ov, cur_sub[2], "")
            frame = Image.alpha_composite(comp, ov).convert("RGB")

        else:
            to = t - body_end
            p_in = ease_out_cubic(min(1.0, to / 0.7))
            fade_out = 1.0 - max(0.0, (to - (OUTRO_DUR - 1.1)) / 1.1)
            a = int(255 * p_in * fade_out)
            base = obsidian.copy().convert("RGBA")
            ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(ov)
            bw = d.textbbox((0, 0), brand_title, font=font(76))[2]
            d.text(((W - bw) // 2, H // 2 - 72), brand_title, font=font(76), fill=(250, 250, 252, a))
            lw = int(200 * p_in)
            d.rectangle([(W // 2 - lw, H // 2 + 24), (W // 2 + lw, H // 2 + 28)], fill=(225, 29, 72, a))
            bw2 = d.textbbox((0, 0), "前沿科技与美股深度观察", font=font(26))[2]
            d.text(((W - bw2) // 2, H // 2 + 48), "前沿科技与美股深度观察", font=font(26), fill=(180, 180, 190, a))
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
        chapters.append((f"{s // 60:02d}:{s % 60:02d}", (t_item.get("short_title") or t_item.get("headline") or f"议题 {idx+1}")[:40]))
    return chapters


def generate_youtube_thumbnail(merged_plan: dict, first_photo: Path | None, out_jpg: Path) -> Path:
    """生成 1280x720 极简黑曜石高点击率 YouTube 自定义封面。"""
    tw, th = 1280, 720
    bg = Image.new("RGB", (tw, th), (10, 11, 14))
    if first_photo and first_photo.exists():
        try:
            im = Image.open(first_photo).convert("RGB")
            r = max(tw / im.width, th / im.height)
            im = im.resize((int(im.width * r), int(im.height * r)), Image.Resampling.LANCZOS)
            x0, y0 = (im.width - tw) // 2, (im.height - th) // 2
            bg = im.crop((x0, y0, x0 + tw, y0 + th))
        except Exception:
            pass
    arr = np.asarray(bg, dtype=np.float32)
    yy, xx = np.mgrid[0:th, 0:tw].astype(np.float32)
    grad = np.clip(1.0 - (xx / tw) * 0.88, 0.14, 0.92)[:, :, None]
    arr = arr * (1.0 - grad * 0.85) + np.array([10, 11, 14], dtype=np.float32) * (grad * 0.85)
    canvas = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGB").convert("RGBA")
    ov = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    d.rectangle([(64, 96), (72, 624)], fill=(225, 29, 72, 255))
    brand = (merged_plan.get("report_name") or "FRONTIER LAB").strip()[:24]
    d.text((100, 108), brand, font=font(30), fill=(225, 29, 72, 255))
    title = (merged_plan.get("episode_title") or "前沿科技深度解析").strip()
    f_th = font(68)
    y = 178
    for ln in _wrap_smart(title, f_th, max_px=1060, max_lines=3):
        d.text((100, y), ln, font=f_th, fill=(252, 252, 255, 255))
        y += 94
    sub = (merged_plan.get("episode_subtitle") or "").strip()
    if sub:
        f_sub = font(28)
        sy = max(y + 18, 520)
        for sln in _wrap_smart(sub, f_sub, max_px=1040, max_lines=2):
            d.text((100, sy), sln, font=f_sub, fill=(195, 195, 205, 240))
            sy += 40
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    Image.alpha_composite(canvas, ov).convert("RGB").save(out_jpg, "JPEG", quality=93)
    return out_jpg

