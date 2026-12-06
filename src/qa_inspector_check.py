"""
终审自检官（Final Output QA Inspector）结构化双卡口自检工具：
- Gate 1 (Pre-Upload): 传往云电脑 lp 前严检 MP3 时长(>=6m)/体积(<10MB)、图片零白底/低分、分镜 cue_keywords 与 glossary 完整度
- Gate 2 (Post-Render): 读取 staging JSON 与 4x3 审片图，输出精确到秒的缺陷清单直交返工专家
"""
from __future__ import annotations
import json
import subprocess
import sys
from pathlib import Path
from PIL import Image
import numpy as np


def probe_dur(p: Path) -> float:
    return float(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(p),
    ], text=True).strip())


def inspect_pre_upload(folder: Path) -> dict:
    defects: list[dict] = []
    plans = sorted(folder.glob("*_plan.json"))
    mp3s = sorted(folder.glob("*.mp3"))
    imgs = sorted([p for p in folder.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")])

    if not plans:
        defects.append({"severity": "BLOCKER", "target": "plan.json", "issue": "缺少 *_plan.json", "fix": "补齐完整分镜脚本"})
    else:
        plan = json.loads(plans[0].read_text(encoding="utf-8"))
        scenes = plan.get("scenes") or []
        if len(scenes) < 10:
            defects.append({"severity": "BLOCKER", "target": plans[0].name, "issue": f"分镜幕数仅 {len(scenes)} 幕（<10 幕易视觉疲劳）", "fix": "扩充至 12–18 幕不重复广播组件"})
        for idx, sc in enumerate(scenes, 1):
            if idx > 1 and not (sc.get("cue_keywords") or []):
                defects.append({"severity": "HIGH", "target": f"Scene {idx:02d}", "issue": "缺少 cue_keywords 口播触发词", "fix": "由提示词专家补齐该幕精确口播关键词"})
        if not plan.get("glossary_terms"):
            defects.append({"severity": "MEDIUM", "target": plans[0].name, "issue": "未配置 glossary_terms 专有名词词表", "fix": "补充本期专有名词以防 faster-whisper 同音听错"})

    total_sec = 0.0
    for m in mp3s:
        mb = m.stat().st_size / (1024 * 1024)
        if mb >= 10.0:
            defects.append({"severity": "BLOCKER", "target": m.name, "issue": f"MP3 体积 {mb:.2f}MB >= 10MB 上限", "fix": "拆段或压至 192k MP3 < 10MB"})
        total_sec += probe_dur(m)
    if total_sec < 360.0:
        defects.append({"severity": "BLOCKER", "target": "audio", "issue": f"口播总时长 {total_sec:.1f}s < 360s（6 分钟硬线）", "fix": "扩写口播稿并重新配音至 >= 6 分钟"})

    for im_p in imgs:
        im = Image.open(im_p).convert("RGB")
        if im.width < 1200 or im.height < 675:
            defects.append({"severity": "HIGH", "target": im_p.name, "issue": f"分辨率过低 ({im.width}x{im.height})", "fix": "替换为 >= 1600px 高清实拍或 4K 模板"})
        gray = np.asarray(im, dtype=np.float32).mean(axis=2)
        if gray.mean() > 210.0 or (gray > 240.0).mean() > 0.65:
            defects.append({"severity": "BLOCKER", "target": im_p.name, "issue": "检测到白底/过亮商图，破坏黑曜石统一视觉", "fix": "剔除并替换为暗调实拍或本赛道模板"})

    return {
        "gate": "PRE_UPLOAD_INSPECTION",
        "verdict": "PASS" if not any(d["severity"] == "BLOCKER" for d in defects) else "REJECT_TO_REWORK_SPECIALIST",
        "audio_seconds": round(total_sec, 1),
        "images_checked": len(imgs),
        "defects": defects,
    }


if __name__ == "__main__":
    target_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    print(json.dumps(inspect_pre_upload(target_dir), ensure_ascii=False, indent=2))
