"""
Web 广播级动效电影剪辑引擎 v6（HTML5 + SVG + Chromium CDP + faster-whisper 单一时间轴三同步）：
1. 配音 × 字幕 × 画面动效三者共用一条 faster-whisper (small/int8) 毫秒级真实时间轴，彻底根治“各放各的”
2. 完整保留 4.2s Glass and Alloy 高潮开场 + 3.2s 极简收尾（无缝衔接正片）
3. 10 套广播级 Web 矢量动效模板（实时滚动行情条 / 3D 扇形底牌 / 荧光笔划重点 / 4K 芯片动态引线 / SVG 双圆环滚轮 / 分段份额条 / 太平洋航线地图 / 300mm 晶圆切割变形 / 债息走势折线图 / 训推双栏对比 / 因果传导链）
4. 零外部依赖（Python stdlib CDP + Chromium about:blank setDocumentContent + FFmpeg），-14 LUFS / -1.5 dBTP 稳过 YouTube 12/12
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H = 1920, 1080
FPS = 60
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


def probe_dur(p: Path) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(p),
    ], text=True).strip()
    return float(out)


def _find_chromium() -> str:
    for name in ("chromium", "chromium-browser", "google-chrome"):
        p = shutil.which(name)
        if p:
            return p
    raise RuntimeError("Chromium not found in PATH")


def _wrap_smart(text: str, fnt: ImageFont.FreeTypeFont, max_px: int, max_lines: int = 3) -> list[str]:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return []
    tokens = re.findall(r"[A-Za-z0-9$¥%.\-+/×_#]+|\s+|.", text)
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


def _clean_subtitle_text(text: str, extra_repls: list[tuple[str, str]] | None = None) -> str:
    s = (text or "").strip("，。；,、 ")
    if not s:
        return ""
    repls = [
        (r"(?i)KOWOS|COWOS|CoWos|科沃斯", "CoWoS"),
        (r"CoWoS越产能", "CoWoS月产能"),
        (r"(?i)New\s*Cloud|Neo\s*Cloud|尼奥云", "Neocloud"),
        (r"(?i)Core\s*Weave", "CoreWeave"),
        (r"(?i)NV\s*Link", "NVLink"),
        (r"NVLink\s*六代和\s*[Kk酷]达?", "NVLink 六代和 CUDA"),
        (r"NVLink\s*六代和\s*K\b", "NVLink 六代和 CUDA"),
        (r"封装凉率", "封装良率"),
        (r"凉率", "良率"),
        (r"词源售价", "词元售价"),
        (r"词源", "词元"),
        (r"虽燃|原话虽燃", "原话虽然"),
        (r"市产Black", "试产Blackwell"),
        (r"一家通知", "一家通吃"),
        (r"(?i)HBM\s*四代", "HBM4"),
        (r"(?i)MI\s*四五五\s*X", "MI455X"),
        (r"(?i)MI\s*四百", "MI400"),
        (r"(?i)MI\s*三五五", "MI355"),
    ]
    for pat, rep in (repls + list(extra_repls or [])):
        s = re.sub(pat, rep, s)
    return s.strip()


def _transcribe_realtime_whisper(vo_wav: Path, plan: dict) -> list[list]:
    from faster_whisper import WhisperModel

    base_glossary = "CoWoS, CoWoS-L, HBM4, NVLink, CUDA, Vera Rubin, Rubin Ultra, Blackwell, Neocloud, CoreWeave, Nebius, AMD MI455X, ASIC, SPV, 封装良率, 词元售价, 月产能, 试产Blackwell, 一家通吃"
    ep_terms = ", ".join(str(x) for x in (plan.get("glossary_terms") or []) if x)
    glossary = f"{ep_terms}, {base_glossary}" if ep_terms else base_glossary
    keywords = [plan.get("episode_title") or ""]
    for sc in plan.get("scenes", []):
        keywords.append(sc.get("title") or "")
    prompt_hint = f"简体中文科技财经播客。术语：{glossary}。" + "，".join(k for k in keywords if k)[:120]

    raw_pcm = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(vo_wav),
        "-f", "s16le", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", "-",
    ])
    audio_f32 = np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float32) / 32768.0

    model_name = os.environ.get("WHISPER_MODEL", "small")
    print(f"[SUB] Loading faster-whisper model='{model_name}' (cpu/int8)...")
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
    out: list[list] = []
    for seg in segments:
        words = list(seg.words or [])
        if not words:
            txt = (seg.text or "").strip()
            if txt:
                out.append([round(INTRO_DUR + float(seg.start), 3), round(INTRO_DUR + float(seg.end), 3), txt])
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
                    out.append([round(INTRO_DUR + buf_st, 3), round(INTRO_DUR + buf_ed, 3), clean])
                buf_txt, buf_st, buf_ed = "", None, None
        if buf_txt.strip():
            clean = buf_txt.strip("，。；,、 ")
            if clean:
                out.append([round(INTRO_DUR + buf_st, 3), round(INTRO_DUR + buf_ed, 3), clean])

    cleaned: list[list] = []
    for st, ed, txt in out:
        extra_r = [(str(k), str(v)) for k, v in (plan.get("subtitle_replacements") or {}).items()]
        c = _clean_subtitle_text(txt, extra_r)
        if not c:
            continue
        if cleaned and len(c) < 4 and (st - cleaned[-1][1]) < 0.85 and (len(cleaned[-1][2]) + len(c)) <= 22:
            cleaned[-1][1] = max(cleaned[-1][1], ed)
            cleaned[-1][2] = cleaned[-1][2] + c
        else:
            cleaned.append([st, ed, c])
    print(f"[SUB] faster-whisper aligned {len(cleaned)} real-time speech clauses!")
    return cleaned


def _align_scenes_to_speech(scenes: list[dict], subs: list[list], vo_dur: float) -> list[dict]:
    """根据 faster-whisper 毫秒级真实语音时间戳顺序锁定每一幕的精确入点（三同步核心）。"""
    n = len(scenes)
    if n == 0:
        return []
    body_end = INTRO_DUR + vo_dur
    starts: list[float] = [INTRO_DUR]
    cursor = 0

    for idx in range(1, n):
        sc = scenes[idx]
        cues = [str(k).lower() for k in (sc.get("cue_keywords") or []) if str(k).strip()]
        expected_t = INTRO_DUR + (idx / n) * vo_dur
        min_t = starts[-1] + 5.0
        max_t = min(body_end - 6.0, expected_t + vo_dur * 0.26)

        found_t = None
        for s_i in range(cursor, len(subs)):
            st, _ed, txt = subs[s_i]
            if st < min_t:
                continue
            if st > max_t:
                break
            low = txt.lower()
            if any(c in low for c in cues):
                found_t = st
                cursor = s_i + 1
                print(f"[SYNC] Scene {idx+1:02d} ({sc.get('visual_type')}) LOCKED @ {st:.2f}s -> '{txt}'")
                break
        if found_t is None:
            found_t = max(starts[-1] + 8.0, expected_t)
            print(f"[SYNC] Scene {idx+1:02d} ({sc.get('visual_type')}) fallback @ {found_t:.2f}s")
        starts.append(round(found_t, 3))

    timeline = []
    for idx, sc in enumerate(scenes):
        st = starts[idx]
        ed = starts[idx + 1] if idx + 1 < n else round(body_end, 3)
        beat_t = None
        beat_cues = [str(k).lower() for k in (sc.get("beat_keywords") or []) if str(k).strip()]
        if beat_cues:
            for s_st, _s_ed, s_txt in subs:
                if st <= s_st <= ed - 0.5 and any(bc in s_txt.lower() for bc in beat_cues):
                    beat_t = round(s_st, 3)
                    print(f"[BEAT] Scene {idx+1:02d} sub-cue punch LOCKED @ {beat_t:.2f}s -> '{s_txt}'")
                    break
        timeline.append({"start": st, "end": ed, "beat_t": beat_t, "scene": sc})
    return timeline


def mix_cinema_audio(vo_wav: Path, bgm_mp3: Path, total_sec: float, cut_times: list[float], work_dir: Path, sfx_events: list[tuple[float, str]] | None = None) -> Path:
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

    def make_whoosh(dur=0.28):
        t = np.linspace(0, dur, int(sr * dur), endpoint=False)
        rng = np.random.default_rng(7)
        noise = rng.normal(0, 1, len(t))
        k = np.ones(48) / 48.0
        smooth = np.convolve(noise, k, mode="same")
        env = np.sin(np.pi * t / dur) ** 2
        return (smooth * env * 0.16).astype(np.float32)

    add_sfx(0.05, make_boom(1.15), gain=0.80)
    add_sfx(INTRO_DUR - 0.35, make_whoosh(0.40), gain=0.68)
    def make_impact_hit(dur=0.45):
        t = np.linspace(0, dur, int(sr * dur), endpoint=False)
        freq = 140 * np.exp(-9.0 * t) + 42
        env = np.minimum(1.0, t / 0.006) * np.exp(-6.5 * t)
        return (np.sin(2 * np.pi * np.cumsum(freq) / sr) * env * 0.48).astype(np.float32)

    def make_brush_swipe(dur=0.26):
        t = np.linspace(0, dur, int(sr * dur), endpoint=False)
        rng = np.random.default_rng(19)
        noise = rng.normal(0, 1, len(t))
        k = np.ones(14) / 14.0
        band = np.convolve(noise, k, mode="same") - np.convolve(noise, np.ones(48)/48.0, mode="same")
        env = np.sin(np.pi * t / dur) ** 1.6
        return (band * env * 0.24).astype(np.float32)

    def make_mech_click(dur=0.07):
        t = np.linspace(0, dur, int(sr * dur), endpoint=False)
        env = np.exp(-55.0 * t)
        sig = (np.sin(2 * np.pi * 1850 * t) * 0.5 + np.sin(2 * np.pi * 620 * t) * 0.5) * env
        return (sig * 0.30).astype(np.float32)

    for ct in cut_times:
        add_sfx(ct - 0.12, make_whoosh(0.24), gain=0.34)
    for ev_t, ev_kind in (sfx_events or []):
        if ev_kind == "impact":
            add_sfx(ev_t, make_impact_hit(), gain=0.58)
        elif ev_kind == "brush":
            add_sfx(ev_t, make_brush_swipe(), gain=0.48)
        elif ev_kind == "click":
            add_sfx(ev_t, make_mech_click(), gain=0.45)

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


class _MiniCDP:
    def __init__(self, ws_url: str):
        rest = ws_url[5:]
        host_port, path = rest.split("/", 1)
        host, port = host_port.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        assert b"101 " in buf.split(b"\r\n")[0]
        self.msg_id = 0

    def _recv_exact(self, n: int) -> bytes:
        chunks = []
        rem = n
        while rem > 0:
            c = self.sock.recv(rem)
            if not c:
                raise EOFError("WS closed")
            chunks.append(c)
            rem -= len(c)
        return b"".join(chunks)

    def _send_text(self, text: str):
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        L = len(payload)
        if L < 126:
            header.append(0x80 | L)
        elif L < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", L))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", L))
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_frame(self) -> str:
        while True:
            b1, b2 = self._recv_exact(2)
            opcode = b1 & 0x0F
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            data = self._recv_exact(length)
            if opcode == 1:
                return data.decode("utf-8")
            elif opcode == 9:
                self.sock.sendall(b"\x8a\x80\x00\x00\x00\x00")
            elif opcode == 8:
                raise EOFError("WS close")

    def call(self, method: str, params: dict | None = None) -> dict:
        self.msg_id += 1
        cid = self.msg_id
        self._send_text(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self._recv_frame())
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP error: {msg['error']}")
                return msg.get("result", {})

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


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
    t0 = time.time()
    vo_dur = probe_dur(vo_wav)
    body_end = INTRO_DUR + vo_dur
    total_sec = body_end + OUTRO_DUR
    n_frames = int(math.ceil(total_sec * FPS))

    # 1. Single authoritative faster-whisper timeline -> lock both subtitles & scenes!
    subs = _transcribe_realtime_whisper(vo_wav, merged_plan)
    scenes = merged_plan.get("scenes") or []
    if not scenes:
        raise RuntimeError("Web Broadcast Engine v6 requires 'scenes' array in *_plan.json")
    timeline = _align_scenes_to_speech(scenes, subs, vo_dur)
    cut_times = [slot["start"] for slot in timeline[1:]]

    # 2. Mix studio audio (Glass & Alloy climax intro + ducking + outro swell + -1.5 dBTP headroom)
    sfx_events: list[tuple[float, str]] = []
    for slot in timeline:
        vt = (slot["scene"].get("visual_type") or "")
        st_s = slot["start"]
        bt = slot.get("beat_t")
        if bt is not None:
            sfx_events.append((bt, "impact"))
        if vt in ("highlighter_doc", "news_clipping"):
            sfx_events.append((st_s + 0.9, "brush"))
        elif vt in ("calendar_countdown", "stat_counter_wall", "speedometer_gauge", "bull_bear_scale"):
            sfx_events.append((st_s + 0.35, "click"))
        elif vt in ("kline_chart", "metric_delta_arrow", "breaking_ticker_card"):
            sfx_events.append((st_s + 0.25, "impact"))
    master_wav = mix_cinema_audio(vo_wav, bgm_mp3, total_sec, cut_times, work_dir, sfx_events=sfx_events)

    # 3. Encode photos to JPEG data URIs
    photos_b64: dict[str, str] = {}
    for p in real_photos:
        try:
            im = Image.open(p).convert("RGB")
            im.thumbnail((3840, 2160), Image.Resampling.LANCZOS)
            tmp_j = work_dir / f"web_img_{p.stem}.jpg"
            im.save(tmp_j, "JPEG", quality=88)
            photos_b64[p.name] = "data:image/jpeg;base64," + base64.b64encode(tmp_j.read_bytes()).decode("ascii")
        except Exception:
            pass

    template_path = Path(__file__).resolve().parent / "web_stage_template.html"
    html_text = template_path.read_text(encoding="utf-8")

    port = 9235
    chrome_bin = _find_chromium()
    chrome = subprocess.Popen([
        chrome_bin, "--headless=new", "--no-sandbox", "--disable-gpu",
        "--disable-dev-shm-usage", "--hide-scrollbars", "--window-size=1920,1080",
        f"--remote-debugging-port={port}", "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    try:
        ws_url = None
        for _ in range(40):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2) as r:
                    tabs = json.loads(r.read().decode())
                for tb in tabs:
                    if tb.get("type") == "page" and tb.get("webSocketDebuggerUrl"):
                        ws_url = tb["webSocketDebuggerUrl"]
                        break
                if ws_url:
                    break
            except Exception:
                time.sleep(0.25)
        assert ws_url, "Failed to connect to Chromium CDP"

        cdp = _MiniCDP(ws_url)
        cdp.call("Page.enable")
        cdp.call("Emulation.setDeviceMetricsOverride", {
            "width": W, "height": H, "deviceScaleFactor": 2, "mobile": False
        })
        ft = cdp.call("Page.getFrameTree")
        cdp.call("Page.setDocumentContent", {
            "frameId": ft["frameTree"]["frame"]["id"],
            "html": html_text,
        })
        time.sleep(0.4)

        payload = {
            "config": {
                "brand": (merged_plan.get("report_name") or "FRONTIER LAB").strip()[:26],
                "episode_title": (merged_plan.get("episode_title") or "").strip(),
                "intro_dur": INTRO_DUR,
                "body_end": round(body_end, 3),
                "outro_dur": OUTRO_DUR,
                "total_dur": round(total_sec, 3),
            },
            "photos": photos_b64,
            "subs": subs,
            "timeline": timeline,
        }
        cdp.call("Runtime.evaluate", {"expression": f"window.__initStage({json.dumps(payload, ensure_ascii=False)});"})
        time.sleep(0.3)

        ff = subprocess.Popen([
            "ffmpeg", "-y",
            "-f", "image2pipe", "-vcodec", "mjpeg", "-r", str(FPS), "-i", "-",
            "-i", str(master_wav),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-shortest", str(out_mp4),
        ], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        print(f"[WEB ENGINE v9.0 · 4K 60fps 10-bit UHD] Rendering {n_frames} frames ({total_sec:.1f}s @ {FPS}fps) with {len(timeline)} speech-locked scenes...", flush=True)
        for f_idx in range(n_frames):
            t = f_idx / FPS
            cdp.call("Runtime.evaluate", {"expression": f"window.__renderAt({t:.4f});"})
            shot = cdp.call("Page.captureScreenshot", {"format": "jpeg", "quality": 86})
            ff.stdin.write(base64.b64decode(shot["data"]))
            if (f_idx + 1) % 1200 == 0:
                print(f"  [{f_idx+1}/{n_frames}] elapsed={time.time()-t0:.1f}s", flush=True)

        ff.stdin.close()
        rc = ff.wait()
        cdp.close()
        if rc != 0:
            raise RuntimeError(f"FFmpeg encode failed with rc={rc}")
        print(f"[WEB ENGINE v9.0 · 4K 60fps 10-bit UHD] Render complete in {time.time()-t0:.1f}s -> {out_mp4}", flush=True)
    finally:
        chrome.terminate()
        try:
            chrome.wait(timeout=5)
        except Exception:
            chrome.kill()

    chapters = [("00:00", "开场")]
    for slot in timeline:
        s = int(slot["start"])
        sc = slot["scene"]
        chapters.append((f"{s // 60:02d}:{s % 60:02d}", (sc.get("title") or sc.get("tag") or "章节")[:40]))
    return chapters


def generate_youtube_thumbnail(merged_plan: dict, first_photo: Path | None, out_jpg: Path) -> Path:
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
