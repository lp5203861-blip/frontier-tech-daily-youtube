# 前沿科技日报 · 全自动黑科技视频 -> YouTube 流水线

每天早上自动抓取过去 24 小时前沿科技动态（arXiv / Hacker News / NVIDIA / Google AI / Hugging Face 等），调用 Gemini 生成 **30–60 分钟双人深度对话 + 每条动态附见解与实战建议**，渲染 1080p 黑科技视觉卡片与实时波形，并**直接自动上传到你的 YouTube 频道**（自动带章节跳转与原文链接）。

## 5 分钟上线步骤

### 1. 推送代码到你的 GitHub 仓库
新建一个 GitHub 仓库（公开或私有均可），把本压缩包内全部文件推送上去。

### 2. 获取 YouTube 上传令牌（只需做一次）
1. 打开 [Google Cloud Console](https://console.cloud.google.com/)，新建项目并启用 **YouTube Data API v3**。
2. 进入 **APIs & Services -> OAuth consent screen**，将你自己的 Gmail 添加为 **Test users**。
3. 进入 **Credentials -> Create Credentials -> OAuth client ID**，类型选 **Desktop app**，下载 `client_secret.json` 放到本项目根目录。
4. 本地安装依赖并运行授权脚本：
   ```bash
   pip install google-auth-oauthlib
   python scripts/auth_youtube.py
   ```
   浏览器登录你的 Google 账号授权后，终端会打印出 `YT_CLIENT_ID`、`YT_CLIENT_SECRET`、`YT_REFRESH_TOKEN`。

### 3. 在 GitHub 仓库配置 4 个 Secrets
打开仓库 `Settings -> Secrets and variables -> Actions -> New repository secret`，填入：
- `GEMINI_API_KEY`（来自 Google AI Studio）
- `YT_CLIENT_ID`
- `YT_CLIENT_SECRET`
- `YT_REFRESH_TOKEN`

### 4. 手动试跑一次 & 自动定时生效
进入仓库 `Actions -> Daily Frontier Tech Briefing to YouTube -> Run workflow` 即可立刻试跑一期。之后每天 **07:00（东京时间 / UTC 22:00）** 自动执行，08:00 前完成上传并更新 `data/latest.json`。

> 可选调整：在仓库 `Settings -> Variables` 中可添加 `TARGET_MINUTES`（默认 `35`，可设 `30`–`60`）或 `GEMINI_MODEL`（默认 `gemini-2.5-pro`）。
