from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv

from src.collectors import (
    AIStudioCollector,
    BaseCollector,
    DataFountainCollector,
    KaggleCollector,
    ModelScopeCollector,
    RSSCollector,
    TianchiCollector,
    WebSearchCollector,
)
from src.dedup import merge_competitions, normalize_url
from src.extractor import CompetitionExtractor
from src.models import Competition, CompetitionStore, RawCandidate, SourceHealth
from src.notifier import render_digest_email, select_deadline_reminders, send_email
from src.ranker import CompetitionRanker

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT_DIR / "config"
DATA_PATH = ROOT_DIR / "data" / "competitions.json"
TEMPLATE_DIR = ROOT_DIR / "templates"
OUTPUT_DIR = ROOT_DIR / "output"


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_store(path: Path) -> CompetitionStore:
    if not path.exists():
        return CompetitionStore()
    with path.open("r", encoding="utf-8") as f:
        return CompetitionStore.model_validate(json.load(f))


def save_store(path: Path, store: CompetitionStore) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(store.model_dump(mode="json"), f, ensure_ascii=False, indent=2)
        f.write("\n")


def build_collectors(sources_cfg: dict[str, Any], enable_web_search: bool = True) -> list[BaseCollector]:
    collectors: list[BaseCollector] = []
    platforms = sources_cfg.get("platforms", {})

    if platforms.get("tianchi", {}).get("enabled", True):
        cfg = platforms["tianchi"]
        collectors.append(TianchiCollector(max_pages=cfg.get("max_pages", 2), page_size=cfg.get("page_size", 20)))
    if platforms.get("modelscope", {}).get("enabled", True):
        cfg = platforms["modelscope"]
        collectors.append(ModelScopeCollector(max_pages=cfg.get("max_pages", 2), page_size=cfg.get("page_size", 20)))
    if platforms.get("datafountain", {}).get("enabled", True):
        cfg = platforms["datafountain"]
        collectors.append(DataFountainCollector(max_pages=cfg.get("max_pages", 2), page_size=cfg.get("page_size", 20)))
    if platforms.get("aistudio", {}).get("enabled", True):
        cfg = platforms["aistudio"]
        collectors.append(AIStudioCollector(max_pages=cfg.get("max_pages", 2), page_size=cfg.get("page_size", 20)))
    if platforms.get("kaggle", {}).get("enabled", True):
        cfg = platforms["kaggle"]
        collectors.append(KaggleCollector(max_items=cfg.get("max_items", 20)))

    ws_cfg = sources_cfg.get("web_search", {})
    if enable_web_search and ws_cfg.get("enabled", True):
        collectors.append(
            WebSearchCollector(
                queries=ws_cfg.get("queries", []),
                max_results_per_query=ws_cfg.get("max_results_per_query", 6),
            )
        )

    rss_cfg = sources_cfg.get("rss_feeds", {})
    if rss_cfg.get("enabled", True):
        collectors.append(
            RSSCollector(
                feeds=rss_cfg.get("feeds", []),
                keyword_filter=rss_cfg.get("keyword_filter", []),
                max_items_per_feed=rss_cfg.get("max_items_per_feed", 15),
            )
        )
    return collectors


def run_pipeline(
    *,
    dry_run: bool = False,
    test_email: bool = False,
    force_weekly: bool = False,
    no_web_search: bool = False,
    preview_all: bool = False,
    skip_if_sent_today: bool = False,
) -> dict[str, Any]:
    load_dotenv(ROOT_DIR / ".env")
    sources_cfg = load_yaml(CONFIG_DIR / "sources.yaml")
    scoring_cfg_full = load_yaml(CONFIG_DIR / "scoring.yaml")
    scoring_cfg = scoring_cfg_full.get("scoring", {})
    digest_cfg = scoring_cfg_full.get("digest", {})

    tz = ZoneInfo(digest_cfg.get("timezone", "Asia/Shanghai"))
    now_local = datetime.now(tz)
    today: date = now_local.date()

    store = load_store(DATA_PATH)
    if skip_if_sent_today and not dry_run and not test_email and store.last_digest_date == today.isoformat():
        print(f"[SKIP] Daily digest already sent today ({today.isoformat()}); backup schedule skipped.")
        return {
            "today": today.isoformat(),
            "total_open": sum(1 for c in store.competitions if c.status == "open"),
            "new_count": 0,
            "reminder_count": 0,
            "weekly_count": 0,
            "email_sent": False,
            "skipped_already_sent_today": True,
            "preview_path": "",
            "subject": "",
        }
    collectors = build_collectors(sources_cfg, enable_web_search=not no_web_search)

    raw_candidates: list[RawCandidate] = []
    health_list: list[SourceHealth] = []
    for collector in collectors:
        items, health = collector.collect(today)
        raw_candidates.extend(items)
        health_list.append(health)
        status_icon = "OK" if health.ok else "WARN"
        print(f"[{status_icon}] {health.name}: fetched={health.fetched_count} {health.error}")

    # Only extract unseen unstructured URLs to keep daily LLM calls minimal
    max_new_web = int(sources_cfg.get("web_search", {}).get("max_new_urls_per_run", 15))
    extractor = CompetitionExtractor()
    extracted: list[Competition] = []
    web_processed = 0
    seen_this_run: set[str] = set()

    for cand in raw_candidates:
        norm_u = normalize_url(cand.url)
        if not norm_u or norm_u in seen_this_run:
            continue
        seen_this_run.add(norm_u)

        if not cand.is_structured:
            if norm_u in store.seen_urls:
                continue
            if web_processed >= max_new_web:
                continue
            web_processed += 1
            store.seen_urls[norm_u] = today.isoformat()

        comp = extractor.extract(cand, today, fetch_web=not cand.is_structured)
        if comp is not None:
            extracted.append(comp)

    all_records, newly_added = merge_competitions(store.competitions, extracted, today)
    ranker = CompetitionRanker(scoring_cfg)
    ranked_all = ranker.rank(all_records)

    # Identify unnotified open competitions
    new_to_notify = [c for c in ranked_all if c.status == "open" and not c.notified_new]
    if preview_all and dry_run:
        new_to_notify = [c for c in ranked_all if c.status == "open"]

    milestones = [int(m) for m in digest_cfg.get("reminder_milestones", [7, 3, 1])]
    reminders = select_deadline_reminders(ranked_all, today, milestones)

    is_weekly_day = today.weekday() == int(digest_cfg.get("weekly_summary_weekday", 0))
    skip_if_empty = bool(digest_cfg.get("skip_if_empty", True))
    weekly_top: list[Competition] = []
    if force_weekly or is_weekly_day or (not skip_if_empty and not new_to_notify and not reminders):
        top_n = int(digest_cfg.get("weekly_top_n", 10))
        weekly_top = [c for c in ranked_all if c.status == "open"][:top_n]

    subject, html_body = render_digest_email(
        template_dir=TEMPLATE_DIR,
        today=today,
        new_competitions=new_to_notify,
        reminders=reminders,
        weekly_top=weekly_top,
        health_list=health_list,
        secondary_max_items=int(digest_cfg.get("secondary_max_items", 15)),
    )

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    preview_path = OUTPUT_DIR / "preview_digest.html"
    preview_path.write_text(html_body, encoding="utf-8")

    has_content = bool(new_to_notify or reminders or weekly_top)
    email_sent = False

    if test_email:
        send_email(subject, html_body)
        email_sent = True
        print(f"[SENT] Test email delivered: {subject}")
    elif dry_run:
        print(f"[DRY-RUN] Preview written to {preview_path}")
        print(f"[DRY-RUN] Subject: {subject}")
    elif has_content or not skip_if_empty:
        send_email(subject, html_body)
        email_sent = True
        print(f"[SENT] Daily digest delivered: {subject}")
    else:
        print("[SKIP] No new competitions or deadline reminders today; email skipped.")

    # Persist notification state only on non-dry-run executions
    if not dry_run:
        if email_sent:
            store.last_digest_date = today.isoformat()
            for c in new_to_notify:
                c.notified_new = True
            for r in reminders:
                if r.milestone not in r.comp.reminded_days:
                    r.comp.reminded_days.append(r.milestone)
        store.updated_at = now_local.isoformat(timespec="seconds")
        store.competitions = ranked_all
        save_store(DATA_PATH, store)
        print(f"[SAVED] Store updated ({len(ranked_all)} total, {len(newly_added)} newly added).")

    return {
        "today": today.isoformat(),
        "total_open": sum(1 for c in ranked_all if c.status == "open"),
        "new_count": len(new_to_notify),
        "reminder_count": len(reminders),
        "weekly_count": len(weekly_top),
        "email_sent": email_sent,
        "preview_path": str(preview_path),
        "subject": subject,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Competition Radar: daily CS/AI competition collector & email digest.")
    parser.add_argument("--dry-run", action="store_true", help="Collect & render HTML preview without sending email or writing state.")
    parser.add_argument("--preview-all", action="store_true", help="With --dry-run, render all open competitions in the preview.")
    parser.add_argument("--test-email", action="store_true", help="Send a test email immediately using current SMTP/Resend settings.")
    parser.add_argument("--force-weekly", action="store_true", help="Include the Top 10 active summary table regardless of weekday.")
    parser.add_argument("--no-web-search", action="store_true", help="Disable web/WeChat search channel for this run.")
    parser.add_argument(
        "--skip-if-sent-today",
        action="store_true",
        help="Skip immediately if a digest was already delivered today (used by backup cron schedule).",
    )
    args = parser.parse_args()

    result = run_pipeline(
        dry_run=args.dry_run,
        test_email=args.test_email,
        force_weekly=args.force_weekly,
        no_web_search=args.no_web_search,
        preview_all=args.preview_all,
        skip_if_sent_today=args.skip_if_sent_today,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
