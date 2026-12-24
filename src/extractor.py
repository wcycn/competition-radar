from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date
from typing import Any

from bs4 import BeautifulSoup

from src.collectors.base import (
    build_http_client,
    clean_text,
    format_prize_cny,
    normalize_date_str,
    parse_prize_to_cny,
)
from src.models import Competition, RawCandidate, parse_iso_date

RECAP_NOISE_KEYWORDS = (
    "圆满收官",
    "圆满落幕",
    "正式收官",
    "收官",
    "获奖名单",
    "颁奖典礼",
    "圆满结束",
    "闭幕式",
    "总决赛落幕",
    "冠军诞生",
    "复盘",
)

ACTIVE_SIGNAL_KEYWORDS = (
    "启动",
    "开启报名",
    "报名开启",
    "开始报名",
    "火热报名",
    "正式开放",
    "征集",
    "招募",
    "开放申报",
)

COMPETITION_REQUIRED_KEYWORDS = (
    "大赛",
    "挑战赛",
    "竞赛",
    "校赛",
    "校园赛",
    "高校赛",
    "高校赛道",
    "算法赛",
    "编程赛",
    "创新赛",
    "精英赛",
    "选拔赛",
    "黑客松",
    "hackathon",
    "challenge",
    "competition",
    "锦标赛",
    "擂台赛",
    "评选",
)

EXTRACTION_SYSTEM_PROMPT = """你是一个严谨的计算机与人工智能竞赛信息抽取助手。
任务：根据给定的网页标题、URL 和正文，判断该页面是否是一场【正在报名或即将举办的真实计算机/AI竞赛】，并严格按 JSON 输出结构化信息。

硬性约束：
1. 严禁编造任何原文中未出现的日期、奖金数字、地点或链接。原文未提及的字段填 null 或 "未注明"。
2. 如果是往年已结束比赛的新闻回顾、颁奖典礼、收官报道、培训班广告、纯招聘帖或非技术活动，必须将 is_valid_competition 设为 false。
3. 各类高校校赛、校园赛、高校赛道、校企联合算子/AI赛（如华为昇腾/鲲鹏/鸿蒙校赛、智能基座赛事、中国高校计算机大赛等）均属于有效竞赛，应保留（is_valid_competition 设为 true），并在 eligibility 字段如实注明官方参赛资格（如“全国高校在校生”或“仅限XX大学本校生”）。
4. 优先从正文中提取真实的【官方报名/赛事主站链接】作为 official_url；若正文未给出其他官网链接，则保留输入 URL。
5. prize_pool_cny 请换算为人民币整数（元），例如“总奖金100万”填 1000000，“$50,000”填 360000；若未注明则填 null。
6. 日期统一格式为 YYYY-MM-DD；若无明确年份，结合当前日期合理判断，不确定则填 null。

必须严格返回单个 JSON 对象，字段如下：
{
  "is_valid_competition": true/false,
  "is_open": true/false,
  "name": "比赛官方名称",
  "organizer": "主办方名称",
  "domains": ["所属领域标签1", "所属领域标签2"],
  "official_url": "官方链接",
  "summary": "一句话简介（50字以内）",
  "prize_pool_cny": 1000000 或 null,
  "top_prize_cny": 200000 或 null,
  "prize_text": "原始奖金与福利描述，如未注明填'未注明'",
  "extra_perks": ["校招绿色通道", "算力券"],
  "registration_deadline": "YYYY-MM-DD 或 null",
  "submission_deadline": "YYYY-MM-DD 或 null",
  "schedule_summary": "关键时间轴概述",
  "location": "比赛地点（如：初赛线上，决赛深圳）",
  "participation_mode": "参赛方式（如：1-3人组队，官网报名并提交算子代码）",
  "eligibility": "参赛资格（如：高校在校生 / 不限，设高校赛道）",
  "student_friendly": true/false
}"""


def make_competition_id(url: str, title: str) -> str:
    digest = hashlib.sha1(f"{url}|{title}".encode("utf-8")).hexdigest()[:12]
    return f"comp-{digest}"


def is_likely_recap_noise(title: str, summary: str = "") -> bool:
    title_l = title.lower()
    if any(k in title for k in RECAP_NOISE_KEYWORDS):
        if not any(sig in title for sig in ACTIVE_SIGNAL_KEYWORDS):
            return True
    if not any(k in title_l or k in summary.lower() for k in COMPETITION_REQUIRED_KEYWORDS):
        return True
    return False


def fetch_page_text(url: str, max_chars: int = 5000) -> str:
    """Fetch readable page text with BeautifulSoup and optional Jina Reader fallback."""
    text = ""
    try:
        with build_http_client(timeout=12.0) as client:
            resp = client.get(url)
            if resp.status_code == 200 and "text/html" in resp.headers.get("content-type", "").lower():
                soup = BeautifulSoup(resp.text, "html.parser")
                for tag in soup(["script", "style", "noscript", "nav", "footer"]):
                    tag.decompose()
                text = clean_text(soup.get_text(" ", strip=True))
    except Exception:
        text = ""

    # Fallback to Jina Reader for JS-heavy non-WeChat pages when direct HTML is sparse
    if len(text) < 250 and "mp.weixin.qq.com" not in url:
        try:
            with build_http_client(timeout=15.0) as client:
                resp = client.get(f"https://r.jina.ai/{url}")
                if resp.status_code == 200:
                    jina_text = clean_text(resp.text)
                    if len(jina_text) > len(text):
                        text = jina_text
        except Exception:
            pass

    return text[:max_chars]


def _extract_domains_heuristic(text: str) -> list[str]:
    mapping = [
        (("算子", "cann", "cuda", "triton", "昇腾", "ascend", "昇思", "mindspore", "npu", "gpu"), "算子优化 / AI Infra"),
        (("大模型", "llm", "agent", "智能体", "文心", "通义", "deepseek", "ernie"), "大模型 / Agent"),
        (("自动驾驶", "具身", "机器人", "embodied"), "自动驾驶 / 具身智能"),
        (("视觉", "图像", "分割", "检测", "多模态", "cv", "cad", "三维"), "CV / 多模态"),
        (("安全", "ctf", "漏洞", "攻防"), "网络安全 / CTF"),
        (("鲲鹏", "kunpeng", "系统", "编译", "并行", "操作系统", "数据库", "hpc", "高性能计算"), "计算机系统 / 并行计算"),
        (("数据挖掘", "推荐", "预测", "风控", "金融"), "数据挖掘 / 算法"),
    ]
    lower = text.lower()
    found = [label for keys, label in mapping if any(k in lower for k in keys)]
    return found[:3] or ["计算机 / AI 竞赛"]


def _infer_organizer_from_text(title: str, summary: str, default_org: str) -> str:
    combined = f"{title} {summary}"
    known = [
        ("华为昇腾", ("昇腾", "ascend", "cann")),
        ("华为", ("华为", "鲲鹏", "鸿蒙", "昇思")),
        ("阿里巴巴 / 阿里云", ("阿里", "天池", "达摩院", "魔搭", "淘天")),
        ("百度飞桨", ("百度", "飞桨", "文心")),
        ("腾讯", ("腾讯", "混元")),
        ("字节跳动", ("字节", "豆包", "火山引擎", "抖音")),
        ("科大讯飞", ("讯飞", "星火")),
        ("美团", ("美团",)),
        ("小米", ("小米",)),
        ("CCF 中国计算机学会", ("ccf", "中国计算机学会")),
        ("Kaggle", ("kaggle",)),
    ]
    lower = combined.lower()
    for org_name, keys in known:
        if any(k in lower for k in keys):
            if default_org and org_name not in default_org and "合作主办" in default_org:
                return f"{org_name}（{default_org.replace('（合作主办）', '')}）"
            if not default_org or default_org == "未注明":
                return org_name
    return default_org or "未注明"


def _heuristic_extract(candidate: RawCandidate, page_text: str, today: date) -> Competition | None:
    if not candidate.is_structured and is_likely_recap_noise(candidate.title, candidate.summary):
        return None

    combined = f"{candidate.title} {candidate.summary} {page_text[:1500]}"
    organizer = _infer_organizer_from_text(candidate.title, candidate.summary, candidate.organizer)
    domains = candidate.domains or _extract_domains_heuristic(combined)

    prize_cny = candidate.prize_pool_cny
    prize_text = candidate.prize_text
    if prize_cny is None:
        m = re.search(
            r"(?:总奖金池?|奖金池?|奖池|最高奖金|奖金总额)[^0-9¥￥$]{0,10}([¥￥$]?\s*\d+(?:\.\d+)?\s*(?:百万|万|千|[wWkK])?\s*(?:元|美元|美金)?)",
            combined,
        )
        if m:
            prize_text = clean_text(m.group(0))
            prize_cny = parse_prize_to_cny(m.group(1))

    reg_dl = normalize_date_str(candidate.registration_deadline)
    sub_dl = normalize_date_str(candidate.submission_deadline)
    if not reg_dl:
        m_dl = re.search(
            r"(?:报名截止|截止时间|截止日期|截至)[^0-9]{0,10}(20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2})",
            combined,
        )
        if m_dl:
            reg_dl = normalize_date_str(m_dl.group(1))

    # Reject clearly expired competitions
    effective_dl = parse_iso_date(reg_dl) or parse_iso_date(sub_dl)
    if effective_dl and effective_dl < today:
        return None

    # Reject articles explicitly about past years when no deadline is found
    if not candidate.is_structured and effective_dl is None:
        past_years = [str(y) for y in range(2020, today.year)]
        if any(y in candidate.title for y in past_years) and str(today.year) not in candidate.title and str(today.year + 1) not in candidate.title:
            return None

    location = candidate.location
    if not location:
        city_match = re.search(r"决赛[^。；\n]{0,12}(北京|上海|深圳|杭州|广州|成都|南京|苏州|武汉|合肥|西安|厦门)", combined)
        if city_match:
            location = f"初赛线上；决赛{city_match.group(1)}（以官网为准）"
        else:
            location = "线上为主（详情见官网）"

    student_friendly = True if candidate.student_friendly is None else candidate.student_friendly
    if "仅限企业" in combined or "仅限在职" in combined:
        student_friendly = False

    return Competition(
        id=make_competition_id(candidate.url, candidate.title),
        name=candidate.title,
        organizer=organizer,
        domains=domains,
        official_url=candidate.url,
        source_urls=[candidate.url],
        sources=[candidate.source],
        summary=candidate.summary[:220],
        prize_pool_cny=prize_cny,
        prize_text=format_prize_cny(prize_cny, prize_text),
        extra_perks=candidate.extra_perks,
        registration_deadline=reg_dl,
        submission_deadline=sub_dl or reg_dl,
        schedule_summary=candidate.schedule_summary or (f"截止日期：{reg_dl}" if reg_dl else "请查看官方公告时间线"),
        location=location,
        participation_mode=candidate.participation_mode or "点击官方链接查看报名与提交要求",
        eligibility=candidate.eligibility or ("高校在校生可参加（详情见官网）" if student_friendly else "以官网要求为准"),
        student_friendly=student_friendly,
        first_seen_at=today.isoformat(),
        last_checked_at=today.isoformat(),
        status="open",
    )


class CompetitionExtractor:
    """Converts RawCandidates into validated Competition objects (rule-fast for APIs, LLM for web/WeChat)."""

    def __init__(self) -> None:
        self.api_key = (os.getenv("LLM_API_KEY") or "").strip()
        self.base_url = (os.getenv("LLM_BASE_URL") or "https://api.deepseek.com/v1").strip().rstrip("/")
        self.model = (os.getenv("LLM_MODEL") or "deepseek-chat").strip()

    @property
    def llm_enabled(self) -> bool:
        return bool(self.api_key)

    def _call_llm(self, candidate: RawCandidate, page_text: str, today: date) -> dict[str, Any] | None:
        user_content = (
            f"当前日期：{today.isoformat()}\n"
            f"信息来源：{candidate.source}\n"
            f"候选标题：{candidate.title}\n"
            f"候选链接：{candidate.url}\n"
            f"搜索摘要：{candidate.summary}\n"
            f"网页正文节选：\n{page_text or '（正文抓取受限，请仅基于标题与摘要谨慎判断）'}"
        )
        payload = {
            "model": self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
        }
        with build_http_client(
            timeout=30.0,
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
        ) as client:
            resp = client.post(f"{self.base_url}/chat/completions", json=payload)
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            # Strip accidental markdown code fences if a provider ignores response_format
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip())
            return json.loads(content)

    def extract(self, candidate: RawCandidate, today: date, fetch_web: bool = True) -> Competition | None:
        # Structured official platform API candidates need no LLM token spend
        if candidate.is_structured:
            return _heuristic_extract(candidate, "", today)

        # Quick noise filter before fetching page or calling LLM
        if is_likely_recap_noise(candidate.title, candidate.summary):
            return None

        page_text = fetch_page_text(candidate.url) if fetch_web else ""

        if not self.llm_enabled:
            return _heuristic_extract(candidate, page_text, today)

        try:
            parsed = self._call_llm(candidate, page_text, today)
            if not parsed or not parsed.get("is_valid_competition"):
                return None
            if parsed.get("is_open") is False:
                return None

            reg_dl = normalize_date_str(parsed.get("registration_deadline"))
            sub_dl = normalize_date_str(parsed.get("submission_deadline"))
            effective_dl = parse_iso_date(reg_dl) or parse_iso_date(sub_dl)
            if effective_dl and effective_dl < today:
                return None

            official_url = clean_text(parsed.get("official_url"))
            if not official_url.startswith("http"):
                official_url = candidate.url

            prize_cny = parse_prize_to_cny(parsed.get("prize_pool_cny"))
            top_prize_cny = parse_prize_to_cny(parsed.get("top_prize_cny"))
            prize_text = clean_text(parsed.get("prize_text")) or format_prize_cny(prize_cny)
            domains = [clean_text(d) for d in (parsed.get("domains") or []) if clean_text(d)]
            extra_perks = [clean_text(p) for p in (parsed.get("extra_perks") or []) if clean_text(p)]
            name = clean_text(parsed.get("name")) or candidate.title
            organizer = clean_text(parsed.get("organizer")) or _infer_organizer_from_text(name, candidate.summary, "未注明")

            source_urls = list(dict.fromkeys([official_url, candidate.url]))
            return Competition(
                id=make_competition_id(official_url, name),
                name=name,
                organizer=organizer,
                domains=domains[:4] or _extract_domains_heuristic(f"{name} {candidate.summary}"),
                official_url=official_url,
                source_urls=source_urls,
                sources=[candidate.source],
                summary=clean_text(parsed.get("summary"))[:220] or candidate.summary[:220],
                prize_pool_cny=prize_cny,
                top_prize_cny=top_prize_cny,
                prize_text=prize_text,
                extra_perks=extra_perks[:4],
                registration_deadline=reg_dl,
                submission_deadline=sub_dl or reg_dl,
                schedule_summary=clean_text(parsed.get("schedule_summary")) or "请以官网公告为准",
                location=clean_text(parsed.get("location")) or "线上（以官网为准）",
                participation_mode=clean_text(parsed.get("participation_mode")) or "官网报名参赛（详情见官方链接）",
                eligibility=clean_text(parsed.get("eligibility")) or "不限（以官网为准）",
                student_friendly=bool(parsed.get("student_friendly", True)),
                first_seen_at=today.isoformat(),
                last_checked_at=today.isoformat(),
                status="open",
            )
        except Exception:
            # Never lose a real competition on transient LLM errors: degrade cleanly to heuristic
            return _heuristic_extract(candidate, page_text, today)
