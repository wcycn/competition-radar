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

DATAFOUNTAIN_API = "https://www.datafountain.cn/api/competitions"


class DataFountainCollector(BaseCollector):
    name = "datafountain"

    def __init__(self, max_pages: int = 2, page_size: int = 20) -> None:
        self.max_pages = max_pages
        self.page_size = page_size

    def collect(self, today: date) -> tuple[list[RawCandidate], SourceHealth]:
        candidates: list[RawCandidate] = []
        try:
            with build_http_client(headers={"Referer": "https://www.datafountain.cn/competitions"}) as client:
                for page in range(1, self.max_pages + 1):
                    resp = client.get(
                        DATAFOUNTAIN_API,
                        params={
                            "page": page,
                            "per_page": self.page_size,
                            "state": "in_service",
                            "sort": "latest",
                        },
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    items = payload.get("cmpt", {}).get("competitions") or []
                    if not items:
                        break

                    for item in items:
                        end_date = normalize_date_str(item.get("endTime"))
                        parsed_end = parse_iso_date(end_date)
                        state = clean_text(item.get("state")).upper()
                        # Keep items that are still open or have an upcoming end date
                        if state == "OUT_SERVICE" and (parsed_end is None or parsed_end < today):
                            continue
                        if parsed_end and parsed_end < today:
                            continue
                        # Skip evergreen practice problems (e.g. 2099-12-31) that have no cash prize
                        reward_raw = item.get("reward")
                        prize_cny = parse_prize_to_cny(reward_raw)
                        if parsed_end and parsed_end.year >= 2090 and not prize_cny:
                            continue

                        cid = item.get("id")
                        title = clean_text(item.get("title"))
                        if not title:
                            continue

                        orgs = [
                            clean_text(o.get("name"))
                            for o in (item.get("organizers") or [])
                            if clean_text(o.get("name"))
                        ]
                        organizer = " / ".join(orgs) if orgs else "DataFountain 合作主办"

                        tags = [
                            clean_text(t.get("nameCn"))
                            for t in (item.get("tags") or [])
                            if clean_text(t.get("nameCn"))
                        ]
                        type_label = clean_text(item.get("typeLabel"))
                        if type_label and type_label not in tags:
                            tags.append(type_label)
                        if not tags:
                            tags = ["智能算法 / 数据科学"]

                        prize_text = format_prize_cny(prize_cny)

                        max_team = item.get("maxTeamSize")
                        team_desc = f"最多 {max_team} 人组队" if max_team else "个人或组队"
                        start_date = normalize_date_str(item.get("startTime"))

                        candidates.append(
                            RawCandidate(
                                source=self.name,
                                title=title,
                                url=f"https://www.datafountain.cn/competitions/{cid}",
                                summary=clean_text(item.get("subTitle")) or clean_text((item.get("race") or {}).get("description")),
                                organizer=organizer,
                                domains=tags[:4],
                                prize_pool_cny=prize_cny,
                                prize_text=prize_text,
                                registration_deadline=end_date,
                                submission_deadline=end_date,
                                schedule_summary=f"赛程：{start_date or '已开启'} ~ {end_date or '以官网为准'}",
                                location="线上初赛（决赛以官网公告为准）",
                                participation_mode=f"DataFountain 官网报名（{team_desc}），在线提交模型或预测结果",
                                eligibility="不限（在校生可参加）",
                                student_friendly=True,
                                is_structured=True,
                                raw_metadata={"id": cid, "state": state},
                            )
                        )
                    if len(items) < self.page_size:
                        break
            return candidates, SourceHealth(name=self.name, ok=True, fetched_count=len(candidates))
        except Exception as exc:
            return [], SourceHealth(name=self.name, ok=False, fetched_count=0, error=str(exc))
