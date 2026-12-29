"""
Web 广播级动效电影剪辑引擎 v9.1 Turbo & Resilience（Native 4K 60fps 10-bit · 66 模块 · 全底层优化版）：
1. 底层优化 L1-L5：
   - L1: CDP 极速 JPEG 管道（quality=92, optimizeForSpeed）+ 静态帧缓存复用，消除 4K PNG zlib 内耗
   - L2: 预烘焙背景高斯模糊（消除每帧 830 万像素 Skia CPU blur）+ 确定性离线 Chromium 启动参数
   - L3: 真原生 4K UHD (3840x2160) @ 60fps 10-bit (libx264 high10 / yuv420p10le / BT.709) + x264 内存/线程精确锁死 + faster-whisper 缓存与 4 线程绑定
   - L4: Linux 管道扩容 (F_SETPIPE_SZ 8MB) + 全程零磁盘 PCM 内存管道
   - L5: 进程优先级隔离 (nice -n -5) + 原子落盘 (os.replace)
2. 云电脑协同优化 W1-W6：
   - W1: 镜头级缓存 (/data/cache/scenes/) + 单镜增量重渲 (REWORK_SCENES) + 无损 concat 拼接（返工从 2h 降至 3-5m）
   - W2: 2 路分片并行渲染 (RENDER_WORKERS=2)
   - W3: 声画同步毫秒级偏差审计报告 (sync_audit.json)
   - W6: 镜头级实时进度心跳 (/data/cache/progress.json) + /data 75% 空间红线自动清理守卫
"""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import fcntl
import hashlib
import json
import math
import os
import queue
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

W, H = 1920, 1080
FPS = 60
INTRO_DUR = 4.2
OUTRO_DUR = 3.2

F_SETPIPE_SZ = 1031

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
_FONT_CACHE: dict[int, ImageFont.FreeTypeFont] = {}
_PROGRESS_LOCK = threading.Lock()


def atomic_write_json(path: Path, data: dict | list) -> None:
    """L5: 原子落盘 JSON（临时文件 + fsync + os.replace），防止断电/强切写花状态。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}.{threading.get_ident()}")
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(payload)
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass
    os.replace(tmp, path)


def _get_cache_root(work_dir: Path) -> Path:
    data_cache = Path("/data/cache")
    if Path("/data").exists() and os.access("/data", os.W_OK):
        data_cache.mkdir(parents=True, exist_ok=True)
        return data_cache
    fallback = work_dir / "_local_cache"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback



def _available_ram_gib() -> float:
    try:
        for ln in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if ln.startswith("MemAvailable:"):
                kb = int(ln.split()[1])
                return round(kb / (1024 * 1024), 2)
    except Exception:
        pass
    return 8.0


def _disk_usage_pct(path: Path) -> float:
    try:
        target = path if path.exists() else Path("/")
        st = shutil.disk_usage(target)
        return round((st.used / st.total) * 100.0, 1) if st.total else 0.0
    except Exception:
        return 0.0


def enforce_disk_guard(cache_root: Path, max_pct: float = 75.0, keep_days: int = 3) -> float:
    """W6: /data 75% 空间红线守卫，优先清理超 3 天镜头缓存，仍超标则按最旧淘汰。"""
    scenes_dir = cache_root / "scenes"
    pct = _disk_usage_pct(cache_root)
    if not scenes_dir.exists():
        return pct

    now = time.time()
    cutoff = now - keep_days * 86400
    dirs = sorted(
        [d for d in scenes_dir.iterdir() if d.is_dir()],
        key=lambda p: p.stat().st_mtime,
    )
    for d in list(dirs):
        if d.stat().st_mtime < cutoff:
            shutil.rmtree(d, ignore_errors=True)
            dirs.remove(d)
            print(f"[DISK GUARD] Pruned expired scene cache (> {keep_days}d): {d.name}", flush=True)

    pct = _disk_usage_pct(cache_root)
    while pct >= max_pct and len(dirs) > 1:
        oldest = dirs.pop(0)
        shutil.rmtree(oldest, ignore_errors=True)
        pct = _disk_usage_pct(cache_root)
        print(f"[DISK GUARD] /data >= {max_pct}%, evicted oldest cache {oldest.name} -> now {pct}%", flush=True)
    return pct


def _expand_pipe_buffer(pipe_obj, target_bytes: int = 8 * 1024 * 1024) -> int:
    """L4: 调大 Linux 匿名管道缓冲区（默认 64KB -> 最大 8MB），消除 Chromium->FFmpeg 读写抖动。"""
    if os.name != "posix" or pipe_obj is None:
        return 0
    try:
        max_sz = target_bytes
        pmax = Path("/proc/sys/fs/pipe-max-size")
        if pmax.exists():
            max_sz = min(target_bytes, int(pmax.read_text().strip()))
        return fcntl.fcntl(pipe_obj.fileno(), F_SETPIPE_SZ, max_sz)
    except Exception:
        try:
            return fcntl.fcntl(pipe_obj.fileno(), F_SETPIPE_SZ, 1024 * 1024)
        except Exception:
            return 0


def _nice_prefix(level: int = -5) -> list[str]:
    """L5: 若当前权限允许负 nice 值则提升渲染主进程 CPU 优先级，否则安全退化。"""
    if shutil.which("nice"):
        try:
            chk = subprocess.run(["nice", "-n", str(level), "true"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if chk.returncode == 0:
                return ["nice", "-n", str(level)]
        except Exception:
            pass
    return []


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
        (r"(?i)[失试市]产\s*Black\s*Wild", "试产Blackwell"),
        (r"(?i)Black\s*Wild", "Blackwell"),
        (r"大幅挑税", "大幅跳水"),
        (r"挑税", "跳水"),
        (r"价格占", "价格战"),
    ]
    for pat, rep in (repls + list(extra_repls or [])):
        s = re.sub(pat, rep, s)
    return s.strip()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _transcribe_realtime_whisper(vo_wav: Path, plan: dict, cache_root: Path) -> list[list]:
    """L3 + W1: faster-whisper 4线程 int8 + 本地模型缓存 + 音频哈希时间轴缓存（返工零重跑）。"""
    audio_hash = _sha256_file(vo_wav)
    extra_r = [(str(k), str(v)) for k, v in (plan.get("subtitle_replacements") or {}).items()]
    pm_path = Path(__file__).resolve().parent.parent / "data" / "archive" / "rework_postmortem.json"
    if pm_path.exists():
        try:
            pm = json.loads(pm_path.read_text(encoding="utf-8"))
            for k, v in (pm.get("auto_subtitle_replacements") or {}).items():
                extra_r.append((str(k), str(v)))
        except Exception:
            pass
    glossary_sig = hashlib.sha256(
        json.dumps({"g": plan.get("glossary_terms"), "r": extra_r}, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()[:8]
    whisper_cache = cache_root / "whisper" / f"v92_{audio_hash}_{glossary_sig}.json"
    if whisper_cache.exists() and os.environ.get("FORCE_RETRANSCRIBE", "").lower() != "true":
        try:
            cached = json.loads(whisper_cache.read_text(encoding="utf-8"))
            if isinstance(cached, list) and cached:
                print(f"[SUB CACHE HIT] Reused {len(cached)} locked clauses from {whisper_cache.name}", flush=True)
                return cached
        except Exception:
            pass

    os.environ["OMP_NUM_THREADS"] = os.environ.get("WHISPER_THREADS", "4")
    os.environ["CT2_VERBOSE"] = "0"
    from faster_whisper import WhisperModel

    base_glossary = "CoWoS, CoWoS-L, HBM4, NVLink, CUDA, Vera Rubin, Rubin Ultra, Blackwell, Neocloud, CoreWeave, Nebius, AMD MI455X, ASIC, SPV, 封装良率, 词元售价, 月产能, 试产Blackwell, 一家通吃"
    ep_terms = ", ".join(str(x) for x in (plan.get("glossary_terms") or []) if x)
    glossary = f"{ep_terms}, {base_glossary}" if ep_terms else base_glossary
    keywords = [plan.get("episode_title") or ""]
    for sc in plan.get("scenes", []):
        keywords.append(sc.get("title") or "")
    prompt_hint = f"简体中文科技财经播客。术语：{glossary}。" + "，".join(k for k in keywords if k)[:120]

    # L4: 纯内存 16kHz PCM 管道解码，绕开 PyAV 16+ bug 且零磁盘写入
    raw_pcm = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(vo_wav),
        "-f", "s16le", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", "-",
    ])
    audio_f32 = np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float32) / 32768.0

    model_name = os.environ.get("WHISPER_MODEL", "small")
    hf_root = cache_root / "huggingface"
    hf_root.mkdir(parents=True, exist_ok=True)
    print(f"[SUB] Loading faster-whisper model='{model_name}' (cpu/int8, threads=4, cache={hf_root})...", flush=True)
    model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=4, download_root=str(hf_root))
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
        c = _clean_subtitle_text(txt, extra_r)
        if not c:
            continue
        if cleaned and len(c) < 4 and (st - cleaned[-1][1]) < 0.85 and (len(cleaned[-1][2]) + len(c)) <= 22:
            cleaned[-1][1] = max(cleaned[-1][1], ed)
            cleaned[-1][2] = cleaned[-1][2] + c
        else:
            cleaned.append([st, ed, c])
    atomic_write_json(whisper_cache, cleaned)
    print(f"[SUB] faster-whisper aligned {len(cleaned)} real-time speech clauses (cached).", flush=True)
    return cleaned


def _align_scenes_to_speech(scenes: list[dict], subs: list[list], vo_dur: float) -> tuple[list[dict], dict]:
    """根据 faster-whisper 毫秒级真实语音时间戳顺序锁定每一幕入点，并返回 W3 同步偏差审计。"""
    n = len(scenes)
    if n == 0:
        return [], {}
    body_end = INTRO_DUR + vo_dur
    starts: list[float] = [INTRO_DUR]
    cursor = 0
    locked_cnt = 1
    fallback_cnt = 0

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
                locked_cnt += 1
                print(f"[SYNC] Scene {idx+1:02d} ({sc.get('visual_type')}) LOCKED @ {st:.2f}s -> '{txt}'", flush=True)
                break
        if found_t is None and cues:
            sub_cues = []
            for c in cues:
                c_clean = c.strip()
                if len(c_clean) >= 3:
                    for k in range(0, len(c_clean) - 1):
                        sub_cues.append(c_clean[k:k+2])
            if sub_cues:
                for s_i in range(cursor, len(subs)):
                    st, _ed, txt = subs[s_i]
                    if st < min_t:
                        continue
                    if st > max_t:
                        break
                    low = txt.lower()
                    if any(sc_tok in low for sc_tok in sub_cues):
                        found_t = st
                        cursor = s_i + 1
                        locked_cnt += 1
                        print(f"[SYNC] Scene {idx+1:02d} ({sc.get('visual_type')}) FUZZY-LOCKED @ {st:.2f}s -> '{txt}'", flush=True)
                        break
        if found_t is None:
            target_t = max(starts[-1] + 8.0, expected_t)
            cands = [s[0] for s in subs if starts[-1] + 5.0 <= s[0] <= body_end - 6.0]
            if cands:
                found_t = min(cands, key=lambda t: abs(t - target_t))
            else:
                found_t = target_t
            fallback_cnt += 1
            print(f"[SYNC] Scene {idx+1:02d} ({sc.get('visual_type')}) fallback-snapped @ {found_t:.2f}s", flush=True)
        starts.append(round(found_t, 3))

    timeline = []
    beats_locked = 0
    for idx, sc in enumerate(scenes):
        st = starts[idx]
        ed = starts[idx + 1] if idx + 1 < n else round(body_end, 3)
        beat_t = None
        beat_cues = [str(k).lower() for k in (sc.get("beat_keywords") or []) if str(k).strip()]
        if beat_cues:
            for s_st, _s_ed, s_txt in subs:
                if st <= s_st <= ed - 0.5 and any(bc in s_txt.lower() for bc in beat_cues):
                    beat_t = round(s_st, 3)
                    beats_locked += 1
                    print(f"[BEAT] Scene {idx+1:02d} sub-cue punch LOCKED @ {beat_t:.2f}s -> '{s_txt}'", flush=True)
                    break
        timeline.append({"start": st, "end": ed, "beat_t": beat_t, "scene": sc})

    # W3: 字幕重叠与时间漂移量化审计
    overlaps = 0
    drifts_ms: list[float] = []
    for i in range(1, len(subs)):
        gap_ms = (subs[i][0] - subs[i - 1][1]) * 1000.0
        if gap_ms < -20.0:
            overlaps += 1
    for slot in timeline:
        # 计算每幕入点到最近字幕入点的毫秒差
        if subs:
            nearest = min(abs(slot["start"] - s[0]) * 1000.0 for s in subs)
            drifts_ms.append(round(nearest, 1))

    sync_audit = {
        "subtitle_clauses": len(subs),
        "scene_count": n,
        "locked_scenes": locked_cnt,
        "fallback_scenes": fallback_cnt,
        "beats_locked": beats_locked,
        "subtitle_overlaps": overlaps,
        "zero_overlap_ok": overlaps == 0,
        "max_scene_cue_drift_ms": round(max(drifts_ms), 1) if drifts_ms else 0.0,
        "avg_scene_cue_drift_ms": round(sum(drifts_ms) / len(drifts_ms), 1) if drifts_ms else 0.0,
    }
    return timeline, sync_audit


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
        band = np.convolve(noise, k, mode="same") - np.convolve(noise, np.ones(48) / 48.0, mode="same")
        env = np.sin(np.pi * t / dur) ** 1.6
        return (band * env * 0.24).astype(np.float32)

    def make_mech_click(dur=0.07):
        t = np.linspace(0, dur, int(sr * dur), endpoint=False)
        env = np.exp(-55.0 * t)
        sig = (np.sin(2 * np.pi * 1850 * t) * 0.5 + np.sin(2 * np.pi * 620 * t) * 0.5) * env
        return (sig * 0.30).astype(np.float32)

    sfx_map = {
        "boom": "cinema_sub_boom.wav",
        "whoosh": "silk_whoosh.wav",
        "impact": "impact_punch.wav",
        "brush": "highlighter_brush.wav",
        "click": "mech_flip_click.wav",
        "chime": "glass_chime.wav",
    }
    sfx_dirs = [
        Path("/data/assets/sfx"),
        Path(__file__).resolve().parent.parent / "assets" / "sfx",
        Path(__file__).resolve().parent.parent / "studio_assets" / "sfx",
    ]
    _wav_cache: dict[str, np.ndarray | None] = {}

    def load_mastered_sfx(kind: str, fallback_fn) -> np.ndarray:
        if kind not in _wav_cache:
            loaded = None
            fname = sfx_map.get(kind)
            if fname:
                for sd in sfx_dirs:
                    fp = sd / fname
                    if fp.exists():
                        try:
                            with wave.open(str(fp), "rb") as wf:
                                ch = wf.getnchannels()
                                sw = wf.getsampwidth()
                                wav_sr = wf.getframerate()
                                raw = wf.readframes(wf.getnframes())
                            if sw == 2:
                                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                                if ch > 1:
                                    arr = arr.reshape(-1, ch).mean(axis=1)
                                if wav_sr != sr and len(arr) > 1:
                                    new_len = max(1, int(round(len(arr) * (sr / float(wav_sr)))))
                                    arr = np.interp(np.linspace(0, len(arr) - 1, new_len), np.arange(len(arr)), arr).astype(np.float32)
                                loaded = arr
                                break
                        except Exception:
                            pass
            _wav_cache[kind] = loaded
        return _wav_cache[kind] if _wav_cache[kind] is not None else fallback_fn()

    add_sfx(0.05, load_mastered_sfx("boom", lambda: make_boom(1.15)), gain=0.80)
    add_sfx(INTRO_DUR - 0.35, load_mastered_sfx("whoosh", lambda: make_whoosh(0.40)), gain=0.68)
    for ct in cut_times:
        add_sfx(ct - 0.12, load_mastered_sfx("whoosh", lambda: make_whoosh(0.24)), gain=0.34)
    for ev_t, ev_kind in (sfx_events or []):
        if ev_kind == "impact":
            add_sfx(ev_t, load_mastered_sfx("impact", make_impact_hit), gain=0.58)
        elif ev_kind == "brush":
            add_sfx(ev_t, load_mastered_sfx("brush", make_brush_swipe), gain=0.48)
        elif ev_kind == "click":
            add_sfx(ev_t, load_mastered_sfx("click", make_mech_click), gain=0.45)
        elif ev_kind == "chime":
            add_sfx(ev_t, load_mastered_sfx("chime", make_mech_click), gain=0.40)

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
        "alimiter=limit=0.74:attack=3:release=50:level=disabled,loudnorm=I=-14:TP=-1.5:LRA=9[out]"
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


def _launch_worker_chromium(chrome_bin: str, port: int, nice_pfx: list[str]) -> tuple[subprocess.Popen, _MiniCDP]:
    """L2 + L5: 启动确定性离线瘦身 Chromium（独立 user-data-dir 兼容 Chrome 136+，单渲染进程、无后台网络干扰）。"""
    import tempfile
    user_data_dir = tempfile.mkdtemp(prefix=f"chrome_cdp_{port}_")
    stderr_log = Path(user_data_dir) / "stderr.log"
    cmd = nice_pfx + [
        chrome_bin,
        "--headless=new",
        "--no-sandbox",
        "--disable-gpu",
        "--disable-gpu-vsync",
        "--run-all-compositor-stages-before-draw",
        "--disable-dev-shm-usage",
        "--disable-background-networking",
        "--disable-extensions",
        "--disable-sync",
        "--metrics-recording-only",
        "--mute-audio",
        "--no-first-run",
        "--renderer-process-limit=1",
        "--hide-scrollbars",
        f"--user-data-dir={user_data_dir}",
        "--remote-debugging-address=127.0.0.1",
        f"--window-size={W},{H}",
        f"--remote-debugging-port={port}",
        "about:blank",
    ]
    stderr_fh = open(stderr_log, "wb")
    chrome = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=stderr_fh)
    ws_url = None
    for _ in range(225):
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
            time.sleep(0.2)
    if not ws_url:
        chrome.kill()
        stderr_fh.close()
        err_tail = ""
        try:
            err_tail = stderr_log.read_text(encoding="utf-8", errors="ignore")[-500:].strip()
        except Exception:
            pass
        raise RuntimeError(f"Failed to connect to Chromium CDP on port {port}: {err_tail}")
    return chrome, _MiniCDP(ws_url)


def _render_segment_worker(
    worker_id: int,
    segments: list[dict],
    chrome_bin: str,
    html_text: str,
    payload_json: str,
    x264_threads: int,
    nice_pfx: list[str],
    progress_cb,
) -> list[Path]:
    """W1 + W2 + L1-L5: 单个并行渲染 Worker，逐段输出独立 4K 60fps 10-bit 分片并原子落盘。"""
    if not segments:
        return []
    port = 9240 + worker_id
    scale_factor = int(os.environ.get("WEB_SCALE_FACTOR", "2"))  # 2 => Native 4K 3840x2160
    jpg_quality = int(os.environ.get("CDP_JPEG_QUALITY", "92"))
    pix_fmt = os.environ.get("VIDEO_PIX_FMT", "yuv420p10le")
    profile_v = "high10" if "10" in pix_fmt else "high"
    x264_params = f"threads={x264_threads}:lookahead-threads=1:rc-lookahead=20:ref=3:bframes=3:aq-mode=2:aq-strength=0.8"

    chrome, cdp = _launch_worker_chromium(chrome_bin, port, nice_pfx)
    done_paths: list[Path] = []
    try:
        cdp.call("Page.enable")
        cdp.call("Emulation.setDeviceMetricsOverride", {
            "width": W, "height": H, "deviceScaleFactor": scale_factor, "mobile": False,
        })
        ft = cdp.call("Page.getFrameTree")
        cdp.call("Page.setDocumentContent", {
            "frameId": ft["frameTree"]["frame"]["id"],
            "html": html_text,
        })
        time.sleep(0.35)
        cdp.call("Runtime.evaluate", {"expression": f"window.__initStage({payload_json});"})
        time.sleep(0.25)

        for seg in segments:
            seg_out: Path = seg["out_path"]
            seg_tmp = seg_out.with_suffix(".rendering.mp4")
            f_start: int = seg["f_start"]
            f_end: int = seg["f_end"]
            seg_t0 = time.time()

            ff_cmd = nice_pfx + [
                "ffmpeg", "-y",
                "-threads", "2", "-f", "image2pipe", "-vcodec", "mjpeg", "-r", str(FPS), "-i", "-",
                "-an",
                "-c:v", "libx264", "-profile:v", profile_v, "-preset", "superfast",
                "-crf", "17", "-maxrate", "55M", "-bufsize", "110M",
                "-x264-params", x264_params,
                "-pix_fmt", pix_fmt,
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                str(seg_tmp),
            ]
            ff = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _expand_pipe_buffer(ff.stdin, 8 * 1024 * 1024)

            write_q: queue.Queue[tuple[str | None, int]] = queue.Queue(maxsize=16)
            writer_err: list[BaseException] = []

            def _writer_loop():
                try:
                    while True:
                        b64_data, repeat = write_q.get()
                        if b64_data is None:
                            break
                        raw = base64.b64decode(b64_data)
                        for _ in range(repeat):
                            ff.stdin.write(raw)
                except BaseException as exc:
                    writer_err.append(exc)

            wt = threading.Thread(target=_writer_loop, daemon=True)
            wt.start()

            is_bookend = seg["label"] in ("intro", "outro")
            seg_st_s = f_start / FPS
            seg_ed_s = f_end / FPS
            beat_s = seg.get("beat_t")
            adaptive_60 = os.environ.get("ADAPTIVE_60FPS", "true").lower() == "true"

            f_idx = f_start
            while f_idx < f_end:
                t = f_idx / FPS
                high_motion = (
                    not adaptive_60
                    or is_bookend
                    or (t - seg_st_s) < 2.5
                    or (seg_ed_s - t) < 0.85
                    or (beat_s is not None and abs(t - beat_s) <= 1.5)
                )
                step = 1 if (high_motion or f_idx + 1 >= f_end) else 2
                cdp.call("Runtime.evaluate", {"expression": f"window.__renderAt({t:.4f});"})
                shot = cdp.call("Page.captureScreenshot", {
                    "format": "jpeg",
                    "quality": jpg_quality,
                    "optimizeForSpeed": True,
                })
                write_q.put((shot["data"], step))
                f_idx += step

            write_q.put((None, 0))
            wt.join()
            ff.stdin.close()
            if writer_err:
                raise writer_err[0]
            rc = ff.wait()
            if rc != 0:
                raise RuntimeError(f"Worker {worker_id} FFmpeg failed on {seg['label']} (rc={rc})")
            os.replace(seg_tmp, seg_out)
            done_paths.append(seg_out)
            progress_cb(seg["label"], cached=False, seg_sec=time.time() - seg_t0)
    finally:
        cdp.close()
        chrome.terminate()
        try:
            chrome.wait(timeout=5)
        except Exception:
            chrome.kill()
    return done_paths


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
    cache_root = _get_cache_root(work_dir)
    disk_pct = enforce_disk_guard(cache_root, max_pct=75.0, keep_days=3)

    vo_dur = probe_dur(vo_wav)
    body_end = INTRO_DUR + vo_dur
    total_sec = body_end + OUTRO_DUR
    n_frames = int(math.ceil(total_sec * FPS))

    # 1. Single authoritative faster-whisper timeline (with cache) + sync audit
    subs = _transcribe_realtime_whisper(vo_wav, merged_plan, cache_root)
    scenes = merged_plan.get("scenes") or []
    if not scenes:
        raise RuntimeError("Web Broadcast Engine v9.1 requires 'scenes' array in *_plan.json")
    timeline, sync_audit = _align_scenes_to_speech(scenes, subs, vo_dur)
    atomic_write_json(work_dir / "sync_audit.json", sync_audit)
    cut_times = [slot["start"] for slot in timeline[1:]]

    # 2. Mix studio audio (Glass & Alloy climax intro + ducking + outro swell + 6 procedural SFX)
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
    sfx_events.append((body_end, "chime"))
    master_wav = mix_cinema_audio(vo_wav, bgm_mp3, total_sec, cut_times, work_dir, sfx_events=sfx_events)

    # 3. L2: Encode crisp photos + pre-blurred/darkened bg_photos ONCE in Python (eliminates 4K per-frame CSS blur!)
    photos_b64: dict[str, str] = {}
    photos_bg_b64: dict[str, str] = {}
    for p in real_photos:
        try:
            im = Image.open(p).convert("RGB")
            im.thumbnail((3840, 2160), Image.Resampling.LANCZOS)
            tmp_j = work_dir / f"web_img_{p.stem}.jpg"
            im.save(tmp_j, "JPEG", quality=88)
            photos_b64[p.name] = "data:image/jpeg;base64," + base64.b64encode(tmp_j.read_bytes()).decode("ascii")

            bg_im = im.copy()
            bg_im.thumbnail((1920, 1080), Image.Resampling.BILINEAR)
            bg_im = bg_im.filter(ImageFilter.GaussianBlur(radius=4))
            bg_im = ImageEnhance.Brightness(bg_im).enhance(0.20)
            tmp_bg = work_dir / f"web_bg_{p.stem}.jpg"
            bg_im.save(tmp_bg, "JPEG", quality=80)
            photos_bg_b64[p.name] = "data:image/jpeg;base64," + base64.b64encode(tmp_bg.read_bytes()).decode("ascii")
        except Exception:
            pass

    template_path = Path(__file__).resolve().parent / "web_stage_template.html"
    html_text = template_path.read_text(encoding="utf-8")
    tpl_hash = hashlib.sha256(html_text.encode("utf-8")).hexdigest()[:10]

    accent_hex, secondary_hex = "#e11d48", "#fb7185"
    bible_p = Path(__file__).resolve().parent.parent / "config" / "prompt_style_bible.json"
    if bible_p.exists():
        try:
            bible = json.loads(bible_p.read_text(encoding="utf-8"))
            th = (bible.get("themes") or {}).get(merged_plan.get("theme") or "", {})
            accent_hex = th.get("accent_hex", accent_hex)
            secondary_hex = th.get("secondary_hex", secondary_hex)
        except Exception:
            pass

    payload = {
        "config": {
            "brand": (merged_plan.get("report_name") or "FRONTIER LAB").strip()[:26],
            "accent_hex": accent_hex,
            "secondary_hex": secondary_hex,
            "episode_title": (merged_plan.get("episode_title") or "").strip(),
            "intro_dur": INTRO_DUR,
            "body_end": round(body_end, 3),
            "outro_dur": OUTRO_DUR,
            "total_dur": round(total_sec, 3),
        },
        "photos": photos_b64,
        "photos_bg": photos_bg_b64,
        "subs": subs,
        "timeline": timeline,
    }
    payload_json = json.dumps(payload, ensure_ascii=False)

    # 4. W1: 构建镜头级分段清单（intro + scene_01..N + outro）+ 精确哈希缓存
    ep_slug = hashlib.sha256((merged_plan.get("episode_title") or "ep").encode("utf-8")).hexdigest()[:12]
    ep_cache_dir = cache_root / "scenes" / f"{track}_{ep_slug}"
    ep_cache_dir.mkdir(parents=True, exist_ok=True)

    rework_raw = os.environ.get("REWORK_SCENES", "").strip()
    rework_set = {x.strip().lower() for x in rework_raw.split(",") if x.strip()} if rework_raw else set()

    raw_bounds: list[tuple[str, float, float, dict]] = [("intro", 0.0, INTRO_DUR, {"kind": "intro", "cfg": payload["config"]})]
    for idx, slot in enumerate(timeline, 1):
        raw_bounds.append((f"scene_{idx:02d}", float(slot["start"]), float(slot["end"]), slot))
    raw_bounds.append(("outro", float(body_end), float(total_sec), {"kind": "outro", "cfg": payload["config"]}))

    segments: list[dict] = []
    frame_cursor = 0
    for seg_idx, (label, st_s, ed_s, meta_obj) in enumerate(raw_bounds):
        f_start = frame_cursor
        f_end = n_frames if seg_idx == len(raw_bounds) - 1 else min(n_frames, max(f_start + 1, int(round(ed_s * FPS))))
        frame_cursor = f_end
        seg_subs = [s for s in subs if s[1] >= st_s - 0.1 and s[0] <= ed_s + 0.1]
        sig_payload = {
            "tpl": tpl_hash,
            "label": label,
            "f_start": f_start,
            "f_end": f_end,
            "fps": FPS,
            "scale": os.environ.get("WEB_SCALE_FACTOR", "2"),
            "pix_fmt": os.environ.get("VIDEO_PIX_FMT", "yuv420p10le"),
            "meta": meta_obj,
            "subs": seg_subs,
        }
        seg_hash = hashlib.sha256(json.dumps(sig_payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]
        seg_path = ep_cache_dir / f"{seg_idx:02d}_{label}_{seg_hash}.mp4"
        force_rework = (
            label.lower() in rework_set
            or str(seg_idx) in rework_set
            or label.replace("scene_", "").lstrip("0") in rework_set
        )
        segments.append({
            "idx": seg_idx,
            "label": label,
            "f_start": f_start,
            "f_end": f_end,
            "out_path": seg_path,
            "force_rework": force_rework,
            "beat_t": meta_obj.get("beat_t") if isinstance(meta_obj, dict) else None,
        })

    # 5. W1 + W2 + W6: 缓存命中跳过 + 双路并行渲染未命中分片 + 原子进度心跳
    total_segs = len(segments)
    progress_state = {"done": 0, "cached_hits": 0, "rendered": 0}
    progress_paths = [cache_root / "progress.json", work_dir / "progress.json"]

    def report_progress(label: str, cached: bool, seg_sec: float = 0.0):
        with _PROGRESS_LOCK:
            progress_state["done"] += 1
            if cached:
                progress_state["cached_hits"] += 1
            else:
                progress_state["rendered"] += 1
            done = progress_state["done"]
            elapsed_m = (time.time() - t0) / 60.0
            rem = total_segs - done
            avg_render_m = elapsed_m / max(1, progress_state["rendered"]) if progress_state["rendered"] else 0.0
            eta_m = round(rem * avg_render_m, 1) if progress_state["rendered"] else 0.0
            rec = {
                "engine": "v9.2_4k60_10bit_turbo",
                "track": track,
                "episode_title": merged_plan.get("episode_title"),
                "last_segment": label,
                "done_segments": done,
                "total_segments": total_segs,
                "pct": round((done / total_segs) * 100.0, 1),
                "cached_hits": progress_state["cached_hits"],
                "rendered_segments": progress_state["rendered"],
                "elapsed_min": round(elapsed_m, 1),
                "eta_min": eta_m,
                "disk_used_pct": _disk_usage_pct(cache_root),
                "updated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            for pp in progress_paths:
                atomic_write_json(pp, rec)
            tag = "CACHE HIT" if cached else f"RENDERED {seg_sec:.1f}s"
            print(f"[PROGRESS {rec['pct']:5.1f}%] {done}/{total_segs} {label} ({tag}) | elapsed={rec['elapsed_min']}m eta={rec['eta_min']}m /data={rec['disk_used_pct']}%", flush=True)

    pending: list[dict] = []
    for seg in segments:
        p = seg["out_path"]
        if not seg["force_rework"] and p.exists() and p.stat().st_size > 20_000:
            report_progress(seg["label"], cached=True)
        else:
            pending.append(seg)

    req_workers = int(os.environ.get("RENDER_WORKERS", "2"))
    avail_gib = _available_ram_gib()
    if req_workers > 1 and avail_gib < 5.5:
        print(f"[RAM GUARD] MemAvailable={avail_gib} GiB < 5.5 GiB -> safely downgrading RENDER_WORKERS from {req_workers} to 1", flush=True)
        req_workers = 1
    workers = max(1, min(req_workers, len(pending) or 1))
    x264_threads = max(1, 4 // workers)
    nice_pfx = _nice_prefix(-5)
    chrome_bin = _find_chromium()

    if rework_set and len(pending) == total_segs and total_segs > 2:
        print("[REWORK NOTICE] Audio/timeline hash changed — scene cache invalidated; switching to full episode re-render.", flush=True)
    print(
        f"[WEB ENGINE v9.2 · 4K 60fps 10-bit Turbo] total_frames={n_frames} ({total_sec:.1f}s @ {FPS}fps) | "
        f"segments={total_segs} (cache_hits={total_segs - len(pending)}, to_render={len(pending)}) | "
        f"workers={workers} x264_threads={x264_threads} /data={disk_pct}%",
        flush=True,
    )

    if pending:
        # LPT (Longest-Processing-Time-First) bin packing across workers to eliminate tail wait
        buckets: list[list[dict]] = [[] for _ in range(workers)]
        loads = [0 for _ in range(workers)]
        for seg in sorted(pending, key=lambda s: s["f_end"] - s["f_start"], reverse=True):
            min_w = min(range(workers), key=lambda i: loads[i])
            buckets[min_w].append(seg)
            loads[min_w] += seg["f_end"] - seg["f_start"]

        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [
                ex.submit(
                    _render_segment_worker,
                    w_id,
                    bkt,
                    chrome_bin,
                    html_text,
                    payload_json,
                    x264_threads,
                    nice_pfx,
                    report_progress,
                )
                for w_id, bkt in enumerate(buckets)
                if bkt
            ]
            for fut in as_completed(futs):
                fut.result()

    # 6. W1: 秒级无损 concat 拼接全部镜头分片 + 混入母带音频
    concat_list = work_dir / "segments_concat.txt"
    concat_list.write_text(
        "\n".join(f"file '{seg['out_path'].resolve()}'" for seg in segments),
        encoding="utf-8",
    )
    out_tmp = out_mp4.with_suffix(".muxing.mp4")
    subprocess.run([
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-i", str(master_wav),
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-movflags", "+faststart",
        "-shortest", str(out_tmp),
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.replace(out_tmp, out_mp4)
    print(f"[WEB ENGINE v9.2] Complete in {time.time()-t0:.1f}s -> {out_mp4}", flush=True)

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


def _extract_hero_metric(merged_plan: dict) -> tuple[str, str]:
    """提取封面 B（大字核心数据冲击版）的冲击数字与 <=8 字短标题。"""
    metric = (merged_plan.get("thumb_metric") or "").strip()
    if not metric:
        title = merged_plan.get("episode_title") or ""
        m = re.search(r"([+-]?\d+(?:\.\d+)?(?:%|倍|x|亿|万|nm|GB|T))", title)
        if m:
            metric = m.group(1)
        else:
            for sc in (merged_plan.get("scenes") or []):
                for k in ("big_stat", "kpi", "value", "metric"):
                    v = str(sc.get(k) or "").strip()
                    if v and len(v) <= 10:
                        metric = v
                        break
                if metric:
                    break
    if not metric:
        metric = "深度复盘"
    hl = (merged_plan.get("thumb_headline") or "").strip()
    if not hl:
        raw_t = (merged_plan.get("episode_title") or "核心命门拆解").strip()
        hl = re.split(r"[：:，,—\-]", raw_t)[0][:8]
    return metric[:10], hl[:10]


def generate_youtube_thumbnail_pair(
    merged_plan: dict, first_photo: Path | None, out_a: Path, out_b: Path
) -> tuple[Path, Path]:
    """生成 YouTube 封面双版 A/B 备选（A=实景冲突版, B=大字核心数据冲击版），供 Checkpoint 2 二选一。"""
    generate_youtube_thumbnail(merged_plan, first_photo, out_a)

    tw, th = 1280, 720
    bg = Image.new("RGB", (tw, th), (9, 11, 16))
    if first_photo and first_photo.exists():
        try:
            im = Image.open(first_photo).convert("RGB")
            r = max(tw / im.width, th / im.height)
            im = im.resize((int(im.width * r), int(im.height * r)), Image.Resampling.LANCZOS)
            x0, y0 = (im.width - tw) // 2, (im.height - th) // 2
            bg = im.crop((x0, y0, x0 + tw, y0 + th))
            bg = bg.filter(ImageFilter.GaussianBlur(radius=3))
            bg = ImageEnhance.Brightness(bg).enhance(0.24)
        except Exception:
            pass

    canvas = bg.convert("RGBA")
    ov = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    # 暗黑网格底纹 + 顶部红金告警边线
    for gx in range(0, tw, 64):
        d.line([(gx, 0), (gx, th)], fill=(255, 255, 255, 10), width=1)
    for gy in range(0, th, 64):
        d.line([(0, gy), (tw, gy)], fill=(255, 255, 255, 10), width=1)
    d.rectangle([(0, 0), (tw, 10)], fill=(225, 29, 72, 255))

    brand = (merged_plan.get("report_name") or "FRONTIER LAB").strip()[:22]
    d.rounded_rectangle([(68, 56), (430, 108)], radius=8, fill=(225, 29, 72, 235))
    d.text((88, 66), brand, font=font(28), fill=(255, 255, 255, 255))

    metric, hl = _extract_hero_metric(merged_plan)
    f_metric = font(176) if len(metric) <= 5 else font(138)
    d.text((68, 150), metric, font=f_metric, fill=(251, 191, 36, 255))

    f_hl = font(92)
    d.text((68, 375), hl, font=f_hl, fill=(255, 255, 255, 255))

    sub = (merged_plan.get("episode_subtitle") or merged_plan.get("episode_title") or "").strip()
    if sub:
        f_sub = font(34)
        y_sub = 515
        for ln in _wrap_smart(sub, f_sub, max_px=1120, max_lines=2):
            d.text((68, y_sub), ln, font=f_sub, fill=(203, 213, 225, 240))
            y_sub += 48

    out_b.parent.mkdir(parents=True, exist_ok=True)
    Image.alpha_composite(canvas, ov).convert("RGB").save(out_b, "JPEG", quality=93)
    return out_a, out_b
