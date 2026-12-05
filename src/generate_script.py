"""
使用 Gemini API 将前沿科技素材编排为：
1) 结构化黑科技视觉分镜 JSON（每条动态含“新闻页 + Gemini 见解与实战建议页”）
2) 30-60 分钟双人深度对话播客逐字稿（陆远 & 苏晴）
"""
import os
import json
import datetime
from google import genai
from google.genai import types


def generate_briefing_plan(news_items: list[dict], target_minutes: int = 35) -> dict:
    api_key = os.environ["GEMINI_API_KEY"]
    model_name = os.environ.get("GEMINI_MODEL", "gemini-2.5-pro")
    client = genai.Client(api_key=api_key)

    today_str = datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=9))
    ).strftime("%Y.%m.%d")

    # 按 230 字/分钟估算总字数与话题数
    target_chars = max(5000, min(14500, target_minutes * 230))
    topic_count = 5 if target_minutes <= 35 else 7

    news_blob = json.dumps(news_items[:36], ensure_ascii=False, indent=2)

    prompt = f"""你是顶级前沿科技媒体总编兼播客制作人。今天是 {today_str}。
请从下方过去 24-48 小时的真实前沿科技素材中，精选最具技术含金量、非水文的 {topic_count} 个硬核议题（优先覆盖：AI 大模型/推理架构、Agent、算力芯片、具身智能/机器人、硬核开源工程、端侧/嵌入式 AI），生成一期约 {target_minutes} 分钟（总口播字数约 {target_chars} 字）的中文双人深度科技日报。

严格要求：
1. 两位主播：
   - 陆远（男，硬核工程与系统架构视角，犀利务实）
   - 苏晴（女，前沿产业与产品落地视角，敏锐流畅）
2. 每一个议题必须拆为两个连续环节：
   - 环节 A（news）：讲清事实、底层原理、关键数字与实测数据。
   - 环节 B（insight）：必须明确给出「Gemini 深度见解」与「给开发者的实操建议」，拒绝正确废话，落到架构选型、工具链或趋势判断。
3. 严禁编造素材里没有的事实、数字或链接；所有 source_url 必须原样来自下方素材。
4. 对话口语自然、有来有往，不要使用 Markdown 符号、括号动作提示或星号；数字与英文缩写尽量自然可读。

请严格输出以下 JSON 结构（不要包裹多余解释）：
{{
  "date": "{today_str}",
  "episode_title": "18字以内的主标题（不含日期）",
  "episode_subtitle": "一句30字以内的副标题概括今日核心主题",
  "intro_dialogue": [
    {{"speaker": "陆远", "text": "..."}},
    {{"speaker": "苏晴", "text": "..."}}
  ],
  "topics": [
    {{
      "category": "例如：推理架构 / 具身智能 / 开源模型",
      "short_title": "14字以内议题短标题",
      "headline": "26字以内主标题",
      "source_name": "来源媒体或机构名",
      "source_url": "素材中的原始URL",
      "hero_metric": "最震撼的核心数字，如 10× 或 $11.9B 或 400K",
      "hero_metric_label": "核心数字说明（12字以内）",
      "hero_metric_sub": "测试条件或补充背景（20字以内）",
      "sub_stats": [
        {{"value": "短数值1", "label": "说明1"}},
        {{"value": "短数值2", "label": "说明2"}}
      ],
      "news_bullets": [
        {{"title": "4-8字小标题", "body": "35字以内精炼要点"}},
        {{"title": "4-8字小标题", "body": "35字以内精炼要点"}},
        {{"title": "4-8字小标题", "body": "35字以内精炼要点"}}
      ],
      "insight_headline": "26字以内的深度见解主标题",
      "insights": [
        {{"title": "4-10字见解标题", "body": "45字以内深度分析"}},
        {{"title": "4-10字见解标题", "body": "45字以内深度分析"}}
      ],
      "advice": [
        {{"title": "4-10字建议标题", "body": "45字以内实操建议"}},
        {{"title": "4-10字建议标题", "body": "45字以内实操建议"}}
      ],
      "dialogue_news": [
        {{"speaker": "苏晴", "text": "..."}},
        {{"speaker": "陆远", "text": "..."}}
      ],
      "dialogue_insight": [
        {{"speaker": "陆远", "text": "..."}},
        {{"speaker": "苏晴", "text": "..."}}
      ]
    }}
  ],
  "outro_dialogue": [
    {{"speaker": "苏晴", "text": "..."}},
    {{"speaker": "陆远", "text": "..."}}
  ]
}}

今日原始素材如下：
{news_blob}
"""

    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.5,
        ),
    )
    plan = json.loads(response.text)
    print(f"[INFO] Generated briefing plan: {plan.get('episode_title')} ({len(plan.get('topics', []))} topics)")
    return plan
