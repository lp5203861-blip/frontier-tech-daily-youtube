"""
YouTube Data API v3 自动断点续传 + 自动自定义封面上传模块
自动设置栏目与标题、章节时间戳、完整图文要点、原文链接、隐私状态与 1280x720 封面图。
"""
import os
import re
from pathlib import Path
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload


def _sanitize_yt_text(text: str) -> str:
    """YouTube Data API v3 严禁标题/简介中出现 '<' 或 '>' 字符及非法控制符。"""
    if not text:
        return ""
    s = str(text)
    s = s.replace("->", "→").replace("<-", "←")
    s = s.replace("<", "「").replace(">", "」")
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)
    return s.strip()


def build_youtube_description(plan: dict, chapters: list[tuple[str, str]]) -> str:
    lines = [
        f"【{plan.get('report_name', '前沿科技日报')}】{plan.get('episode_subtitle', '')}",
        "",
        "【章节跳转】",
    ]
    for ts, title in chapters:
        lines.append(f"{ts} {title}")

    lines += ["", "【本期议题、深度见解与信源直链】"]
    for i, t in enumerate(plan.get("topics", []), 1):
        lines.append(f"{i}. {t.get('headline')} ({t.get('source_name')})")
        if t.get("source_url"):
            lines.append(f"   原文：{t['source_url']}")
        if t.get("insights"):
            lines.append(f"   见解：{t['insights'][0].get('title')} - {t['insights'][0].get('body')}")
        if t.get("advice"):
            lines.append(f"   建议：{t['advice'][0].get('title')} - {t['advice'][0].get('body')}")
        lines.append("")

    return _sanitize_yt_text("\n".join(lines))[:4900]


def upload_to_youtube(
    mp4_path: Path,
    plan: dict,
    chapters: list[tuple[str, str]],
    thumb_path: Path | None = None,
) -> str:
    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    creds.refresh(Request())
    youtube = build("youtube", "v3", credentials=creds)

    prefix = plan.get("report_name", "前沿科技日报")
    raw_title = f"{prefix} {plan.get('date', '')}｜{plan.get('episode_title', '')}"
    title = _sanitize_yt_text(raw_title)[:100]
    description = build_youtube_description(plan, chapters)
    privacy = os.environ.get("YT_PRIVACY_STATUS", "private")

    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": [_sanitize_yt_text(t) for t in ["前沿科技日报", "AI", "英伟达", "嵌入式", "科技播客"]],
            "categoryId": "28",
            "defaultLanguage": "zh-Hans",
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(str(mp4_path), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"[YOUTUBE] Upload progress: {int(status.progress() * 100)}%")

    video_id = response["id"]
    url = f"https://youtu.be/{video_id}"
    print(f"[YOUTUBE] Uploaded successfully: {url} (privacy={privacy})")

    if thumb_path and thumb_path.exists() and thumb_path.stat().st_size < 2_000_000:
        try:
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(str(thumb_path), mimetype="image/jpeg"),
            ).execute()
            print(f"[YOUTUBE] Custom thumbnail uploaded: {thumb_path.name}")
        except Exception as e:
            print(f"[YOUTUBE] Custom thumbnail skipped (verify channel phone if 403): {e}")

    return url
