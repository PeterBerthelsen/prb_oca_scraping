#!/usr/bin/env python3
"""
daily_readings.py — Post today's OCA scripture readings to Telegram.

Schedule: 6:00 AM ET
Target:   Telegram channel (READINGS_CHANNEL)

Replaces the 'Daily Readings' OpenClaw cron job.

Two messages:
  1. Header — date, liturgical day, reading list with labels
  2. Full scripture texts (split into multiple messages if needed)
"""

import re
import sys
import os
from datetime import datetime
from zoneinfo import ZoneInfo

# Pyto / Apple Shortcuts: ensure config.py is findable regardless of cwd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bs4 import BeautifulSoup

from config import OCA_BASE, READINGS_CHANNEL, fetch, tg_send, chunk_text, TG_LIMIT

ET = ZoneInfo("America/New_York")


def today_et() -> datetime:
    return datetime.now(tz=ET)


def fmt_date(dt: datetime) -> str:
    # e.g. "Wednesday, February 26 2026"
    return dt.strftime("%A, %B %-d %Y")


# ── Scraping ──────────────────────────────────────────────────────────────────

def scrape_readings_index(dt: datetime) -> dict:
    """
    Scrape https://www.oca.org/readings for today's liturgical info.

    Returns:
      {
        "liturgical_day": str,
        "fasting": str,
        "readings": [{"label": str, "ref": str, "url": str, "num": int}, ...]
      }

    If the page structure ever changes, the selectors most likely to need
    adjustment are:
      - The h1/h2 lookup for liturgical_day
      - The regex for the fasting rule
      - The reading link pattern (should be stable as it's URL-based)
    """
    html = fetch(f"{OCA_BASE}/readings")
    if not html:
        return {}

    soup = BeautifulSoup(html, "html.parser")
    result: dict = {"liturgical_day": "", "fasting": "", "readings": []}

    # Liturgical day — first meaningful heading on the page
    for tag_name in ("h1", "h2", "h3"):
        h = soup.find(tag_name)
        if h and len(h.get_text(strip=True)) > 5:
            result["liturgical_day"] = h.get_text(strip=True)
            break

    # Fasting rule — look for standard OCA fasting designations anywhere on page
    page_text = soup.get_text(" ", strip=True)
    fasting_match = re.search(
        r"\b(Strict Fast|Wine and Oil|Fish Allowed|No Fast|Fast[- ]?Free)\b",
        page_text,
        re.IGNORECASE,
    )
    if fasting_match:
        result["fasting"] = fasting_match.group(0)

    # Reading links — pattern: /readings/daily/YYYY/MM/DD/N
    date_path = dt.strftime("%Y/%m/%d")
    link_re   = re.compile(rf"/readings/daily/{re.escape(date_path)}/(\d+)")

    seen: set[int] = set()
    for a in soup.find_all("a", href=link_re):
        href = a["href"]
        m = link_re.search(href)
        if not m:
            continue
        num = int(m.group(1))
        if num in seen:
            continue
        seen.add(num)

        # Try to extract the liturgical hour label from surrounding context
        parent_text = a.parent.get_text(" ", strip=True) if a.parent else ""
        label_m = re.match(
            r"^([\w\s]+(Hour|Matins|Vespers|Liturgy|Epistle|Gospel|Reading))\s*:",
            parent_text,
        )
        label = label_m.group(1).strip() if label_m else f"Reading {num}"

        full_url = f"{OCA_BASE}{href}" if href.startswith("/") else href
        result["readings"].append({
            "label": label,
            "ref":   a.get_text(strip=True),
            "url":   full_url,
            "num":   num,
        })

    result["readings"].sort(key=lambda r: r["num"])
    return result


def scrape_reading_text(url: str) -> str:
    """
    Fetch an individual reading page and return the scripture text.

    OCA reading pages contain the full text in the main content area.
    We strip navigation and collect <p> elements from the content div.
    """
    html = fetch(url)
    if not html:
        return ""

    soup = BeautifulSoup(html, "html.parser")

    # Remove chrome
    for tag in soup.find_all(["nav", "header", "footer", "aside", "script", "style"]):
        tag.decompose()

    # Find content container — try specific classes first, then fall back
    content = (
        soup.find("div", class_=re.compile(r"\b(reading|content|article|main)\b", re.I))
        or soup.find("article")
        or soup.find("main")
        or soup.body
    )

    if not content:
        return soup.get_text("\n", strip=True)

    paragraphs = [
        p.get_text(" ", strip=True)
        for p in content.find_all("p")
        if len(p.get_text(strip=True)) > 30
    ]

    if paragraphs:
        return "\n\n".join(paragraphs)

    # Fallback: raw text from the content block
    return content.get_text("\n", strip=True)


# ── Main ──────────────────────────────────────────────────────────────────────

def run() -> None:
    dt       = today_et()
    date_str = fmt_date(dt)
    print(f"[daily_readings] {date_str}")

    data = scrape_readings_index(dt)

    if not data:
        tg_send(READINGS_CHANNEL, f"Error retrieving readings. Visit: {OCA_BASE}/readings")
        sys.exit(1)

    # ── Message 1: Header ────────────────────────────────────────────────────
    lines = [f"✝️ {date_str}"]

    if data.get("liturgical_day"):
        lines.append(f"\n{data['liturgical_day']}")

    if data.get("fasting"):
        lines.append(f"Fasting: {data['fasting']}")

    if data.get("readings"):
        lines.append("")
        for r in data["readings"]:
            lines.append(f"{r['label']}: {r['ref']}")
    else:
        lines.append("\n⚠️ No readings found.")

    header = "\n".join(lines)
    print(f"  Sending header ({len(header)} chars)...")
    tg_send(READINGS_CHANNEL, header)

    if not data.get("readings"):
        tg_send(READINGS_CHANNEL, f"No readings found. Visit: {OCA_BASE}/readings")
        sys.exit(1)

    # ── Message 2+: Full scripture texts ─────────────────────────────────────
    all_texts: list[str] = []
    for r in data["readings"]:
        print(f"  Fetching text: {r['label']}: {r['ref']}...")
        text = scrape_reading_text(r["url"])
        if text:
            all_texts.append(f"{r['ref']}\n\n{text}")
        else:
            print(f"    ⚠️ No text found for {r['ref']}")

    if all_texts:
        full_text = "\n\n".join(all_texts)
        print(f"  Sending texts ({len(full_text)} chars total)...")
        tg_send(READINGS_CHANNEL, full_text)
    else:
        tg_send(READINGS_CHANNEL, f"⚠️ Could not fetch reading texts. Visit: {OCA_BASE}/readings")

    print("[daily_readings] Done.")


if __name__ == "__main__":
    run()
