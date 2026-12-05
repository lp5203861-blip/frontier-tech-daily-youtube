"""
黑科技极简风 原生 4K (3840x2160) 视觉卡片渲染器（WeasyPrint 矢量 PDF + pypdfium2 / Poppler 192 DPI）
底部预留充足安全区，给双语字幕 + 实时音频波形 + 进度条互不遮挡。
"""
import html
import shutil
import subprocess
from pathlib import Path
import weasyprint
import pypdfium2 as pdfium
from PIL import Image

COMMON_CSS = """
@page { size: 1920px 1080px; margin: 0; }
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body {
  width: 1920px; height: 1080px; overflow: hidden;
  background: #070A0F; color: #F1F5F9;
  font-family: "Noto Sans CJK SC", "Noto Sans", "WenQuanYi Micro Hei", sans-serif;
}
.canvas {
  position: relative; width: 1920px; height: 1080px;
  padding: 50px 92px 210px 92px;
  background-color: #070A0F;
  background-image:
    radial-gradient(circle at 82% 16%, rgba(56, 189, 248, 0.11) 0%, rgba(7, 10, 15, 0) 44%),
    linear-gradient(rgba(148, 163, 184, 0.045) 1px, transparent 1px),
    linear-gradient(90deg, rgba(148, 163, 184, 0.045) 1px, transparent 1px);
  background-size: 100% 100%, 64px 64px, 64px 64px;
}
.canvas.insight-theme {
  background-image:
    radial-gradient(circle at 85% 18%, rgba(245, 158, 11, 0.11) 0%, rgba(7, 10, 15, 0) 46%),
    linear-gradient(rgba(148, 163, 184, 0.045) 1px, transparent 1px),
    linear-gradient(90deg, rgba(148, 163, 184, 0.045) 1px, transparent 1px);
  background-size: 100% 100%, 64px 64px, 64px 64px;
}
.topbar {
  display: flex; justify-content: space-between; align-items: center;
  padding-bottom: 18px; border-bottom: 1px solid rgba(255, 255, 255, 0.09);
}
.brand {
  display: flex; align-items: center;
  font-family: "Noto Sans Mono CJK SC", monospace;
  font-size: 19px; letter-spacing: 2px; color: #94A3B8;
}
.brand-dot {
  display: inline-block; width: 10px; height: 10px; border-radius: 2px;
  background: #38BDF8; margin-right: 14px;
}
.insight-theme .brand-dot { background: #F59E0B; }
.meta-right { font-family: "Noto Sans Mono CJK SC", monospace; font-size: 19px; color: #64748B; }
.meta-right span { margin-left: 24px; }
.meta-right strong { color: #CBD5E1; font-weight: 600; margin-left: 24px; }
.main { margin-top: 34px; }
.kicker {
  font-family: "Noto Sans Mono CJK SC", monospace;
  font-size: 20px; letter-spacing: 2px; color: #38BDF8; margin-bottom: 14px;
}
.insight-theme .kicker { color: #F59E0B; }
.kicker-line {
  display: inline-block; width: 32px; height: 2px; background: #38BDF8;
  vertical-align: middle; margin-right: 12px;
}
.insight-theme .kicker-line { background: #F59E0B; }
h1 { font-size: 66px; line-height: 1.18; font-weight: 700; color: #F8FAFC; }
h2 { font-size: 46px; line-height: 1.22; font-weight: 700; color: #F8FAFC; margin-bottom: 26px; }
.subtitle { font-size: 26px; line-height: 1.5; color: #94A3B8; max-width: 1380px; margin-top: 18px; }
.row-2 { display: flex; justify-content: space-between; align-items: stretch; }
.col-left-narrow { width: 41%; }
.col-right-wide { width: 56%; }
.col-half { width: 48.5%; }
.panel {
  background: rgba(15, 21, 32, 0.88);
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 16px; padding: 32px 38px;
}
.panel-accent {
  background: rgba(18, 22, 31, 0.92);
  border: 1px solid rgba(245, 158, 11, 0.35);
  border-radius: 16px; padding: 32px 38px;
}
.big-metric {
  font-family: "Noto Sans Mono CJK SC", monospace;
  font-size: 104px; font-weight: 700; line-height: 1.04; color: #38BDF8;
}
.big-metric-label { font-size: 24px; color: #E2E8F0; margin-top: 12px; font-weight: 600; }
.big-metric-sub { font-size: 19px; color: #64748B; margin-top: 6px; }
.stat-row {
  display: flex; justify-content: space-between;
  margin-top: 26px; padding-top: 22px; border-top: 1px solid rgba(255, 255, 255, 0.09);
}
.stat-box { width: 48%; }
.stat-val { font-family: "Noto Sans Mono CJK SC", monospace; font-size: 32px; font-weight: 700; color: #F8FAFC; }
.stat-lbl { font-size: 17px; color: #94A3B8; margin-top: 5px; }
.bullet-item {
  display: flex; align-items: flex-start; margin-bottom: 20px;
  font-size: 24px; line-height: 1.48; color: #E2E8F0;
}
.bullet-item:last-child { margin-bottom: 0; }
.bullet-num {
  font-family: "Noto Sans Mono CJK SC", monospace; font-size: 19px; font-weight: 700;
  color: #38BDF8; width: 40px; flex-shrink: 0; padding-top: 4px;
}
.insight-num { color: #F59E0B; }
.bullet-text strong { color: #FFFFFF; font-weight: 700; }
.agenda-grid { display: flex; flex-wrap: wrap; justify-content: space-between; margin-top: 30px; }
.agenda-card {
  width: 48.8%; background: rgba(15, 21, 32, 0.86);
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 14px; padding: 18px 26px; margin-bottom: 16px;
}
.agenda-idx { font-family: "Noto Sans Mono CJK SC", monospace; font-size: 16px; color: #38BDF8; margin-bottom: 6px; }
.agenda-title { font-size: 24px; font-weight: 700; color: #F8FAFC; }
.footer-progress {
  position: absolute; left: 92px; right: 92px; bottom: 26px;
  display: flex; justify-content: space-between; align-items: center;
  font-family: "Noto Sans Mono CJK SC", monospace; font-size: 17px; color: #64748B;
}
.progress-track { width: 520px; height: 4px; background: rgba(255, 255, 255, 0.12); border-radius: 2px; overflow: hidden; }
.progress-fill { height: 100%; background: #38BDF8; }
.insight-theme .progress-fill { background: #F59E0B; }
"""


def _esc(val: str) -> str:
    return html.escape(str(val or ""))


def _wrap_page(idx: int, total: int, date_str: str, label: str, body: str, source_note: str, insight: bool = False) -> str:
    pct = int(round((idx / total) * 100))
    cls = "canvas insight-theme" if insight else "canvas"
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><style>{COMMON_CSS}</style></head>
<body><div class="{cls}">
  <div class="topbar">
    <div class="brand"><span class="brand-dot"></span><span>FRONTIER TECH DAILY // 4K UHD BRIEFING</span></div>
    <div class="meta-right"><span>{_esc(date_str)}</span><strong>{_esc(label)}</strong><span>{idx:02d} / {total:02d}</span></div>
  </div>
  <div class="main">{body}</div>
  <div class="footer-progress">
    <span>{_esc(source_note)}</span>
    <div class="progress-track"><div class="progress-fill" style="width:{pct}%"></div></div>
    <span>4K · BILINGUAL · DUAL-HOST</span>
  </div>
</div></body></html>"""


def _pdf_to_4k_png(pdf_p: Path, png_p: Path):
    if shutil.which("pdftoppm"):
        subprocess.run(["pdftoppm", "-png", "-r", "192", "-singlefile", str(pdf_p), str(png_p.with_suffix(""))], check=True)
    else:
        doc = pdfium.PdfDocument(str(pdf_p))
        page = doc[0]
        # 192 DPI / 72 DPI = 2.6667x -> exact 3840x2160 native 4K
        pil_img = page.render(scale=192 / 72).to_pil()
        pil_img.save(png_p)
        doc.close()
    im = Image.open(png_p)
    if im.size != (3840, 2160):
        im.resize((3840, 2160), Image.Resampling.LANCZOS).save(png_p)


def render_all_slides(plan: dict, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    date_str = plan.get("date", "")
    topics = plan.get("topics", [])
    total = 2 + len(topics) * 2
    pages_html = []

    agenda_cards = "".join(
        f'<div class="agenda-card"><div class="agenda-idx">TOPIC {i:02d} // {_esc(t.get("category"))}</div>'
        f'<div class="agenda-title">{_esc(t.get("short_title"))}</div></div>'
        for i, t in enumerate(topics[:6], 1)
    )
    pages_html.append(_wrap_page(
        1, total, date_str, "OVERVIEW",
        f'<div class="kicker"><span class="kicker-line"></span>{_esc(plan.get("report_name", "前沿科技日报"))} · {_esc(date_str)}</div>'
        f'<h1>{_esc(plan.get("episode_title"))}</h1>'
        f'<p class="subtitle">{_esc(plan.get("episode_subtitle"))}</p>'
        f'<div class="agenda-grid">{agenda_cards}</div>',
        "HOSTS: 陆远 & 苏晴 · 每则动态附 GEMINI 见解与建议",
    ))

    slide_idx = 2
    for t_idx, t in enumerate(topics, 1):
        sub_stats_html = "".join(
            f'<div class="stat-box"><div class="stat-val">{_esc(s.get("value"))}</div>'
            f'<div class="stat-lbl">{_esc(s.get("label"))}</div></div>'
            for s in t.get("sub_stats", [])[:2]
        )
        bullets_html = "".join(
            f'<div class="bullet-item"><span class="bullet-num">{b_idx:02d}</span>'
            f'<div class="bullet-text"><strong>{_esc(b.get("title"))}：</strong>{_esc(b.get("body"))}</div></div>'
            for b_idx, b in enumerate(t.get("news_bullets", [])[:3], 1)
        )
        pages_html.append(_wrap_page(
            slide_idx, total, date_str, f"TOPIC {t_idx:02d} · NEWS",
            f'<div class="kicker"><span class="kicker-line"></span>TOPIC {t_idx:02d} // {_esc(t.get("category"))}</div>'
            f'<h2>{_esc(t.get("headline"))}</h2>'
            f'<div class="row-2">'
            f'  <div class="panel col-left-narrow">'
            f'    <div class="big-metric">{_esc(t.get("hero_metric"))}</div>'
            f'    <div class="big-metric-label">{_esc(t.get("hero_metric_label"))}</div>'
            f'    <div class="big-metric-sub">{_esc(t.get("hero_metric_sub"))}</div>'
            f'    <div class="stat-row">{sub_stats_html}</div>'
            f'  </div>'
            f'  <div class="panel col-right-wide">{bullets_html}</div>'
            f'</div>',
            f'SOURCE: {str(t.get("source_name", "")).upper()} ({date_str})',
            insight=False,
        ))
        slide_idx += 1

        insights_html = "".join(
            f'<div class="bullet-item"><span class="bullet-num insight-num">{chr(64+i)}</span>'
            f'<div class="bullet-text"><strong>{_esc(item.get("title"))}：</strong>{_esc(item.get("body"))}</div></div>'
            for i, item in enumerate(t.get("insights", [])[:2], 1)
        )
        advice_html = "".join(
            f'<div class="bullet-item"><span class="bullet-num">{i:02d}</span>'
            f'<div class="bullet-text"><strong>{_esc(item.get("title"))}：</strong>{_esc(item.get("body"))}</div></div>'
            for i, item in enumerate(t.get("advice", [])[:2], 1)
        )
        pages_html.append(_wrap_page(
            slide_idx, total, date_str, f"TOPIC {t_idx:02d} · INSIGHT",
            f'<div class="kicker"><span class="kicker-line"></span>GEMINI 见解与实战建议 // TOPIC {t_idx:02d}</div>'
            f'<h2>{_esc(t.get("insight_headline"))}</h2>'
            f'<div class="row-2">'
            f'  <div class="panel-accent col-half"><div class="kicker" style="margin-bottom:16px;">核心见解</div>{insights_html}</div>'
            f'  <div class="panel col-half"><div class="kicker" style="color:#38BDF8;margin-bottom:16px;">给开发者的实操建议</div>{advice_html}</div>'
            f'</div>',
            f'GEMINI ANALYSIS & ACTIONABLE ADVICE // TOPIC {t_idx:02d}',
            insight=True,
        ))
        slide_idx += 1

    pages_html.append(_wrap_page(
        total, total, date_str, "WRAP UP",
        f'<div class="kicker"><span class="kicker-line"></span>BRIEFING COMPLETE // {_esc(date_str)}</div>'
        f'<h1>本期深度视频讲解播报完毕</h1>'
        f'<p class="subtitle">完整原文链接、论文地址与章节跳转已附在视频简介区。下期准时再见。</p>',
        "AUTOMATED BY GITHUB ACTIONS + GEMINI + YOUTUBE 4K",
    ))

    png_paths = []
    for i, html_str in enumerate(pages_html, 1):
        pdf_p = out_dir / f"slide_{i:02d}.pdf"
        png_p = out_dir / f"slide_{i:02d}.png"
        weasyprint.HTML(string=html_str).write_pdf(str(pdf_p))
        _pdf_to_4k_png(pdf_p, png_p)
        png_paths.append(png_p)
        print(f"[SLIDE 4K] Rendered {png_p.name} ({Image.open(png_p).size})")
    return png_paths
