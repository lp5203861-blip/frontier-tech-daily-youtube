"""
YouTube Data API v3 自动断点续传 + 自动自定义封面 + 四大主题固定播放列表自动分栏模块 (v9.2)
- 按四大主循环题材自动规范标题栏目标签、专属 Tags、章节时间戳与完整信源简介
- 自动归入 4 个固定有序播放列表（01 前沿AI与GitHub开源 / 02 美股与英伟达NVDA / 03 国家趋势与嵌入式转型 / 04 全球全圈层热门事件）
- 若当前 OAuth Refresh Token 仅授权 youtube.upload 权限，则安全降级跳过播放列表写入并明确提示，绝不阻塞视频上传
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

THEME_PLAYLISTS: dict[str, dict] = {
    "01_前沿AI与GitHub开源": {
        "playlist_title": "01｜前沿AI与GitHub开源深度拆解",
        "playlist_desc": "聚焦一线开源大模型、AI Agent、底层推理框架与 GitHub 爆款硬核项目的一手源码级深度解析。",
        "prefix": "【前沿AI与开源】",
        "tags": ["前沿AI", "GitHub开源", "大模型", "AI Agent", "科技深度"],
    },
    "02_美股与英伟达NVDA": {
        "playlist_title": "02｜美股与英伟达NVDA产业链追踪",
        "playlist_desc": "深挖英伟达 NVDA、台积电 CoWoS/HBM4 供应链、AI 算力资本开支与华尔街多空博弈。",
        "prefix": "【美股与英伟达】",
        "tags": ["美股", "英伟达", "NVDA", "半导体供应链", "财报拆解"],
    },
    "03_国家趋势与嵌入式转型": {
        "playlist_title": "03｜国家趋势与嵌入式硬核转型",
        "playlist_desc": "结合产业升级趋势与一线工程视角，拆解嵌入式、STM32/RTOS、工业自动化与工程师转型路线。",
        "prefix": "【趋势与嵌入式】",
        "tags": ["嵌入式", "STM32", "RTOS", "硬核工程", "产业趋势"],
    },
    "04_全球全圈层热门事件": {
        "playlist_title": "04｜全球热点与跨圈层深度观察",
        "playlist_desc": "穿透热搜表象，还原全球重大科技、商业与社会热点背后的底层逻辑与二阶影响。",
        "prefix": "【全球热点深挖】",
        "tags": ["全球热点", "深度观察", "商业逻辑", "科技财经"],
    },
}


def _sanitize_yt_text(text: str) -> str:
    """YouTube Data API v3 严禁标题/简介中出现 '<' 或 '>' 字符及非法控制符。"""
    if not text:
        return ""
    s = str(text)
    s = s.replace("->", "→").replace("<-", "←")
    s = s.replace("<", "「").replace(">", "」")
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)
    return s.strip()


def _resolve_theme_meta(plan: dict) -> dict:
    theme_key = (plan.get("theme") or "").strip()
    if theme_key in THEME_PLAYLISTS:
        return THEME_PLAYLISTS[theme_key]
    title_blob = f"{plan.get('report_name', '')} {plan.get('episode_title', '')}".lower()
    if any(k in title_blob for k in ("英伟达", "nvda", "美股", "cowos", "hbm", "fomc", "台积电")):
        return THEME_PLAYLISTS["02_美股与英伟达NVDA"]
    if any(k in title_blob for k in ("嵌入式", "stm32", "rtos", "国家趋势", "单片机", "自动化")):
        return THEME_PLAYLISTS["03_国家趋势与嵌入式转型"]
    if any(k in title_blob for k in ("github", "开源", "大模型", "agent", "llm", "ai")):
        return THEME_PLAYLISTS["01_前沿AI与GitHub开源"]
    return THEME_PLAYLISTS["04_全球全圈层热门事件"]


def _ensure_playlist_and_add(youtube, video_id: str, theme_meta: dict, privacy: str) -> str | None:
    """查找或创建对应主题固定播放列表，并将视频自动归栏；缺权限时优雅降级不报错。"""
    target_title = theme_meta["playlist_title"]
    try:
        res = youtube.playlists().list(part="snippet", mine=True, maxResults=50).execute()
        playlist_id = None
        for item in res.get("items", []):
            if (item.get("snippet") or {}).get("title") == target_title:
                playlist_id = item["id"]
                break
        if not playlist_id:
            created = youtube.playlists().insert(
                part="snippet,status",
                body={
                    "snippet": {
                        "title": target_title,
                        "description": theme_meta["playlist_desc"],
                        "defaultLanguage": "zh-Hans",
                    },
                    "status": {"privacyStatus": "public" if privacy == "public" else "unlisted"},
                },
            ).execute()
            playlist_id = created["id"]
            print(f"[YOUTUBE PLAYLIST] Created section playlist: '{target_title}' ({playlist_id})")

        youtube.playlistItems().insert(
            part="snippet",
            body={
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {"kind": "youtube#video", "videoId": video_id},
                }
            },
        ).execute()
        print(f"[YOUTUBE PLAYLIST] Added video {video_id} -> '{target_title}'")
        return playlist_id
    except Exception as e:
        print(f"[YOUTUBE PLAYLIST] Auto-playlist skipped (re-authorize token with 'youtube' scope to enable): {e}")
        return None


def build_youtube_description(plan: dict, chapters: list[tuple[str, str]], theme_meta: dict) -> str:
    lines = [
        f"{theme_meta['prefix']} {plan.get('episode_subtitle', '')}",
        f"所属分栏：{theme_meta['playlist_title']}",
        "",
        "【章节跳转】",
    ]
    for ts, title in chapters:
        lines.append(f"{ts} {title}")

    lines += ["", "【本期议题、深度见解与信源直链】"]
    for i, t in enumerate(plan.get("topics", []), 1):
        if isinstance(t, str):
            lines.append(f"{i}. {t}")
            lines.append("")
            continue
        if not isinstance(t, dict):
            continue
        headline = t.get("headline") or t.get("title") or ""
        src_name = t.get("source_name") or ""
        lines.append(f"{i}. {headline} ({src_name})" if src_name else f"{i}. {headline}")
        if t.get("source_url"):
            lines.append(f"   原文：{t['source_url']}")
        if t.get("insights"):
            ins = t["insights"][0]
            if isinstance(ins, dict):
                lines.append(f"   见解：{ins.get('title', '')} - {ins.get('body', '')}")
            else:
                lines.append(f"   见解：{ins}")
        if t.get("advice"):
            adv = t["advice"][0]
            if isinstance(adv, dict):
                lines.append(f"   建议：{adv.get('title', '')} - {adv.get('body', '')}")
            else:
                lines.append(f"   建议：{adv}")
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
        scopes=[
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube",
        ],
    )
    try:
        creds.refresh(Request())
    except Exception:
        # 兼容仅含 youtube.upload 权限的旧 Refresh Token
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
    theme_meta = _resolve_theme_meta(plan)

    raw_title = f"{theme_meta['prefix']}{plan.get('episode_title', '')}"
    title = _sanitize_yt_text(raw_title)[:100]
    description = build_youtube_description(plan, chapters, theme_meta)
    privacy = os.environ.get("YT_PRIVACY_STATUS", "private")

    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": [_sanitize_yt_text(t) for t in theme_meta["tags"]],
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

    _ensure_playlist_and_add(youtube, video_id, theme_meta, privacy)
    return url
