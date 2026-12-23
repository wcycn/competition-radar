from __future__ import annotations

import re
from abc import ABC, abstractmethod
from datetime import date, datetime, timezone
from typing import Any

import httpx

from src.models import RawCandidate, SourceHealth

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

USD_TO_CNY = 7.2
EUR_TO_CNY = 7.8


def build_http_client(timeout: float = 15.0, headers: dict[str, str] | None = None) -> httpx.Client:
    merged = dict(DEFAULT_HEADERS)
    if headers:
        merged.update(headers)
    return httpx.Client(
        timeout=httpx.Timeout(timeout),
        headers=merged,
        follow_redirects=True,
        transport=httpx.HTTPTransport(retries=2),
    )


def clean_text(text: Any) -> str:
    if text is None:
        return ""
    s = re.sub(r"\s+", " ", str(text)).strip()
    return s


def unix_ts_to_iso_date(ts: int | float | None) -> str | None:
    if not ts or ts <= 0:
        return None
    if ts > 10_000_000_000:  # milliseconds
        ts = ts / 1000.0
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    except (ValueError, OSError, OverflowError):
        return None


def normalize_date_str(value: str | None) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    m = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})", text)
    if not m:
        return None
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def parse_prize_to_cny(raw_value: Any, currency_symbol: str = "￥") -> int | None:
    """Parse numeric or Chinese/English prize text (e.g., '100万', '$50,000', '90000') to CNY int."""
    if raw_value is None:
        return None
    if isinstance(raw_value, (int, float)):
        val = int(round(raw_value))
        if val <= 0:
            return None
        if "$" in currency_symbol or "USD" in currency_symbol.upper():
            return int(round(val * USD_TO_CNY))
        if "€" in currency_symbol or "EUR" in currency_symbol.upper():
            return int(round(val * EUR_TO_CNY))
        return val

    text = str(raw_value).replace(",", "").replace("，", "").strip()
    if not text:
        return None

    multiplier = 1.0
    if "$" in text or "USD" in text.upper() or "美元" in text or "美金" in text:
        multiplier = USD_TO_CNY
    elif "€" in text or "EUR" in text.upper() or "欧元" in text:
        multiplier = EUR_TO_CNY

    # Match patterns like 100万 / 50万元 / 1.5百万 / 50k / 100000
    patterns = [
        (r"(\d+(?:\.\d+)?)\s*百万", 1_000_000),
        (r"(\d+(?:\.\d+)?)\s*[万wW]", 10_000),
        (r"(\d+(?:\.\d+)?)\s*[千kK]", 1_000),
        (r"(\d+(?:\.\d+)?)", 1),
    ]
    for pattern, unit in patterns:
        matches = re.findall(pattern, text)
        if matches:
            nums = [float(m) * unit * multiplier for m in matches]
            best = int(round(max(nums)))
            if best > 0:
                return best
    return None


def format_prize_cny(amount: int | None, fallback: str = "") -> str:
    if fallback:
        return fallback
    if not amount or amount <= 0:
        return "未注明"
    if amount >= 10_000:
        wan = amount / 10_000
        if wan.is_integer():
            return f"约 ¥{int(wan)} 万"
        return f"约 ¥{wan:.1f} 万"
    return f"¥{amount:,}"


class BaseCollector(ABC):
    """Base interface for all competition collectors."""

    name: str = "base"

    @abstractmethod
    def collect(self, today: date) -> tuple[list[RawCandidate], SourceHealth]:
        raise NotImplementedError
