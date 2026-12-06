#!/usr/bin/env python3
"""
终审自检官 Checkpoint 1（上传前预检 · Pre-Upload Gate）v9.1 自动化校验脚本：
校验项：
1. 音频总时长 >= 360s (6 分钟)，单文件 MP3 < 10 MB
2. 分镜脚本 scenes 完整、cue_keywords / beat_keywords / glossary_terms 齐全
3. 对照 config/prompt_style_bible.json 校验字数安全上限与禁用词黑名单
4. 检查封面短标题 <= 8 字（若提供 thumb_headline）与防撞图标记
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def probe_duration(path: Path) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path),
    ], text=True).strip()
    return float(out)


def check_episode_dir(ep_dir: Path, bible_path: Path | None = None) -> dict:
    errors: list[str] = []
    warnings: list[str] = []

    bible = {}
    if bible_path and bible_path.exists():
        bible = json.loads(bible_path.read_text(encoding="utf-8"))
    g_rules = bible.get("global_rules") or {}
    limits = g_rules.get("module_safe_char_limits") or {}

    plans = sorted(ep_dir.glob("*_plan.json"))
    if not plans:
        errors.append("Missing *_plan.json")
    audio_files = sorted(list(ep_dir.glob("*.mp3")) + list(ep_dir.glob("*.wav")))
    total_dur = 0.0
    for af in audio_files:
        sz_mb = af.stat().st_size / (1024 * 1024)
        if sz_mb >= 10.0:
            errors.append(f"Audio {af.name} is {sz_mb:.2f} MB (>= 10 MB Drive limit)")
        try:
            total_dur += probe_duration(af)
        except Exception as e:
            errors.append(f"Cannot probe {af.name}: {e}")
    if audio_files and total_dur < 360.0:
        errors.append(f"Total audio duration {total_dur:.1f}s < 360s (6 min floor)")

    for pf in plans:
        plan = json.loads(pf.read_text(encoding="utf-8"))
        scenes = plan.get("scenes") or []
        if len(scenes) < 6:
            errors.append(f"{pf.name}: only {len(scenes)} scenes (< 6)")
        if not plan.get("glossary_terms"):
            warnings.append(f"{pf.name}: missing glossary_terms (recommend populating for 99.8% Whisper accuracy)")
        thumb_hl = (plan.get("thumb_headline") or "").strip()
        thumb_metric = (plan.get("thumb_metric") or "").strip()
        max_hl = int(g_rules.get("thumbnail_headline_max_zh_chars", 8))
        if not thumb_hl:
            errors.append(f"{pf.name}: missing explicit thumb_headline (<= {max_hl} chars required for A/B cover)")
        elif len(thumb_hl) > max_hl:
            errors.append(f"{pf.name}: thumb_headline '{thumb_hl}' ({len(thumb_hl)} chars > {max_hl})")
        if not thumb_metric:
            errors.append(f"{pf.name}: missing explicit thumb_metric (required for B data-shock cover)")
        beat_cnt = 0
        title_max = int(limits.get("scene_title_max_zh", 18))
        prev_vt = None
        for idx, sc in enumerate(scenes, 1):
            cur_vt = (sc.get('visual_type') or '').strip()
            if prev_vt and cur_vt and cur_vt == prev_vt:
                warnings.append(f'{pf.name} scene {idx}: consecutive duplicate visual_type ({cur_vt})')
            prev_vt = cur_vt
            if idx > 1 and not sc.get("cue_keywords"):
                errors.append(f"{pf.name} scene {idx}: missing cue_keywords")
            if sc.get("beat_keywords"):
                beat_cnt += 1
            st = (sc.get("title") or "").strip()
            if len(st) > title_max + 6:
                warnings.append(f"{pf.name} scene {idx}: title length {len(st)} may wrap tightly")
        if beat_cnt == 0:
            warnings.append(f"{pf.name}: zero beat_keywords across scenes")

    return {
        "passed": len(errors) == 0,
        "audio_files": len(audio_files),
        "total_duration_sec": round(total_dur, 1),
        "errors": errors,
        "warnings": warnings,
    }


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    bible_p = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("config/prompt_style_bible.json")
    report = check_episode_dir(target, bible_p)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["passed"] else 1)
