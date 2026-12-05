# 全自动 4K 双语黑科技视频 -> YouTube 流水线（五赛道独立版）

本仓库包含 **5 条独立定时的 GitHub Actions 4K 视频流水线**，默认全部输出 **原生 4K (`3840×2160`) + 毫秒级中英双语硬字幕 + 无版权自动闪避 BGM + 双人深度对谈 + 每条附 Gemini 见解与建议**，并直接上传到你的 YouTube 频道：

| 独立工作流 | 定时触发 | 默认时长 | 栏目口径 |
| :--- | :--- | :--- | :--- |
| `01 Daily Frontier Tech Briefing` (`daily_briefing.yml`) | 每日北京时间 06:00（东京 07:00） | 35 分钟 | GitHub 精选 + AI 圈前沿主日报 |
| `02 美股指数与英伟达每日观察` (`weekday_us_stocks.yml`) | 交易日周一至五 北京时间 07:15 | 20 分钟 | 四层结构 + 英伟达 NVDA 固定单列 |
| `03 国家趋势与行业风向周记` (`weekly_macro_policy.yml`) | 每周一 北京时间 06:30 | 25 分钟 | 宏观与自动化/嵌入式政策原文 + 1–3 年转型影响 |
| `04 每周深度反省与 Top 10 周记` (`weekly_reflection.yml`) | 每周五 北京时间 20:00 | 25 分钟 | 基于本周归档的五维度复盘 + 本周 Top 10 |
| `05 全圈层热门事件每日快报` (`daily_hot_events.yml`) | 每日北京时间 17:00（东京 18:00） | 30 分钟 | 不限圈子热门破圈事件，每件细说前因后果与深层逻辑 |

> 自定义 BGM：把任意 `.mp3` / `.wav` 放进 `assets/bgm/` 目录即可自动接管循环并启用人声自动闪避；目录为空时自动合成内置暗黑科技氛围 Pad。

## 一次性配置（约 5 分钟）

1. 在 Google Cloud Console 开启 **YouTube Data API v3**，创建 **Desktop app** OAuth 客户端（把自己的 Gmail 加进 Test users），下载 `client_secret.json` 放到项目根目录运行 `python scripts/auth_youtube.py`。
2. 在仓库 `Settings -> Secrets and variables -> Actions` 填入 4 个 Secrets：`GEMINI_API_KEY`、`YT_CLIENT_ID`、`YT_CLIENT_SECRET`、`YT_REFRESH_TOKEN`。
3. 进入仓库 `Actions` 页面任选工作流点 **Run workflow** 即可试跑。
