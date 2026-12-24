from __future__ import annotations

from typing import Any

from src.models import Competition, OrganizerTier


class CompetitionRanker:
    """Prize-hunting & Chinese big-tech priority scorer."""

    def __init__(self, scoring_cfg: dict[str, Any]) -> None:
        self.cfg = scoring_cfg
        self.org_weights: dict[str, float] = scoring_cfg.get("organizer_weights", {})
        self.cn_big_tech = [k.lower() for k in scoring_cfg.get("cn_big_tech_keywords", [])]
        self.cn_ai_or_ccf = [k.lower() for k in scoring_cfg.get("cn_ai_or_ccf_keywords", [])]
        self.intl_big_tech = [k.lower() for k in scoring_cfg.get("intl_big_tech_keywords", [])]
        self.prize_tiers: list[dict[str, Any]] = sorted(
            scoring_cfg.get("prize_tiers", []),
            key=lambda x: x["min_cny"],
            reverse=True,
        )
        self.unknown_big_tech = float(scoring_cfg.get("unknown_prize_big_tech_score", 15))
        self.unknown_other = float(scoring_cfg.get("unknown_prize_other_score", 4))
        self.student_bonus = float(scoring_cfg.get("student_bonus", 8))
        self.perks_bonus = float(scoring_cfg.get("perks_bonus", 4))
        self.perks_keywords = [k.lower() for k in scoring_cfg.get("perks_keywords", [])]
        self.focus_bonus = float(scoring_cfg.get("focus_domain_bonus", 8))
        self.focus_keywords = [k.lower() for k in scoring_cfg.get("focus_domain_keywords", [])]

    def classify_organizer_tier(self, comp: Competition) -> OrganizerTier:
        haystack = " ".join(
            [comp.organizer, comp.name, comp.summary, comp.official_url, *comp.sources]
        ).lower()
        if any(k in haystack for k in self.cn_big_tech):
            return "cn_big_tech"
        if any(k in haystack for k in self.cn_ai_or_ccf):
            return "cn_ai_or_ccf"
        if any(k in haystack for k in self.intl_big_tech):
            return "intl_big_tech"
        return "other"

    def score_prize(self, prize_cny: int | None, tier: OrganizerTier) -> float:
        if prize_cny and prize_cny > 0:
            for band in self.prize_tiers:
                if prize_cny >= band["min_cny"]:
                    return float(band["score"])
            return 6.0
        if tier in ("cn_big_tech", "cn_ai_or_ccf"):
            return self.unknown_big_tech
        return self.unknown_other

    def score_one(self, comp: Competition) -> Competition:
        tier = self.classify_organizer_tier(comp)
        comp.organizer_tier = tier

        org_score = float(self.org_weights.get(tier, 12))
        prize_score = self.score_prize(comp.prize_pool_cny, tier)

        combined_text = " ".join(
            [
                comp.name,
                comp.summary,
                comp.prize_text,
                comp.eligibility,
                *comp.domains,
                *comp.extra_perks,
            ]
        ).lower()

        student_score = 0.0
        if comp.student_friendly:
            if any(
                k in combined_text
                for k in ("高校", "大学生", "在校生", "学生赛道", "高校赛道", "校园", "校赛", "智能基座")
            ):
                student_score = self.student_bonus
            else:
                student_score = round(self.student_bonus * 0.5, 1)

        perks_score = (
            self.perks_bonus
            if comp.extra_perks or any(k in combined_text for k in self.perks_keywords)
            else 0.0
        )

        focus_score = (
            self.focus_bonus
            if any(k in combined_text for k in self.focus_keywords)
            else 0.0
        )

        total = round(min(100.0, org_score + prize_score + student_score + perks_score + focus_score), 1)
        comp.priority_score = total
        comp.score_breakdown = {
            "organizer": org_score,
            "prize": prize_score,
            "student_and_perks": round(student_score + perks_score, 1),
            "focus_domain": focus_score,
        }
        return comp

    def rank(self, competitions: list[Competition]) -> list[Competition]:
        scored = [self.score_one(c) for c in competitions]
        scored.sort(
            key=lambda c: (
                c.priority_score,
                c.prize_pool_cny or 0,
                1 if c.organizer_tier == "cn_big_tech" else 0,
                c.name,
            ),
            reverse=True,
        )
        return scored
