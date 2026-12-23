from __future__ import annotations

import os
from datetime import date

from src.collectors.base import (
    BaseCollector,
    build_http_client,
    clean_text,
    normalize_date_str,
    parse_prize_to_cny,
)
from src.models import RawCandidate, SourceHealth, parse_iso_date

KAGGLE_API = "https://www.kaggle.com/api/v1/competitions/list"


class KaggleCollector(BaseCollector):
    name = "kaggle"

    def __init__(self, max_items: int = 20) -> None:
        self.max_items = max_items

    def collect(self, today: date) -> tuple[list[RawCandidate], SourceHealth]:
        username = os.getenv("KAGGLE_USERNAME", "").strip()
        key = os.getenv("KAGGLE_KEY", "").strip()
        if not username or not key:
            return [], SourceHealth(
                name=self.name,
                ok=True,
                fetched_count=0,
                error="未配置 KAGGLE_USERNAME / KAGGLE_KEY，已跳过",
            )

        candidates: list[RawCandidate] = []
        try:
            with build_http_client() as client:
                resp = client.get(
                    KAGGLE_API,
                    params={"sortBy": "prize", "page": 1},
                    auth=(username, key),
                )
                resp.raise_for_status()
                items = resp.json()
                if not isinstance(items, list):
                    items = []

                for item in items[: self.max_items]:
                    deadline = normalize_date_str(item.get("deadline"))
                    parsed_dl = parse_iso_date(deadline)
                    if parsed_dl and parsed_dl < today:
                        continue

                    title = clean_text(item.get("title"))
                    ref = clean_text(item.get("ref"))
                    url = ref if ref.startswith("http") else f"https://www.kaggle.com/competitions/{ref}"
                    if not title or not url:
                        continue

                    reward = clean_text(item.get("reward"))
                    prize_cny = parse_prize_to_cny(reward, currency_symbol="$")
                    org = clean_text(item.get("organizationName")) or "Kaggle"
                    category = clean_text(item.get("category")) or "Data Science / ML"
                    max_team = item.get("maxTeamSize")
                    team_desc = f"最多 {max_team} 人组队" if max_team else "个人或组队"

                    candidates.append(
                        RawCandidate(
                            source=self.name,
                            title=title,
                            url=url,
                            summary=clean_text(item.get("description")),
                            organizer=org,
                            domains=[category],
                            prize_pool_cny=prize_cny,
                            prize_text=reward or "未注明",
                            registration_deadline=deadline,
                            submission_deadline=deadline,
                            schedule_summary=f"截止日期：{deadline or '见 Kaggle 页面'}",
                            location="全程线上（国际赛）",
                            participation_mode=f"Kaggle 官网报名并提交 Notebook / 预测结果（{team_desc}）",
                            eligibility="不限（国际公开赛）",
                            student_friendly=True,
                            is_structured=True,
                            raw_metadata={"ref": ref, "reward": reward},
                        )
                    )
            return candidates, SourceHealth(name=self.name, ok=True, fetched_count=len(candidates))
        except Exception as exc:
            return [], SourceHealth(name=self.name, ok=False, fetched_count=0, error=str(exc))
