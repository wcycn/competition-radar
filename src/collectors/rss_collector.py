from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date

from bs4 import BeautifulSoup

from src.collectors.base import BaseCollector, build_http_client, clean_text
from src.models import RawCandidate, SourceHealth


def _strip_html(html_text: str) -> str:
    if not html_text:
        return ""
    return clean_text(BeautifulSoup(html_text, "html.parser").get_text(" ", strip=True))


class RSSCollector(BaseCollector):
    """Generic RSS 2.0 / Atom collector (works with WeWe-RSS WeChat feeds & tech blogs)."""

    name = "rss_feeds"

    def __init__(
        self,
        feeds: list[dict[str, str]],
        keyword_filter: list[str] | None = None,
        max_items_per_feed: int = 15,
    ) -> None:
        self.feeds = feeds
        self.keyword_filter = [k.lower() for k in (keyword_filter or []) if k]
        self.max_items_per_feed = max_items_per_feed

    def _matches_keywords(self, title: str, summary: str) -> bool:
        if not self.keyword_filter:
            return True
        haystack = f"{title} {summary}".lower()
        return any(kw in haystack for kw in self.keyword_filter)

    def _parse_feed_xml(self, xml_text: str, feed_name: str, source_hint: str) -> list[RawCandidate]:
        root = ET.fromstring(xml_text)
        out: list[RawCandidate] = []

        # RSS 2.0
        items = root.findall(".//item")
        if items:
            for it in items[: self.max_items_per_feed]:
                title = clean_text(it.findtext("title"))
                link = clean_text(it.findtext("link"))
                summary = _strip_html(it.findtext("description") or "")
                pub = clean_text(it.findtext("pubDate"))
                if title and link and self._matches_keywords(title, summary):
                    out.append(
                        RawCandidate(
                            source=source_hint or f"rss:{feed_name}",
                            title=title,
                            url=link,
                            summary=summary[:1000],
                            is_structured=False,
                            published_at=pub or None,
                            raw_metadata={"feed_name": feed_name},
                        )
                    )
            return out

        # Atom
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        entries = root.findall(".//atom:entry", ns)
        if not entries:
            entries = root.findall(".//entry")
        for entry in entries[: self.max_items_per_feed]:
            title = clean_text(
                entry.findtext("atom:title", namespaces=ns) or entry.findtext("title")
            )
            link_el = entry.find("atom:link", ns)
            if link_el is None:
                link_el = entry.find("link")
            link = clean_text(link_el.attrib.get("href") if link_el is not None else "")
            summary = _strip_html(
                entry.findtext("atom:summary", namespaces=ns)
                or entry.findtext("atom:content", namespaces=ns)
                or entry.findtext("summary")
                or ""
            )
            pub = clean_text(
                entry.findtext("atom:published", namespaces=ns)
                or entry.findtext("atom:updated", namespaces=ns)
                or entry.findtext("updated")
            )
            if title and link and self._matches_keywords(title, summary):
                out.append(
                    RawCandidate(
                        source=source_hint or f"rss:{feed_name}",
                        title=title,
                        url=link,
                        summary=summary[:1000],
                        is_structured=False,
                        published_at=pub or None,
                        raw_metadata={"feed_name": feed_name},
                    )
                )
        return out

    def collect(self, today: date) -> tuple[list[RawCandidate], SourceHealth]:
        if not self.feeds:
            return [], SourceHealth(
                name=self.name,
                ok=True,
                fetched_count=0,
                error="未配置自定义 RSS 源（可在 config/sources.yaml 添加 WeWe-RSS 等链接）",
            )

        candidates: list[RawCandidate] = []
        errors: list[str] = []
        with build_http_client(timeout=15.0) as client:
            for feed in self.feeds:
                feed_name = feed.get("name", "rss")
                feed_url = feed.get("url", "").strip()
                source_hint = feed.get("source_hint", f"rss:{feed_name}")
                if not feed_url:
                    continue
                try:
                    resp = client.get(feed_url)
                    resp.raise_for_status()
                    candidates.extend(self._parse_feed_xml(resp.text, feed_name, source_hint))
                except Exception as exc:
                    errors.append(f"{feed_name}: {exc}")

        ok = len(candidates) > 0 or len(errors) == 0
        return candidates, SourceHealth(
            name=self.name,
            ok=ok,
            fetched_count=len(candidates),
            error="; ".join(errors[:3]),
        )
