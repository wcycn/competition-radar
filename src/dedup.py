from __future__ import annotations

import re
import urllib.parse
from datetime import date

from rapidfuzz import fuzz

from src.models import Competition, parse_iso_date

TRACKING_QUERY_KEYS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "spm",
    "from",
    "ref",
    "source",
    "chksm",
    "scene",
}

THIRD_PARTY_DOMAINS = (
    "mp.weixin.qq.com",
    "zhihu.com",
    "csdn.net",
    "juejin.cn",
    "36kr.com",
    "thepaper.cn",
    "sohu.com",
    "sina.com.cn",
    "163.com",
    "qq.com",
)


def normalize_url(url: str) -> str:
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url.strip())
    scheme = parsed.scheme.lower() or "https"
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/")
    qs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
    filtered_qs = sorted((k, v) for k, v in qs if k.lower() not in TRACKING_QUERY_KEYS)
    query = urllib.parse.urlencode(filtered_qs)
    return urllib.parse.urlunparse((scheme, netloc, path, "", query, ""))


def normalize_title(title: str) -> str:
    cleaned = re.sub(r"[\s\-_—–·:：,，。!！?？()（）\[\]【】\"'“”《》]+", "", title.lower())
    return cleaned


def extract_years(text: str) -> set[str]:
    return set(re.findall(r"20\d{2}", text))


def is_official_preferred(url_a: str, url_b: str) -> bool:
    """Return True if url_b is likely more official than url_a."""
    host_a = urllib.parse.urlparse(url_a).netloc.lower()
    host_b = urllib.parse.urlparse(url_b).netloc.lower()
    a_third = any(d in host_a for d in THIRD_PARTY_DOMAINS)
    b_third = any(d in host_b for d in THIRD_PARTY_DOMAINS)
    return a_third and not b_third


def is_same_competition(a: Competition, b: Competition, title_threshold: float = 85.0) -> bool:
    urls_a = {normalize_url(u) for u in [a.official_url, *a.source_urls] if u}
    urls_b = {normalize_url(u) for u in [b.official_url, *b.source_urls] if u}
    if urls_a & urls_b:
        return True

    years_a = extract_years(a.name)
    years_b = extract_years(b.name)
    if years_a and years_b and years_a != years_b:
        return False

    norm_a = normalize_title(a.name)
    norm_b = normalize_title(b.name)
    if not norm_a or not norm_b:
        return False
    if norm_a == norm_b:
        return True
    score = fuzz.token_sort_ratio(norm_a, norm_b)
    return score >= title_threshold


def merge_pair(base: Competition, incoming: Competition, today: date) -> Competition:
    """Merge incoming data into an existing competition while preserving notification state."""
    merged = base.model_copy(deep=True)
    merged.last_checked_at = today.isoformat()

    if is_official_preferred(merged.official_url, incoming.official_url):
        merged.official_url = incoming.official_url

    merged.source_urls = list(dict.fromkeys([*merged.source_urls, incoming.official_url, *incoming.source_urls]))
    merged.sources = list(dict.fromkeys([*merged.sources, *incoming.sources]))
    merged.domains = list(dict.fromkeys([*merged.domains, *incoming.domains]))[:4]
    merged.extra_perks = list(dict.fromkeys([*merged.extra_perks, *incoming.extra_perks]))[:4]

    if merged.organizer in ("", "未注明") and incoming.organizer not in ("", "未注明"):
        merged.organizer = incoming.organizer
    if (merged.prize_pool_cny or 0) < (incoming.prize_pool_cny or 0):
        merged.prize_pool_cny = incoming.prize_pool_cny
        if incoming.prize_text and incoming.prize_text != "未注明":
            merged.prize_text = incoming.prize_text
    elif merged.prize_text in ("", "未注明") and incoming.prize_text not in ("", "未注明"):
        merged.prize_text = incoming.prize_text

    if merged.top_prize_cny is None and incoming.top_prize_cny is not None:
        merged.top_prize_cny = incoming.top_prize_cny
    if not merged.registration_deadline and incoming.registration_deadline:
        merged.registration_deadline = incoming.registration_deadline
    if not merged.submission_deadline and incoming.submission_deadline:
        merged.submission_deadline = incoming.submission_deadline
    if len(incoming.summary) > len(merged.summary):
        merged.summary = incoming.summary
    if merged.location.startswith("线上（以官网为准）") and not incoming.location.startswith("线上（以官网为准）"):
        merged.location = incoming.location
    if merged.participation_mode.startswith("点击官方链接") and not incoming.participation_mode.startswith("点击官方链接"):
        merged.participation_mode = incoming.participation_mode

    return merged


def merge_competitions(
    existing: list[Competition],
    incoming: list[Competition],
    today: date,
) -> tuple[list[Competition], list[Competition]]:
    """Merge incoming competitions into the store and return (all_records, newly_added)."""
    records = [c.model_copy(deep=True) for c in existing]
    newly_added: list[Competition] = []

    for item in incoming:
        matched_idx = None
        for idx, cur in enumerate(records):
            if is_same_competition(cur, item):
                matched_idx = idx
                break
        if matched_idx is not None:
            records[matched_idx] = merge_pair(records[matched_idx], item, today)
        else:
            item.first_seen_at = item.first_seen_at or today.isoformat()
            item.last_checked_at = today.isoformat()
            records.append(item)
            newly_added.append(item)

    # Refresh open/closed status based on effective deadline
    for comp in records:
        dl = comp.effective_deadline()
        if dl is not None and dl < today:
            comp.status = "closed"
        else:
            comp.status = "open"

    return records, newly_added
