from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml

from src.collectors.base import parse_prize_to_cny
from src.collectors.rss_collector import RSSCollector
from src.collectors.web_search import unwrap_bing_redirect
from src.dedup import merge_competitions, normalize_url
from src.extractor import is_likely_recap_noise
from src.models import Competition, SourceHealth
from src.notifier import render_digest_email, select_deadline_reminders
from src.ranker import CompetitionRanker

ROOT = Path(__file__).resolve().parent.parent


def load_scoring_cfg() -> dict:
    with (ROOT / "config" / "scoring.yaml").open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)["scoring"]


def test_parse_prize_to_cny() -> None:
    assert parse_prize_to_cny("总奖金 100万") == 1_000_000
    assert parse_prize_to_cny("50万元") == 500_000
    assert parse_prize_to_cny("$50,000") == 360_000
    assert parse_prize_to_cny(100000, "￥") == 100_000
    assert parse_prize_to_cny("无奖金") is None


def test_recap_noise_filter() -> None:
    assert is_likely_recap_noise("真机砺剑，淬火成钢——首届昇腾算子黑客松大赛收官") is True
    assert is_likely_recap_noise("2026 华为昇腾 CANN 算子大赛正式开启报名，总奖金100万") is False
    assert is_likely_recap_noise("2026 华为昇腾与鲲鹏高校校赛报名通知，一等奖 2000 元") is False
    assert is_likely_recap_noise("某科技公司发布季度财报") is True


def test_bing_redirect_unwrap() -> None:
    wrapped = "https://www.bing.com/news/apiclick.aspx?ref=FexRss&url=https%3a%2f%2fwww.hiascend.com%2fmatch%2f2026"
    assert unwrap_bing_redirect(wrapped) == "https://www.hiascend.com/match/2026"


def test_dedup_prefers_official_url_and_guards_year() -> None:
    today = date(2026, 12, 23)
    wechat_item = Competition(
        id="c1",
        name="2026 华为昇腾 CANN 算子开发大赛",
        organizer="华为昇腾",
        official_url="https://mp.weixin.qq.com/s/abcdef?utm_source=test",
        source_urls=["https://mp.weixin.qq.com/s/abcdef?utm_source=test"],
        sources=["wechat_search:bocha"],
        prize_pool_cny=1_000_000,
        prize_text="总奖金 100 万元",
        notified_new=True,
    )
    official_item = Competition(
        id="c2",
        name="2026华为昇腾CANN算子开发大赛",
        organizer="华为昇腾",
        official_url="https://www.hiascend.com/activity/cann-2026",
        source_urls=["https://www.hiascend.com/activity/cann-2026"],
        sources=["web_search:bocha"],
        registration_deadline="2027-02-01",
    )
    next_year_item = Competition(
        id="c3",
        name="2027 华为昇腾 CANN 算子开发大赛",
        organizer="华为昇腾",
        official_url="https://www.hiascend.com/activity/cann-2027",
        source_urls=["https://www.hiascend.com/activity/cann-2027"],
        sources=["web_search:bocha"],
    )

    assert normalize_url("https://mp.weixin.qq.com/s/abcdef?utm_source=test&spm=1") == "https://mp.weixin.qq.com/s/abcdef"
    merged, added = merge_competitions([wechat_item], [official_item, next_year_item], today)
    assert len(merged) == 2
    assert len(added) == 1
    first = merged[0]
    assert first.official_url == "https://www.hiascend.com/activity/cann-2026"
    assert first.notified_new is True
    assert first.registration_deadline == "2027-02-01"


def test_prize_first_big_tech_ranking() -> None:
    ranker = CompetitionRanker(load_scoring_cfg())
    huawei = Competition(
        id="hw",
        name="华为昇腾算子开发大赛 2026",
        organizer="华为昇腾",
        domains=["算子优化 / AI Infra"],
        official_url="https://www.hiascend.com/match",
        prize_pool_cny=1_000_000,
        prize_text="总奖金 100 万 + 华为校招绿色通道",
        eligibility="高校学生独立赛道",
        student_friendly=True,
    )
    kaggle = Competition(
        id="kg",
        name="Global Tabular Challenge",
        organizer="Kaggle",
        domains=["Data Science"],
        official_url="https://www.kaggle.com/competitions/global-tabular",
        prize_pool_cny=360_000,
        prize_text="$50,000",
        student_friendly=True,
    )
    small = Competition(
        id="sm",
        name="某社区入门算法练习赛",
        organizer="某社区",
        domains=["机器学习"],
        official_url="https://example.com/small",
        prize_pool_cny=5_000,
        prize_text="¥5,000",
        student_friendly=True,
    )

    ranked = ranker.rank([small, kaggle, huawei])
    assert [c.id for c in ranked] == ["hw", "kg", "sm"]
    assert ranked[0].organizer_tier == "cn_big_tech"
    assert ranked[0].priority_score >= 95.0


def test_huawei_campus_ascend_kunpeng_scoring_and_badge() -> None:
    ranker = CompetitionRanker(load_scoring_cfg())
    campus = Competition(
        id="hw-campus",
        name="2026 华为昇腾与鲲鹏智能基座高校校赛",
        organizer="华为",
        domains=["计算机系统 / 并行计算"],
        official_url="https://www.hikunpeng.com/campus/2026",
        prize_pool_cny=10_000,
        prize_text="总奖金 1 万元（一等奖 2000 元 + 华为内推）",
        eligibility="全国高校在校生",
        student_friendly=True,
    )
    scored = ranker.score_one(campus)
    assert scored.organizer_tier == "cn_big_tech"
    assert scored.score_breakdown["student_and_perks"] == 12.0
    assert scored.score_breakdown["focus_domain"] == 8.0
    assert scored.priority_score >= 70.0

    _, html = render_digest_email(
        template_dir=ROOT / "templates",
        today=date(2026, 12, 23),
        new_competitions=[scored],
        reminders=[],
        weekly_top=[],
        health_list=[],
    )
    assert "校赛/高校赛道" in html


def test_deadline_reminders_milestone_dedup() -> None:
    today = date(2026, 12, 23)
    c_7d = Competition(
        id="r7",
        name="天池大模型赛",
        official_url="https://tianchi.aliyun.com/1",
        registration_deadline="2026-12-30",
        notified_new=True,
        reminded_days=[],
        status="open",
    )
    c_3d_already = Competition(
        id="r3",
        name="已提醒3天赛",
        official_url="https://tianchi.aliyun.com/2",
        registration_deadline="2026-12-26",
        notified_new=True,
        reminded_days=[7, 3],
        status="open",
    )
    c_1d = Competition(
        id="r1",
        name="明日截止赛",
        official_url="https://tianchi.aliyun.com/3",
        registration_deadline="2026-12-24",
        notified_new=True,
        reminded_days=[7, 3],
        status="open",
    )

    reminders = select_deadline_reminders([c_7d, c_3d_already, c_1d], today, [7, 3, 1])
    assert [(r.comp.id, r.milestone) for r in reminders] == [("r1", 1), ("r7", 7)]


def test_rss_atom_wechat_parser() -> None:
    atom_xml = """<?xml version="1.0" encoding="utf-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>昇腾社区公众号</title>
      <entry>
        <title>2026 昇腾 CANN 算子挑战赛开启报名，百万奖池等你来战！</title>
        <link href="https://mp.weixin.qq.com/s/test123"/>
        <summary>总奖金100万元，面向全国高校学生开放报名。</summary>
      </entry>
      <entry>
        <title>昇腾版本日常文档更新说明</title>
        <link href="https://mp.weixin.qq.com/s/doc456"/>
        <summary>常规 API 变更日志。</summary>
      </entry>
    </feed>"""
    collector = RSSCollector(feeds=[], keyword_filter=["大赛", "挑战赛", "算子", "奖池"])
    items = collector._parse_feed_xml(atom_xml, "昇腾社区", "wechat_rss")
    assert len(items) == 1
    assert items[0].source == "wechat_rss"
    assert "昇腾" in items[0].title


def test_render_digest_email_contains_required_fields() -> None:
    today = date(2026, 12, 23)
    comp = Competition(
        id="hw1",
        name="华为昇腾算子开发大赛 2026",
        organizer="华为昇腾",
        organizer_tier="cn_big_tech",
        domains=["算子优化 / AI Infra"],
        official_url="https://www.hiascend.com/match/2026",
        sources=["web_search:bocha"],
        prize_pool_cny=1_000_000,
        prize_text="总奖金 100 万元",
        registration_deadline="2027-01-15",
        schedule_summary="报名截止 2027-01-15",
        location="初赛线上；决赛深圳",
        participation_mode="1-3 人组队，官网报名提交 CANN 算子代码",
        eligibility="不限（设高校独立赛道）",
        priority_score=98.0,
    )
    subject, html = render_digest_email(
        template_dir=ROOT / "templates",
        today=today,
        new_competitions=[comp],
        reminders=[],
        weekly_top=[comp],
        health_list=[SourceHealth(name="tianchi", ok=True, fetched_count=7)],
    )
    assert "新增 1 场" in subject
    for expected in (
        "华为昇腾算子开发大赛 2026",
        "算子优化 / AI Infra",
        "https://www.hiascend.com/match/2026",
        "2027-01-15",
        "初赛线上；决赛深圳",
        "1-3 人组队",
        "总奖金 100 万元",
    ):
        assert expected in html


def test_daily_heartbeat_when_no_new_items_and_backup_skip(tmp_path: Path, monkeypatch) -> None:
    import src.main as main_mod
    from src.models import CompetitionStore

    today = date(2026, 12, 24)
    comp = Competition(
        id="hw-top",
        name="华为昇腾算子开发大赛 2026",
        organizer="华为昇腾",
        organizer_tier="cn_big_tech",
        official_url="https://www.hiascend.com/match/2026",
        prize_pool_cny=1_000_000,
        prize_text="总奖金 100 万元",
        notified_new=True,
        status="open",
    )
    subject, html = render_digest_email(
        template_dir=ROOT / "templates",
        today=today,
        new_competitions=[],
        reminders=[],
        weekly_top=[comp],
        health_list=[],
    )
    assert "今日无新增" in subject
    assert "Top 1 速览" in subject
    assert "华为昇腾算子开发大赛 2026" in html

    # Verify backup cron skips immediately if last_digest_date == today
    from datetime import datetime
    from zoneinfo import ZoneInfo

    today_cn = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    store_file = tmp_path / "competitions.json"
    main_mod.save_store(
        store_file,
        CompetitionStore(last_digest_date=today_cn, competitions=[comp]),
    )
    monkeypatch.setattr(main_mod, "DATA_PATH", store_file)
    res = main_mod.run_pipeline(skip_if_sent_today=True)
    assert res["email_sent"] is False
    assert res["skipped_already_sent_today"] is True
