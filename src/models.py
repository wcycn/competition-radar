from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

OrganizerTier = Literal["cn_big_tech", "cn_ai_or_ccf", "intl_big_tech", "other"]
CompetitionStatus = Literal["open", "closed"]


class RawCandidate(BaseModel):
    """Unstructured or semi-structured competition item collected from a source."""

    source: str
    title: str
    url: str
    summary: str = ""
    organizer: str = ""
    domains: list[str] = Field(default_factory=list)
    prize_pool_cny: int | None = None
    prize_text: str = ""
    registration_deadline: str | None = None  # YYYY-MM-DD
    submission_deadline: str | None = None    # YYYY-MM-DD
    schedule_summary: str = ""
    location: str = ""
    participation_mode: str = ""
    eligibility: str = ""
    student_friendly: bool | None = None
    extra_perks: list[str] = Field(default_factory=list)
    is_structured: bool = False  # True when fetched from an official platform API
    published_at: str | None = None
    raw_metadata: dict = Field(default_factory=dict)


class Competition(BaseModel):
    """Canonical competition record persisted in data/competitions.json."""

    id: str
    name: str
    organizer: str = "未注明"
    organizer_tier: OrganizerTier = "other"
    domains: list[str] = Field(default_factory=list)
    official_url: str
    source_urls: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    summary: str = ""
    prize_pool_cny: int | None = None
    top_prize_cny: int | None = None
    prize_text: str = "未注明"
    extra_perks: list[str] = Field(default_factory=list)
    registration_deadline: str | None = None  # YYYY-MM-DD
    submission_deadline: str | None = None    # YYYY-MM-DD
    schedule_summary: str = "请以官网公告为准"
    location: str = "线上（以官网为准）"
    participation_mode: str = "官网报名参赛（详情见官方链接）"
    eligibility: str = "不限（以官网为准）"
    student_friendly: bool = True
    priority_score: float = 0.0
    score_breakdown: dict[str, float] = Field(default_factory=dict)
    first_seen_at: str = ""  # YYYY-MM-DD
    last_checked_at: str = ""  # YYYY-MM-DD
    notified_new: bool = False
    reminded_days: list[int] = Field(default_factory=list)
    status: CompetitionStatus = "open"

    def effective_deadline(self) -> date | None:
        """Return the earliest upcoming relevant deadline (registration preferred)."""
        for val in (self.registration_deadline, self.submission_deadline):
            parsed = parse_iso_date(val)
            if parsed is not None:
                return parsed
        return None

    def days_left(self, today: date) -> int | None:
        dl = self.effective_deadline()
        if dl is None:
            return None
        return (dl - today).days


class SourceHealth(BaseModel):
    """Per-source fetch report included in the email footer."""

    name: str
    ok: bool
    fetched_count: int = 0
    error: str = ""


class CompetitionStore(BaseModel):
    """Top-level JSON schema stored in data/competitions.json."""

    updated_at: str = ""
    last_digest_date: str | None = None  # YYYY-MM-DD (local timezone) of last delivered daily digest
    competitions: list[Competition] = Field(default_factory=list)
    seen_urls: dict[str, str] = Field(default_factory=dict)  # normalized_url -> YYYY-MM-DD


def parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text[: len(fmt) + 2].split("T")[0].split(" ")[0], fmt.split("T")[0].split(" ")[0]).date()
        except ValueError:
            continue
    return None
