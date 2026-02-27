#!/usr/bin/env python3
"""
orthodox_discord_digest.py — Post unified Orthodox Daily Digest to Discord.

Schedule: 3:00 AM ET
Target:   Discord webhook (DISCORD_DIGEST_WEBHOOK)

Replaces the 'Orthodox Daily Digest (Discord)' OpenClaw cron job.

Message sequence:
  1. Header — date, liturgical day, tone, fasting rule
  2. Readings index + full scripture texts (split as needed)
  3. For each saint:
       - Embed with icon image (if available)
       - Full life text (split as needed)
"""

from __future__ import annotations

import re
import sys
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

# Pyto / Apple Shortcuts: ensure config.py is findable regardless of cwd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bs4 import BeautifulSoup, NavigableString

from config import (
    OCA_BASE,
    DISCORD_DIGEST_WEBHOOK,
    fetch,
    dc_send,
    dc_embed,
    chunk_text,
    DC_LIMIT,
)

ET = ZoneInfo("America/New_York")

SKIP_PHRASE = "No information available at this time."


def today_et() -> datetime:
    return datetime.now(tz=ET)


def fmt_date_display(dt: datetime) -> str:
    return dt.strftime("%A, %B %-d %Y")


def fmt_date_title(dt: datetime) -> str:
    return dt.strftime("%m/%d/%Y")


# ── Readings scraping ─────────────────────────────────────────────────────────

def scrape_readings_index(dt: datetime) -> dict:
    """
    Scrape https://www.oca.org/readings for liturgical info and reading list.

    Returns:
      {
        "liturgical_day": str,
        "tone":           str,
        "fasting":        str,
        "readings":       [{"label": str, "ref": str, "url": str, "num": int}, ...]
      }
    """
    html = fetch(f"{OCA_BASE}/readings")
    if not html:
        return {}

    soup      = BeautifulSoup(html, "html.parser")
    page_text = soup.get_text(" ", strip=True)
    result: dict = {"liturgical_day": "", "tone": "", "fasting": "", "readings": []}

    for tag_name in ("h1", "h2"):
        h = soup.find(tag_name)
        if h and len(h.get_text(strip=True)) > 5:
            result["liturgical_day"] = h.get_text(strip=True)
            break

    fasting_m = re.search(
        r"\b(Strict Fast|Wine and Oil|Fish Allowed|No Fast|Fast[- ]?Free)\b",
        page_text, re.IGNORECASE,
    )
    if fasting_m:
        result["fasting"] = fasting_m.group(0)

    tone_m = re.search(r"\bTone\s+(\d+)\b", page_text, re.IGNORECASE)
    if tone_m:
        result["tone"] = f"Tone {tone_m.group(1)}"

    date_path = dt.strftime("%Y/%m/%d")
    link_re   = re.compile(rf"/readings/daily/{re.escape(date_path)}/(\d+)")

    seen: set[int] = set()
    for a in soup.find_all("a", href=link_re):
        href = a["href"]
        m    = link_re.search(href)
        if not m:
            continue
        num = int(m.group(1))
        if num in seen:
            continue
        seen.add(num)

        parent_text = a.parent.get_text(" ", strip=True) if a.parent else ""
        label_m = re.match(
            r"^([\w\s]+(Hour|Matins|Vespers|Liturgy|Epistle|Gospel|Reading))\s*:",
            parent_text,
        )
        label    = label_m.group(1).strip() if label_m else f"Reading {num}"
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
    html = fetch(url)
    if not html:
        return ""

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(["nav", "header", "footer", "aside", "script", "style"]):
        tag.decompose()

    content = (
        soup.find("div", class_=re.compile(r"\b(reading|content|article|main)\b", re.I))
        or soup.find("article")
        or soup.find("main")
        or soup.body
    )
    if not content:
        return soup.get_text("\n", strip=True)

    paragraphs = []
    for p in content.find_all("p"):
        direct = " ".join(
            s.strip() for s in p.children
            if isinstance(s, NavigableString) and s.strip()
        )
        if len(direct) > 30:
            paragraphs.append(direct)
    return "\n\n".join(paragraphs) if paragraphs else content.get_text("\n", strip=True)


# ── Saints scraping ───────────────────────────────────────────────────────────

def scrape_saints_index(dt: datetime) -> list[dict]:
    url  = f"{OCA_BASE}/saints/lives/{dt.strftime('%Y/%m/%d')}"
    html = fetch(url)
    if not html:
        return []

    soup      = BeautifulSoup(html, "html.parser")
    date_path = dt.strftime("%Y/%m/%d")
    link_re   = re.compile(rf"^/saints/lives/{re.escape(date_path)}/[^/\"'\s]+$")

    saints: list[dict] = []
    seen_urls: set[str] = set()
    seen_ids:  set[str] = set()

    for a in soup.find_all("a", href=link_re):
        href = a["href"].rstrip("/")

        if href in seen_urls:
            continue
        seen_urls.add(href)

        slug     = href.split("/")[-1]
        id_match = re.match(r"^(\d+)", slug)
        if id_match:
            saint_id = id_match.group(1)
            if saint_id in seen_ids:
                continue
            seen_ids.add(saint_id)

        name = a.get_text(strip=True)

        # OCA listing pages often use generic link text like "Read the Life"
        # — look for a nearby heading instead
        if not name or name.lower().startswith("read"):
            for node in [a.parent, getattr(a.parent, "parent", None)]:
                if not node:
                    continue
                h = node.find(["h2", "h3", "h4", "h5", "strong"])
                if h:
                    candidate = h.get_text(strip=True)
                    if candidate and not candidate.lower().startswith("read"):
                        name = candidate
                        break

        # Last resort: derive a readable name from the URL slug
        if not name or name.lower().startswith("read"):
            slug = href.rstrip("/").split("/")[-1]
            slug = re.sub(r"^\d+-", "", slug)
            name = slug.replace("-", " ").title()

        if name:
            saints.append({"name": name, "url": f"{OCA_BASE}{href}"})

    return saints


def scrape_saint_page(url: str) -> dict:
    html = fetch(url)
    if not html:
        return {}

    soup = BeautifulSoup(html, "html.parser")

    name = ""
    for tag_name in ("h1", "h2"):
        h = soup.find(tag_name)
        if h and len(h.get_text(strip=True)) > 3:
            name = h.get_text(strip=True)
            break

    icon_url: str | None = None
    for img in soup.find_all("img"):
        src = img.get("src", "")
        if "oca.org/icons" in src or "images.oca.org" in src:
            icon_url = src
            break

    for tag in soup.find_all(["nav", "header", "footer", "aside", "script", "style"]):
        tag.decompose()

    content = (
        soup.find("div", class_=re.compile(r"\b(life|content|article|main)\b", re.I))
        or soup.find("article")
        or soup.find("main")
        or soup.body
    )

    life_text = ""
    if content:
        paragraphs = []
        for p in content.find_all("p"):
            direct = " ".join(
                s.strip() for s in p.children
                if isinstance(s, NavigableString) and s.strip()
            )
            if len(direct) > 30:
                paragraphs.append(direct)
        life_text = "\n\n".join(paragraphs) if paragraphs else content.get_text("\n", strip=True)

    return {"name": name, "icon_url": icon_url, "life_text": life_text.strip()}


# ── Main ──────────────────────────────────────────────────────────────────────

def run() -> None:
    dt           = today_et()
    date_display = fmt_date_display(dt)
    date_title   = fmt_date_title(dt)
    print(f"[discord_digest] {date_display}")

    print("  Scraping readings index...")
    rdata = scrape_readings_index(dt)

    print("  Scraping saints index...")
    saints = scrape_saints_index(dt)

    if not rdata and not saints:
        dc_send(DISCORD_DIGEST_WEBHOOK, f"⚠️ Error retrieving content. Visit: {OCA_BASE}/readings")
        sys.exit(1)

    # ── Message 1: Header ────────────────────────────────────────────────────
    header_lines = [f"# ☦️ ORTHODOX DAILY DIGEST — {date_title}"]
    if rdata.get("liturgical_day"):
        header_lines.append(rdata["liturgical_day"])
    if rdata.get("tone"):
        header_lines.append(rdata["tone"])
    header_lines.extend(["", "## Today's Fasting Rule"])
    header_lines.append(rdata.get("fasting") or "⚠️ Fasting rule not found")

    dc_send(DISCORD_DIGEST_WEBHOOK, "\n".join(header_lines))
    time.sleep(0.5)

    # ── Messages 2+: Readings ─────────────────────────────────────────────────
    if rdata.get("readings"):
        readings_index = "## Today's Readings\n"
        readings_index += "\n".join(
            f"{r['label']}: {r['ref']}" for r in rdata["readings"]
        )
        dc_send(DISCORD_DIGEST_WEBHOOK, readings_index)
        time.sleep(0.5)

        # Full scripture texts
        all_texts: list[str] = []
        for r in rdata["readings"]:
            print(f"  Fetching reading: {r['ref']}...")
            text = scrape_reading_text(r["url"])
            if text:
                all_texts.append(f"**{r['ref']}**\n\n{text}")

        if all_texts:
            full_text = "\n\n---\n\n".join(all_texts)
            for chunk in chunk_text(full_text, DC_LIMIT):
                dc_send(DISCORD_DIGEST_WEBHOOK, chunk)
                time.sleep(0.5)
    else:
        dc_send(DISCORD_DIGEST_WEBHOOK, f"⚠️ No readings found. Visit: {OCA_BASE}/readings")
        time.sleep(0.5)

    # ── Messages: Saints ─────────────────────────────────────────────────────
    if saints:
        commemoration_lines = ["## Today's Commemorations"]
        for s in saints:
            commemoration_lines.append(f"— [{s['name']}]({s['url']})")
        dc_send(DISCORD_DIGEST_WEBHOOK, "\n".join(commemoration_lines))
        time.sleep(0.5)

    for s in saints:
        print(f"  Fetching saint: {s['name']}...")
        data = scrape_saint_page(s["url"])

        if not data:
            continue

        life_text = data.get("life_text", "").strip()
        if not life_text or SKIP_PHRASE in life_text:
            print(f"    Skipping (no info): {s['name']}")
            continue

        name     = data.get("name") or s["name"]
        icon_url = data.get("icon_url")

        # Embed with icon and first ~300 chars as preview
        if icon_url:
            preview = (life_text[:297] + "…") if len(life_text) > 300 else life_text
            dc_embed(
                DISCORD_DIGEST_WEBHOOK,
                title=name,
                image_url=icon_url,
                description=preview,
            )
            time.sleep(0.5)

        # Full life text
        for chunk in chunk_text(f"**{name}**\n\n{life_text}", DC_LIMIT):
            dc_send(DISCORD_DIGEST_WEBHOOK, chunk)
            time.sleep(0.5)

    print("[discord_digest] Done.")


if __name__ == "__main__":
    run()
