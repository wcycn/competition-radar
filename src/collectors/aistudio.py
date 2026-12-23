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

AISTUDIO_API = "https://aistudio.baidu.com/studio/match/list"


class AIStudioCollector(BaseCollector):
    name = "aistudio"

    def __init__(self, max_pages: int = 2, page_size: int = 20) -> None:
        self.max_pages = max_pages
        self.page_size = page_size

    def collect(self, today: date) -> tuple[list[RawCandidate], SourceHealth]:
        candidates: list[RawCandidate] = []
        try:
            with build_http_client(headers={"Referer": "https://aistudio.baidu.com/competition"}) as client:
                for page in range(1, self.max_pages + 1):
                    resp = client.get(
                        AISTUDIO_API,
                        params={"page": page, "pageSize": self.page_size, "matchStatus": 1},
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    items = payload.get("result", {}).get("data") or []
                    if not items:
                        break

                    for item in items:
                        process_text = clean_text(item.get("processText"))
                        process_code = item.get("processCode")
                        end_date = normalize_date_str(item.get("endTime"))
                        parsed_end = parse_iso_date(end_date)

                        if process_text == "已结束" or process_code == 4:
                            continue
                        if parsed_end and parsed_end < today:
                            continue

                        mid = item.get("id")
                        title = clean_text(item.get("matchName"))
                        if not title:
                            continue

                        prize_cny = parse_prize_to_cny(item.get("reward"))
                        # Skip evergreen zero-prize practice competitions (e.g. 飞桨学习赛 / routine=1 / 2030-12-31)
                        is_practice = (
                            item.get("routine") == 1
                            or "学习赛" in title
                            or "常规赛" in title
                            or (parsed_end is not None and parsed_end.year >= 2030)
                        )
                        if is_practice and not prize_cny:
                            continue

                        signup_link = clean_text(item.get("signupLink"))
                        url = (
                            signup_link
                            if signup_link.startswith("http")
                            else f"https://aistudio.baidu.com/competition/detail/{mid}/0/introduction"
                        )

                        prize_text = format_prize_cny(prize_cny)
                        tags_str = clean_text(item.get("tags"))
                        domains = [t.strip() for t in tags_str.replace("，", ",").split(",") if t.strip()]
                        if not domains:
                            domains = ["飞桨 / 大模型与深度学习"]

                        team_limit = item.get("teamUserLimit")
                        team_desc = f"最多 {team_limit} 人组队" if team_limit else "个人或组队"
                        start_date = normalize_date_str(item.get("startTime"))

                        candidates.append(
                            RawCandidate(
                                source=self.name,
                                title=title,
                                url=url,
                                summary=clean_text(item.get("matchAbs")),
                                organizer="百度飞桨 AI Studio",
                                domains=domains[:4],
                                prize_pool_cny=prize_cny,
                                prize_text=prize_text,
                                registration_deadline=end_date,
                                submission_deadline=end_date,
                                schedule_summary=f"赛程：{start_date or '已开启'} ~ {end_date or '以官网为准'}",
                                location="线上（以官网公告为准）",
                                participation_mode=f"百度飞桨 AI Studio 官网报名（{team_desc}）",
                                eligibility="不限（在校生可参加）",
                                student_friendly=True,
                                is_structured=True,
                                raw_metadata={"id": mid, "process_text": process_text},
                            )
                        )
                    if len(items) < self.page_size:
                        break
            return candidates, SourceHealth(name=self.name, ok=True, fetched_count=len(candidates))
        except Exception as exc:
            return [], SourceHealth(name=self.name, ok=False, fetched_count=0, error=str(exc))
