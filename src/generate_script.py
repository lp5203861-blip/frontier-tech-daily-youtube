"""
纯 GitHub Models 高深度播客编剧引擎（直接复用 GitHub Actions 内置 GITHUB_TOKEN）
支持 models.github.ai 与 models.inference.ai.azure.com 双端点回退、Markdown JSON 自动清洗与详细日志。
"""
import os
import re
import json
import time
import datetime
import requests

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
        "不限圈子（横跨国际大事、商业财经、科技数码、影视游戏文娱、社会热点与科学破圈事件），精选过去 24 小时最受关注的热门事件。硬要求：拒绝一句话念标题，每一件都要细说！讲清事件起因与完整时间线、各方核心争议与利益博弈、背后的深层逻辑；随后必须给出深度见解与给普通人/从业者的现实启发或避坑建议。",
    ),
}


def _extract_json(raw_text: str) -> dict:
    txt = (raw_text or "").strip()
    if not txt:
        raise ValueError("Empty content returned by model")
    # 清理 ```json ... ``` 包裹
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", txt, flags=re.DOTALL)
    if m:
        txt = m.group(1).strip()
    else:
        first = txt.find("{")
        last = txt.rfind("}")
        if first != -1 and last != -1 and last > first:
            txt = txt[first : last + 1]
    return json.loads(txt)


def _call_github_models(system_prompt: str, user_prompt: str, max_tokens: int = 4096) -> dict:
    token = os.environ["GITHUB_TOKEN"]
    primary_model = os.environ.get("GITHUB_MODEL", "openai/gpt-4.1")
    endpoints_and_models = [
        ("https://models.github.ai/inference/chat/completions", primary_model),
        ("https://models.github.ai/inference/chat/completions", "openai/gpt-4.1-mini"),
        ("https://models.github.ai/inference/chat/completions", "openai/gpt-4o-mini"),
        ("https://models.inference.ai.azure.com/chat/completions", "gpt-4o-mini"),
    ]
    seen = []
    for pair in endpoints_and_models:
        if pair not in seen:
            seen.append(pair)

    last_err = None
    for url, model in seen:
        for attempt in range(2):
            try:
                payload = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0.6,
                    "max_tokens": max_tokens,
                }
                if attempt == 0:
                    payload["response_format"] = {"type": "json_object"}
                resp = requests.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                    },
                    json=payload,
                    timeout=120,
                )
                if resp.status_code == 429:
                    print(f"[WARN] 429 rate-limit on {model}, sleeping...")
                    time.sleep(10 * (attempt + 1))
                    continue
                if resp.status_code >= 400:
                    raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:260]}")
                body = resp.json()
                content = body["choices"][0]["message"]["content"]
                return _extract_json(content)
            except Exception as e:
                last_err = e
                print(f"[WARN] GitHub Models ({url} | {model}, attempt {attempt+1}) failed: {e}")
                time.sleep(2)
    raise RuntimeError(f"GitHub Models failed across all candidates: {last_err}")


def generate_briefing_plan(
    news_items: list[dict],
    target_minutes: int = 35,
    report_type: str = "daily_ai_github",
) -> dict:
    today_str = datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=8))
    ).strftime("%Y.%m.%d")

    report_name, editorial_rule = REPORT_PROMPTS.get(
        report_type, REPORT_PROMPTS["daily_ai_github"]
    )
    topic_count = 3 if target_minutes <= 12 else (4 if target_minutes <= 22 else (5 if target_minutes <= 38 else 7))
    chars_per_topic = max(700, min(2300, int((target_minutes * 230) / topic_count)))

    news_blob = json.dumps(news_items[:36], ensure_ascii=False, indent=2)
    sys_prompt = (
        "你是顶级中文深度科技播客总编兼脚本导演。你的对话写得像《硅谷101》和《科技早知道》的王牌对谈："
        "口语自然、观点锐利、善用生活化比喻、两位主播有真实追问与观点碰撞，绝不说官话和正确废话。"
        "你必须严格输出合法 JSON 对象，绝不编造素材外的事实或 URL。"
    )

    outline_prompt = f"""今天是 {today_str}，本期栏目：【{report_name}】。
栏目口径：{editorial_rule}

请从下方素材中精选 {topic_count} 个最具价值的议题，输出本期总纲与开场/收尾双人对话：
- 陆远（男）：硬核系统架构与商业博弈视角，冷静犀利、喜欢追问底层逻辑与成本账。
- 苏晴（女）：叙事节奏大师、善于用通俗比喻把复杂技术和事件讲透，视角敏锐。
每句台词 18–36 个中文字，并附地道自然英文翻译 "en"，严禁 Markdown 符号。

严格输出 JSON：
{{
  "episode_title": "18字以内主标题（不含日期）",
  "episode_subtitle": "30字以内副标题",
  "intro_dialogue": [
    {{"speaker": "陆远", "text": "中文", "en": "English"}},
    {{"speaker": "苏晴", "text": "中文", "en": "English"}}
  ],
  "selected_topics": [
    {{
      "category": "简短类别",
      "short_title": "14字以内短标题",
      "source_name": "来源名",
      "source_url": "素材原始URL",
      "raw_context": "从素材提取的相关事实摘要"
    }}
  ],
  "outro_dialogue": [
    {{"speaker": "苏晴", "text": "中文", "en": "English"}},
    {{"speaker": "陆远", "text": "中文", "en": "English"}}
  ]
}}

原始素材：
{news_blob}
"""
    outline = _call_github_models(sys_prompt, outline_prompt, max_tokens=2500)
    selected = outline.get("selected_topics", [])[:topic_count]
    print(f"[INFO] [{report_type}] Outline ready: {outline.get('episode_title')} ({len(selected)} topics)")

    full_topics = []
    for idx, item in enumerate(selected, 1):
        topic_prompt = f"""今天是 {today_str}，栏目：【{report_name}】。
栏目硬口径：{editorial_rule}

请专门深度拆解第 {idx}/{len(selected)} 个议题，总口播字数目标约 {chars_per_topic} 中文字。
写作导演要求（决定播客好不好听的关键）：
1. 禁止干巴巴念新闻稿！用“抛悬念 → 讲透来龙去脉 → 举生活化比喻 → 互相追问质疑 → 亮出反共识洞察”的节奏。
2. 两位主播要有真实对话感，严禁互相拍彩虹屁或复读对方的话。
3. 分为两段：
   - dialogue_news（8–12 轮）：细说完整脉络、核心数据、技术原理/各方博弈。
   - dialogue_insight（6–10 轮）：亮出「深度见解」与「可落地实操/避坑建议」。
4. 每句 18–36 个中文字并附地道英文翻译 "en"，严禁 Markdown 符号或括号动作提示。

严格输出 JSON：
{{
  "category": "{item.get('category', '前沿动态')}",
  "short_title": "{item.get('short_title', '')}",
  "headline": "26字以内主标题",
  "source_name": "{item.get('source_name', '')}",
  "source_url": "{item.get('source_url', '')}",
  "hero_metric": "核心震撼数字或关键词（如 10× / $11.9B / 48h）",
  "hero_metric_label": "12字以内说明",
  "hero_metric_sub": "20字以内补充背景",
  "sub_stats": [
    {{"value": "短数值1", "label": "说明1"}},
    {{"value": "短数值2", "label": "说明2"}}
  ],
  "news_bullets": [
    {{"title": "4-8字小标题", "body": "35字以内精炼要点"}},
    {{"title": "4-8字小标题", "body": "35字以内精炼要点"}},
    {{"title": "4-8字小标题", "body": "35字以内精炼要点"}}
  ],
  "insight_headline": "26字以内见解主标题",
  "insights": [
    {{"title": "4-10字见解标题", "body": "45字以内深度分析"}},
    {{"title": "4-10字见解标题", "body": "45字以内深度分析"}}
  ],
  "advice": [
    {{"title": "4-10字建议标题", "body": "45字以内实操/启发建议"}},
    {{"title": "4-10字建议标题", "body": "45字以内实操/启发建议"}}
  ],
  "dialogue_news": [
    {{"speaker": "苏晴", "text": "中文", "en": "English"}},
    {{"speaker": "陆远", "text": "中文", "en": "English"}}
  ],
  "dialogue_insight": [
    {{"speaker": "陆远", "text": "中文", "en": "English"}},
    {{"speaker": "苏晴", "text": "中文", "en": "English"}}
  ]
}}

本议题原始信息：
{json.dumps(item, ensure_ascii=False, indent=2)}
"""
        t_data = _call_github_models(sys_prompt, topic_prompt, max_tokens=4096)
        full_topics.append(t_data)
        print(f"[INFO] [{report_type}] Topic {idx}/{len(selected)} scripted: {t_data.get('headline')}")
        time.sleep(2)

    return {
        "report_type": report_type,
        "report_name": report_name,
        "date": today_str,
        "episode_title": outline.get("episode_title", report_name),
        "episode_subtitle": outline.get("episode_subtitle", ""),
        "intro_dialogue": outline.get("intro_dialogue", []),
        "topics": full_topics,
        "outro_dialogue": outline.get("outro_dialogue", []),
    }
