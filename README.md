# 前沿科技与投研日报 · 四赛道全自动黑科技视频 -> YouTube 流水线

本仓库包含 **4 条独立定时的 GitHub Actions 视频流水线**，自动采集一手信源、调用 Gemini 生成双人深度对谈与「每条附见解与建议」分镜、渲染 1080p 黑科技视觉卡片与实时波形，并**直接自动上传到你的 YouTube 频道**（自带章节时间轴与原文链接）：

| 独立工作流 | 触发周期（北京时间） | 默认时长 | 栏目口径 |
| :--- | :--- | :--- | :--- |
| `01 Daily Frontier Tech Briefing` (`daily_briefing.yml`) | 每日 06:00（东京 07:00） | 35 分钟 | GitHub 精选 + AI 圈前沿主日报（每条附见解与建议） |
| `02 美股指数与英伟达每日观察` (`weekday_us_stocks.yml`) | 交易日周一至五 07:15 | 20 分钟 | 四层结构 + 英伟达 NVDA 固定单列 |
| `03 国家趋势与行业风向周记` (`weekly_macro_policy.yml`) | 每周一 06:30 | 25 分钟 | 宏观与自动化/嵌入式政策原文 + 1–3 年转型影响 |
| `04 每周深度反省与 Top 10 周记` (`weekly_reflection.yml`) | 每周五 20:00 | 25 分钟 | 基于本周归档的五维度复盘 + 本周 Top 10 |

## 一次性配置（约 5 分钟）

1. 在 Google Cloud Console 开启 **YouTube Data API v3**，创建 **Desktop app** OAuth 客户端（并将自己的 Gmail 加进 OAuth Test users），下载 `client_secret.json` 放到项目根目录，运行：
   ```bash
   pip install google-auth-oauthlib
   python scripts/auth_youtube.py
   ```
2. 打开仓库 `Settings -> Secrets and variables -> Actions`，新增 4 个 Secrets：
   - `GEMINI_API_KEY`
   - `YT_CLIENT_ID`
   - `YT_CLIENT_SECRET`
   - `YT_REFRESH_TOKEN`
3. 在仓库 `Actions` 页面任选一条工作流点 **Run workflow** 即可立刻试跑验证。
