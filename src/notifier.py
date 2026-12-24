from __future__ import annotations

import os
import smtplib
from dataclasses import dataclass
from datetime import date
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from src.collectors.base import build_http_client, format_prize_cny
from src.models import Competition, SourceHealth


@dataclass
class ReminderItem:
    comp: Competition
    days_left: int
    milestone: int


def select_deadline_reminders(
    competitions: list[Competition],
    today: date,
    milestones: list[int],
) -> list[ReminderItem]:
    """Select open competitions hitting an unnotified deadline milestone (e.g., 7, 3, 1 days left)."""
    sorted_milestones = sorted(milestones)  # ascending: [1, 3, 7]
    reminders: list[ReminderItem] = []
    for comp in competitions:
        if comp.status != "open" or not comp.notified_new:
            continue
        days_left = comp.days_left(today)
        if days_left is None or days_left < 0:
            continue
        # Trigger the tightest milestone that days_left <= milestone and has not been reminded yet
        for m in sorted_milestones:
            if days_left <= m:
                if m not in comp.reminded_days:
                    reminders.append(ReminderItem(comp=comp, days_left=days_left, milestone=m))
                break
    reminders.sort(key=lambda r: (r.days_left, -r.comp.priority_score))
    return reminders


def render_digest_email(
    *,
    template_dir: Path,
    today: date,
    new_competitions: list[Competition],
    reminders: list[ReminderItem],
    weekly_top: list[Competition],
    health_list: list[SourceHealth],
    secondary_max_items: int = 15,
) -> tuple[str, str]:
    """Render (subject, html_body) for the daily competition digest."""
    primary_new = [
        c
        for c in new_competitions
        if c.organizer_tier in ("cn_big_tech", "cn_ai_or_ccf")
        or (c.prize_pool_cny or 0) >= 30_000
        or c.priority_score >= 55.0
    ]
    primary_ids = {c.id for c in primary_new}
    secondary_new = [c for c in new_competitions if c.id not in primary_ids][:secondary_max_items]

    all_prizes = [c.prize_pool_cny for c in [*primary_new, *secondary_new] if c.prize_pool_cny]
    top_prize_label = format_prize_cny(max(all_prizes)) if all_prizes else ""

    parts = [f"[竞赛日报 {today.isoformat()}]"]
    total_new = len(primary_new) + len(secondary_new)
    if total_new:
        prize_suffix = f"（最高 {top_prize_label}）" if top_prize_label else ""
        parts.append(f"🆕 新增 {total_new} 场{prize_suffix}")
    if reminders:
        parts.append(f"⏰ {len(reminders)} 场即将截止")
    if weekly_top and not total_new and not reminders:
        parts.append(f"📋 今日无新增 · 在报高奖金 Top {len(weekly_top)} 速览")
    elif not total_new and not reminders:
        parts.append("📋 今日暂无新增赛事")
    subject = " ".join(parts)

    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    template = env.get_template("digest_email.html.j2")
    html = template.render(
        subject=subject,
        today=today,
        today_str=today.isoformat(),
        primary_new=primary_new,
        secondary_new=secondary_new,
        reminders=reminders,
        weekly_top=weekly_top,
        health_list=health_list,
        top_prize_label=top_prize_label,
    )
    return subject, html


def send_email(subject: str, html_body: str) -> None:
    """Send HTML email via SMTP (QQ/163/Gmail) or optional Resend HTTP API."""
    provider = (os.getenv("MAIL_PROVIDER") or "smtp").strip().lower()
    mail_to_raw = (os.getenv("MAIL_TO") or "").strip()
    if not mail_to_raw:
        raise ValueError("未配置 MAIL_TO 环境变量")
    recipients = [addr.strip() for addr in mail_to_raw.split(",") if addr.strip()]

    if provider == "resend":
        api_key = (os.getenv("RESEND_API_KEY") or "").strip()
        mail_from = (os.getenv("MAIL_FROM") or "Competition Radar <onboarding@resend.dev>").strip()
        if not api_key:
            raise ValueError("MAIL_PROVIDER=resend 但未配置 RESEND_API_KEY")
        with build_http_client(
            timeout=20.0,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        ) as client:
            resp = client.post(
                "https://api.resend.com/emails",
                json={
                    "from": mail_from,
                    "to": recipients,
                    "subject": subject,
                    "html": html_body,
                },
            )
            resp.raise_for_status()
        return

    smtp_host = (os.getenv("SMTP_HOST") or "").strip()
    smtp_port = int((os.getenv("SMTP_PORT") or "465").strip())
    smtp_user = (os.getenv("SMTP_USER") or "").strip()
    smtp_pass = (os.getenv("SMTP_PASS") or "").strip()
    mail_from = (os.getenv("MAIL_FROM") or "").strip() or smtp_user

    if not all([smtp_host, smtp_user, smtp_pass]):
        raise ValueError("SMTP 配置不完整，请检查 SMTP_HOST / SMTP_USER / SMTP_PASS")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = mail_from
    msg["To"] = ", ".join(recipients)
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=20) as server:
            server.login(smtp_user, smtp_pass)
            server.sendmail(mail_from, recipients, msg.as_string())
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp_user, smtp_pass)
            server.sendmail(mail_from, recipients, msg.as_string())
