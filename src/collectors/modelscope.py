from __future__ import annotations

from datetime import date

from src.collectors.base import (
    BaseCollector,
    build_http_client,
    clean_text,
    format_prize_cny,
    parse_prize_to_cny,
    unix_ts_to_iso_date,
)
from src.models import RawCandidate, SourceHealth, parse_iso_date

MODELSCOPE_API = "https://modelscope.cn/api/v1/competitions"


class ModelScopeCollector(BaseCollector):
    name = "modelscope"

    def __init__(self, max_pages: int = 2, page_size: int = 20) -> None:
        self.max_pages = max_pages
        self.page_size = page_size

    def collect(self, today: date) -> tuple[list[RawCandidate], SourceHealth]:
        candidates: list[RawCandidate] = []
        try:
            with build_http_client(headers={"Referer": "https://modelscope.cn/competitions"}) as client:
                for page in range(1, self.max_pages + 1):
                    resp = client.get(
                        MODELSCOPE_API,
                        params={"PageNumber": page, "PageSize": self.page_size},
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    races = payload.get("Data", {}).get("Races") or []
                    if not races:
                        break

                    for item in races:
                        # Status: 1 typically means active/open on ModelScope
                        status_code = item.get("Status")
                        reg_deadline = unix_ts_to_iso_date(item.get("RegistrationDeadline"))
                        end_date = unix_ts_to_iso_date(item.get("EndTime"))
                        best_deadline = reg_deadline or end_date
                        parsed_dl = parse_iso_date(best_deadline)
                        if parsed_dl and parsed_dl < today:
                            continue
                        if status_code not in (None, 0, 1) and not parsed_dl:
                            continue

                        title = clean_text(item.get("Title"))
                        if not title:
                            continue

                        race_id = item.get("Id")
                        signup_url = clean_text(item.get("SignUpUrl"))
                        url = (
                            signup_url
                            if signup_url.startswith("http")
                            else f"https://modelscope.cn/competitions/{race_id}"
                        )

                        organizers = [
                            clean_text(org.get("Name"))
                            for org in (item.get("OrganizerInfo") or [])
                            if clean_text(org.get("Name"))
                        ]
                        organizer = " / ".join(organizers) if organizers else "魔搭社区（ModelScope / 阿里系）"

                        bonus_desc = clean_text(item.get("BonusDesc"))
                        prize_cny = parse_prize_to_cny(item.get("Bonus")) or parse_prize_to_cny(bonus_desc)
                        prize_text = bonus_desc or format_prize_cny(prize_cny)

                        location = clean_text(item.get("EventLocation"))
                        event_type = clean_text(item.get("EventType"))
                        if not location:
                            location = "线下活动/决赛（以官网为准）" if "offline" in event_type.lower() else "线上"

                        member_limit = item.get("MemberLimit")
                        team_text = f"最多 {member_limit} 人组队" if member_limit and member_limit > 1 else "个人或团队报名"
                        start_date = unix_ts_to_iso_date(item.get("SignUpStart"))
                        schedule = f"报名：{start_date or '已开放'} ~ {best_deadline or '以官网为准'}"

                        category = clean_text(item.get("CategoryCn")) or clean_text(item.get("TaskType"))
                        domains = [category] if category else ["大模型 / 开源 AI"]

                        candidates.append(
                            RawCandidate(
                                source=self.name,
                                title=title,
                                url=url,
                                summary=clean_text(item.get("Brief")),
                                organizer=organizer,
                                domains=domains,
                                prize_pool_cny=prize_cny,
                                prize_text=prize_text,
                                registration_deadline=reg_deadline or end_date,
                                submission_deadline=end_date or reg_deadline,
                                schedule_summary=schedule,
                                location=location,
                                participation_mode=f"魔搭社区官网报名（{team_text}）",
                                eligibility="不限（在校生可参加）",
                                student_friendly=True,
                                is_structured=True,
                                raw_metadata={"id": race_id, "category": item.get("Category")},
                            )
                        )
                    if len(races) < self.page_size:
                        break
            return candidates, SourceHealth(name=self.name, ok=True, fetched_count=len(candidates))
        except Exception as exc:
            return [], SourceHealth(name=self.name, ok=False, fetched_count=0, error=str(exc))
