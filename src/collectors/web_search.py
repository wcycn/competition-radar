from __future__ import annotations

import os
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date
from typing import Any

from src.collectors.base import BaseCollector, build_http_client, clean_text
from src.models import RawCandidate, SourceHealth


def unwrap_bing_redirect(url: str) -> str:
    """Extract the real destination URL from Bing News RSS apiclick.aspx redirects."""
    parsed = urllib.parse.urlparse(url)
    if "bing.com" in parsed.netloc and "apiclick" in parsed.path:
        qs = urllib.parse.parse_qs(parsed.query)
        target = qs.get("url")
        if target and target[0].startswith("http"):
            return target[0]
    return url


class WebSearchCollector(BaseCollector):
    """Long-tail big-tech & WeChat Official Account discovery via search APIs or free Bing News RSS."""

    name = "web_search"

    def __init__(
        self,
        queries: list[dict[str, str]],
        max_results_per_query: int = 6,
    ) -> None:
        self.queries = queries
        self.max_results_per_query = max_results_per_query

    def _resolve_provider(self) -> str:
        preferred = (os.getenv("SEARCH_PROVIDER") or "bing_rss").strip().lower()
        if preferred == "tavily" and os.getenv("TAVILY_API_KEY", "").strip():
            return "tavily"
        if preferred == "bocha" and os.getenv("BOCHA_API_KEY", "").strip():
            return "bocha"
        if preferred == "serper" and os.getenv("SERPER_API_KEY", "").strip():
            return "serper"
        # Auto-promote if user set a key even without changing SEARCH_PROVIDER
        if os.getenv("BOCHA_API_KEY", "").strip():
            return "bocha"
        if os.getenv("TAVILY_API_KEY", "").strip():
            return "tavily"
        if os.getenv("SERPER_API_KEY", "").strip():
            return "serper"
        return "bing_rss"

    def _search_tavily(self, client: Any, query: str) -> list[dict[str, str]]:
        resp = client.post(
            "https://api.tavily.com/search",
            json={
                "api_key": os.getenv("TAVILY_API_KEY", "").strip(),
                "query": query,
                "search_depth": "basic",
                "max_results": self.max_results_per_query,
                "topic": "general",
            },
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
        return [
            {
                "title": clean_text(r.get("title")),
                "url": clean_text(r.get("url")),
                "snippet": clean_text(r.get("content")),
                "published_at": clean_text(r.get("published_date")),
            }
            for r in results
        ]

    def _search_bocha(self, client: Any, query: str) -> list[dict[str, str]]:
        resp = client.post(
            "https://api.bochaai.com/v1/web-search",
            headers={"Authorization": f"Bearer {os.getenv('BOCHA_API_KEY', '').strip()}"},
            json={
                "query": query,
                "freshness": "oneMonth",
                "summary": True,
                "count": self.max_results_per_query,
            },
        )
        resp.raise_for_status()
        pages = resp.json().get("data", {}).get("webPages", {}).get("value") or []
        return [
            {
                "title": clean_text(p.get("name")),
                "url": clean_text(p.get("url")),
                "snippet": clean_text(p.get("summary") or p.get("snippet")),
                "published_at": clean_text(p.get("datePublished")),
            }
            for p in pages
        ]

    def _search_serper(self, client: Any, query: str) -> list[dict[str, str]]:
        resp = client.post(
            "https://google.serper.dev/search",
            headers={"X-API-KEY": os.getenv("SERPER_API_KEY", "").strip()},
            json={"q": query, "gl": "cn", "hl": "zh-cn", "num": self.max_results_per_query},
        )
        resp.raise_for_status()
        organic = resp.json().get("organic") or []
        return [
            {
                "title": clean_text(o.get("title")),
                "url": clean_text(o.get("link")),
                "snippet": clean_text(o.get("snippet")),
                "published_at": clean_text(o.get("date")),
            }
            for o in organic
        ]

    def _search_bing_rss(self, client: Any, query: str) -> list[dict[str, str]]:
        resp = client.get(
            "https://www.bing.com/news/search",
            params={"q": query, "format": "rss"},
        )
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        items = root.findall(".//item")[: self.max_results_per_query]
        out: list[dict[str, str]] = []
        for it in items:
            raw_link = clean_text(it.findtext("link"))
            out.append(
                {
                    "title": clean_text(it.findtext("title")),
                    "url": unwrap_bing_redirect(raw_link),
                    "snippet": clean_text(it.findtext("description")),
                    "published_at": clean_text(it.findtext("pubDate")),
                }
            )
        return out

    def collect(self, today: date) -> tuple[list[RawCandidate], SourceHealth]:
        provider = self._resolve_provider()
        candidates: list[RawCandidate] = []
        errors: list[str] = []

        with build_http_client(timeout=15.0) as client:
            for q_cfg in self.queries:
                q_name = q_cfg.get("name", "search")
                raw_q = q_cfg.get("rss_query") if provider == "bing_rss" and q_cfg.get("rss_query") else q_cfg.get("query", "")
                q_text = raw_q.format(year=today.year, next_year=today.year + 1)
                if not q_text.strip():
                    continue
                effective_query = (
                    q_text.replace("site:mp.weixin.qq.com", "微信公众号")
                    if provider == "bing_rss"
                    else q_text
                )
                try:
                    if provider == "tavily":
                        rows = self._search_tavily(client, effective_query)
                    elif provider == "bocha":
                        rows = self._search_bocha(client, effective_query)
                    elif provider == "serper":
                        rows = self._search_serper(client, effective_query)
                    else:
                        rows = self._search_bing_rss(client, effective_query)

                    for r in rows:
                        if not r["url"] or not r["title"]:
                            continue
                        is_wechat = "mp.weixin.qq.com" in r["url"] or "微信" in q_name
                        candidates.append(
                            RawCandidate(
                                source=f"wechat_search:{provider}" if is_wechat else f"web_search:{provider}",
                                title=r["title"],
                                url=r["url"],
                                summary=r["snippet"],
                                is_structured=False,
                                published_at=r.get("published_at") or None,
                                raw_metadata={"query_name": q_name, "provider": provider},
                            )
                        )
                except Exception as exc:
                    errors.append(f"{q_name}: {exc}")

        ok = len(candidates) > 0 or len(errors) == 0
        err_msg = "; ".join(errors[:3])
        return candidates, SourceHealth(
            name=f"{self.name}({provider})",
            ok=ok,
            fetched_count=len(candidates),
            error=err_msg,
        )
