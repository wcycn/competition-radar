from __future__ import annotations

from datetime import date

from src.collectors.base import (
    BaseCollector,
    build_http_client,
    clean_text,
    format_prize_cny,
    normalize_date_str,
    parse_prize_to_cny,
)
from src.models import RawCandidate, SourceHealth, parse_iso_date

TIANCHI_API = "https://tianchi.aliyun.com/competition/proxy/api/competition/api/race/listBrief"

VISUAL_TAB_MAP = {
    "AILLM": "大模型 / LLM",
    "CV": "计算机视觉 / CV",
    "NLP": "自然语言处理 / NLP",
    "DM": "数据挖掘 / 算法",
    "INDUSTRY": "工业与行业 AI",
    "SECURITY": "AI 安全",
}


class TianchiCollector(BaseCollector):
    name = "tianchi"

    def __init__(self, max_pages: int = 2, page_size: int = 20) -> None:
        self.max_pages = max_pages
        self.page_size = page_size

    def collect(self, today: date) -> tuple[list[RawCandidate], SourceHealth]:
        candidates: list[RawCandidate] = []
        try:
            with build_http_client(
                headers={"Referer": "https://tianchi.aliyun.com/competition/gameList/activeList"}
            ) as client:
                for page in range(1, self.max_pages + 1):
                    resp = client.get(
                        TIANCHI_API,
                        params={"pageNum": page, "pageSize": self.page_size, "state": 1},
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    items = payload.get("data", {}).get("list") or []
                    if not items:
                        break
                    for item in items:
                        race_state = str(item.get("raceState") or "").upper()
                        if race_state and race_state not in {"ONGOING", "UPCOMING", "SIGNUP"}:
                            continue
                        end_date = normalize_date_str(item.get("currentSeasonEnd"))
                        parsed_end = parse_iso_date(end_date)
                        if parsed_end and parsed_end < today:
                            continue

                        race_id = item.get("raceId")
                        title = clean_text(item.get("raceName"))
                        if not title:
                            continue

                        website = clean_text(item.get("website"))
                        url = (
                            website
                            if website.startswith("http")
                            else f"https://tianchi.aliyun.com/competition/entrance/{race_id}/introduction"
                        )

                        currency_symbol = clean_text(item.get("currencySymbol")) or "￥"
                        prize_cny = parse_prize_to_cny(item.get("bonus"), currency_symbol)
                        prize_text = (
                            f"{currency_symbol}{int(item['bonus']):,}"
                            if isinstance(item.get("bonus"), (int, float)) and item["bonus"] > 0
                            else format_prize_cny(prize_cny)
                        )

                        visual_tab = clean_text(item.get("visualTab")).upper()
                        domains = []
                        if visual_tab in VISUAL_TAB_MAP:
                            domains.append(VISUAL_TAB_MAP[visual_tab])
                        elif visual_tab:
                            domains.append(visual_tab)
                        if not domains:
                            domains.append("AI / 算法竞赛")

                        need_student = bool(item.get("needStudent"))
                        eligibility = "仅限高校在校生" if need_student else "不限（在校生可参加）"
                        start_date = normalize_date_str(item.get("currentSeasonStart"))
                        schedule = (
                            f"赛季时间：{start_date or '已开启'} ~ {end_date or '以官网为准'}"
                        )

                        candidates.append(
                            RawCandidate(
                                source=self.name,
                                title=title,
                                url=url,
                                summary=clean_text(item.get("brief")),
                                organizer="阿里云天池（合作主办）",
                                domains=domains,
                                prize_pool_cny=prize_cny,
                                prize_text=prize_text,
                                registration_deadline=end_date,
                                submission_deadline=end_date,
                                schedule_summary=schedule,
                                location="线上为主（决赛以官网公告为准）",
                                participation_mode="阿里天池官网报名，支持个人或组队提交代码/结果",
                                eligibility=eligibility,
                                student_friendly=True,
                                is_structured=True,
                                raw_metadata={"race_id": race_id, "team_num": item.get("teamNum")},
                            )
                        )
                    if len(items) < self.page_size:
                        break
            return candidates, SourceHealth(name=self.name, ok=True, fetched_count=len(candidates))
        except Exception as exc:
            return [], SourceHealth(name=self.name, ok=False, fetched_count=0, error=str(exc))
