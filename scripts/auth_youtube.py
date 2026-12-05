"""
一次性 YouTube OAuth 授权脚本（在本地电脑运行一次，获取长期 Refresh Token 填进 GitHub Secrets）
用法：
1. 在 Google Cloud Console 开启 YouTube Data API v3，创建 OAuth 桌面应用客户端，下载 client_secret.json 放到项目根目录
2. 运行: python scripts/auth_youtube.py
3. 浏览器登录你的 YouTube 账号授权后，终端会打印 YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN
"""
import json
from pathlib import Path
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def main():
    secret_file = Path("client_secret.json")
    if not secret_file.exists():
        print("请先从 Google Cloud Console 下载 client_secret.json 放到当前目录。")
        return

    flow = InstalledAppFlow.from_client_secrets_file(str(secret_file), SCOPES)
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")

    raw = json.loads(secret_file.read_text(encoding="utf-8"))
    info = raw.get("installed") or raw.get("web")

    print("\n=== 请将以下 3 个值填入 GitHub 仓库 Settings -> Secrets -> Actions ===")
    print(f"YT_CLIENT_ID     = {info['client_id']}")
    print(f"YT_CLIENT_SECRET = {info['client_secret']}")
    print(f"YT_REFRESH_TOKEN = {creds.refresh_token}")


if __name__ == "__main__":
    main()
