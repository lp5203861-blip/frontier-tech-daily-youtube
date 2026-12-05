"""
使用 Gemini API 按报告类型（report_type）生成：
1) 结构化黑科技视觉分镜 JSON（每条含“核心事实页 + Gemini 深度见解与实战建议页”）
2) 双人深度对话播客逐字稿（每句自带中文 text + 地道英文 en 双语字幕）
"""
import os
import json
import datetime
from google import genai
from google.genai import types

REPORT_PROMPTS = {
    "daily_ai_github": (
        "前沿科技与 GitHub 日报",
        "精选最具技术含金量的议题：覆盖昨日 GitHub 高增长开源项目完整档案、国内外前沿动态（规则级早期苗子与高热度双线入选，不限 AI 圈）、以及大厂/名人一手情报。大厂新开源必报，重要表态引原话注来源日期；讲复杂 AI/数学/底层原理必须用通俗比喻。",
    ),
    "weekday_us_stocks": (
        "美股指数与英伟达每日观察",
        "严格按四层结构拆解：1) 收盘事实与关键驱动；2) 未来事件日历（财报/宏观数据/发布会）；3) 主流机构观点对比；4) 有依据的概率式走势倾向（严禁拍脑袋喊涨跌）。其中英伟达（NVDA）必须固定单列为一个独立深度议题，并在财报日前重点提醒风险与机会。",
    ),
    "weekly_macro_policy": (
        "国家趋势与行业风向周记",
        "聚焦国家宏观趋势、工业自动化、智能制造、半导体与嵌入式扶持政策。涉及官方政策与重要表态必须引用原文核心表述并标注来源与发布日期；结尾议题必须给出未来 1–3 年行业走向，以及对自动化售后工程师转型嵌入式研发的具体影响与行动建议。",
    ),
    "weekly_reflection": (
        "每周深度反省与本周 Top 10 周记",
        "基于本周归档与前沿脉络，做一期高质量深度复盘（拒绝流水账）：包含五个维度剖析（技术主线判断、信源质量、盲点与误判、学习与工程转化效率、下周注意力分配），单列本周 Top 10 高价值信号榜，并附交付前自审与真实思考感受。",
    ),
    "daily_hot_events": (
        "全圈层热门事件每日快报",
        "不限圈子（横跨国际大事、商业财经、科技数码、影视游戏文娱、社会热点与科学破圈事件），精选过去 24 小时最受关注的 5–6 件热门事件。硬要求：拒绝一句话念标题，每一件都要细说！讲清事件起因与完整时间线、各方核心争议与利益博弈、背后的深层逻辑；随后必须给出 Gemini 独到见解与给普通人/从业者的现实启发或避坑建议。",
    ),
}


def generate_briefing_plan(
    news_items: list[dict],
    target_minutes: int = 35,
    report_type: str = "daily_ai_github",
) -> dict:
    api_key = os.environ["GEMINI_API_KEY"]
    model_name = os.environ.get("GEMINI_MODEL", "gemini-2.5-pro")
    client = genai.Client(api_key=api_key)

    today_str = datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=8))
    ).strftime("%Y.%m.%d")

    report_name, editorial_rule = REPORT_PROMPTS.get(
        report_type, REPORT_PROMPTS["daily_ai_github"]
    )
    target_chars = max(3200, min(14500, target_minutes * 230))
    topic_count = 4 if target_minutes <= 20 else (5 if target_minutes <= 35 else 7)

    news_blob = json.dumps(news_items[:36], ensure_ascii=False, indent=2)

    prompt = f"""你是顶级前沿科技与深度热点媒体总编兼播客制作人。今天是 {today_str}。
本期栏目：【{report_name}】
栏目硬口径：{editorial_rule}

请基于下方一手素材，制作一期约 {target_minutes} 分钟（总口播字数约 {target_chars} 字，拆分为 {topic_count} 个深度议题）的中文双人深度视频讲解。

严格要求：
1. 两位主播：
   - 陆远（男，硬核系统与商业博弈视角，犀利务实，不迎合）
   - 苏晴（女，叙事节奏极佳、擅长把复杂事件的前因后果讲透，清晰敏锐）
2. 每一个议题必须拆为两个连续环节：
   - 环节 A（news）：细说事件完整脉络、关键事实、各方立场与数据出处。
   - 环节 B（insight）：必须明确给出「Gemini 深度见解」与「现实启发/实操建议」，直指本质与盲点，拒绝正确废话。
3. 严禁编造素材里没有的事实、数字或链接；所有 source_url 必须原样来自下方素材（若素材为归档周复盘则填原条目链接或留空）。
4. 双语字幕硬要求：每条对话 turn 必须拆成适中长度（每句 18–38 个中文字，方便单行显示），并同时提供自然地道的英文翻译字段 "en"；不要使用 Markdown 符号、星号或括号动作提示。

请严格输出以下 JSON 结构：
{{
  "report_type": "{report_type}",
  "report_name": "{report_name}",
  "date": "{today_str}",
  "episode_title": "18字以内的主标题（不含日期）",
  "episode_subtitle": "一句30字以内的副标题概括本期核心主题",
  "intro_dialogue": [
    {{"speaker": "陆远", "text": "中文台词", "en": "English subtitle"}},
    {{"speaker": "苏晴", "text": "中文台词", "en": "English subtitle"}}
  ],
  "topics": [
    {{
      "category": "类别标签（如：国际大事 / 商业财经 / 游戏文娱 / 社会热点 / 前沿科技）",
      "short_title": "14字以内议题短标题",
      "headline": "26字以内主标题",
      "source_name": "来源媒体或机构名",
      "source_url": "素材中的原始URL",
      "hero_metric": "最震撼的核心数字或关键词，如 10× / $2.4B / 48h",
      "hero_metric_label": "核心数字或焦点说明（12字以内）",
      "hero_metric_sub": "背景或时间节点说明（20字以内）",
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
        {{"title": "4-10字建议标题", "body": "45字以内实操/启发建议"}},
        {{"title": "4-10字建议标题", "body": "45字以内实操/启发建议"}}
      ],
      "dialogue_news": [
        {{"speaker": "苏晴", "text": "中文台词", "en": "English subtitle"}},
        {{"speaker": "陆远", "text": "中文台词", "en": "English subtitle"}}
      ],
      "dialogue_insight": [
        {{"speaker": "陆远", "text": "中文台词", "en": "English subtitle"}},
        {{"speaker": "苏晴", "text": "中文台词", "en": "English subtitle"}}
      ]
    }}
  ],
  "outro_dialogue": [
    {{"speaker": "苏晴", "text": "中文台词", "en": "English subtitle"}},
    {{"speaker": "陆远", "text": "中文台词", "en": "English subtitle"}}
  ]
}}

本期原始素材如下：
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
    print(f"[INFO] [{report_type}] Generated bilingual plan: {plan.get('episode_title')} ({len(plan.get('topics', []))} topics)")
    return plan
