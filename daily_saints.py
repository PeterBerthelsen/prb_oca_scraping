#!/usr/bin/env python3
"""
daily_saints.py — Post today's OCA saints and commemorations to Telegram.

Schedule: 6:05 AM ET
Target:   Telegram channel (SAINTS_CHANNEL)

Replaces the 'Daily Saints' OpenClaw cron job.

Message sequence:
  1. Header — date and list of all saints commemorated today
  2. For each saint (skipping "No information available"):
       - Photo with saint name as caption (if icon exists)
       - Full life text (split into chunks if needed)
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

from config import OCA_BASE, SAINTS_CHANNEL, fetch, tg_send, tg_photo

ET = ZoneInfo("America/New_York")

SKIP_PHRASE = "No information available at this time."


def today_et() -> datetime:
    return datetime.now(tz=ET)


def fmt_date(dt: datetime) -> str:
    return dt.strftime("%A, %B %-d %Y")


# ── Scraping ──────────────────────────────────────────────────────────────────

def scrape_saints_index(dt: datetime) -> list[dict]:
    """
    Scrape https://www.oca.org/saints/lives/YYYY/MM/DD for today's saints.

    Returns list of {"name": str, "url": str}.
    """
    url  = f"{OCA_BASE}/saints/lives/{dt.strftime('%Y/%m/%d')}"
    html = fetch(url)
    if not html:
        return []

    soup      = BeautifulSoup(html, "html.parser")
    date_path = dt.strftime("%Y/%m/%d")

    # Links matching /saints/lives/YYYY/MM/DD/<slug>
    link_re = re.compile(rf"^/saints/lives/{re.escape(date_path)}/[^/\"'\s]+$")

    saints: list[dict] = []
    seen_urls: set[str] = set()
    seen_ids:  set[str] = set()

    for a in soup.find_all("a", href=link_re):
        href = a["href"].rstrip("/")  # normalise trailing slash

        # Deduplicate by exact URL
        if href in seen_urls:
            continue
        seen_urls.add(href)

        # Deduplicate by numeric saint ID (catches URL variants of the same saint)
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
        # e.g. /saints/lives/2026/02/27/103172-saint-raphael-of-brooklyn
        if not name or name.lower().startswith("read"):
            slug = href.rstrip("/").split("/")[-1]
            slug = re.sub(r"^\d+-", "", slug)   # strip leading numeric ID
            name = slug.replace("-", " ").title()

        if not name:
            continue

        saints.append({
            "name": name,
            "url":  f"{OCA_BASE}{href}",
        })

    return saints


def scrape_saint_page(url: str) -> dict:
    """
    Fetch an individual saint's page.

    Returns:
      {
        "name":      str,
        "icon_url":  str | None,
        "life_text": str,
      }

    Icon images live at images.oca.org/icons/lg/ — OCA's standard path.
    """
    html = fetch(url)
    if not html:
        return {}

    soup = BeautifulSoup(html, "html.parser")

    # Name from the first meaningful heading
    name = ""
    for tag_name in ("h1", "h2"):
        h = soup.find(tag_name)
        if h and len(h.get_text(strip=True)) > 3:
            name = h.get_text(strip=True)
            break

    # Icon — OCA hosts icons at images.oca.org/icons/
    icon_url: str | None = None
    for img in soup.find_all("img"):
        src = img.get("src", "")
        if "oca.org/icons" in src or "images.oca.org" in src:
            icon_url = src
            break

    # Strip nav/chrome before extracting life text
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
        # Use only the direct text of each <p> (NavigableString children), not
        # the cumulative get_text() which includes all nested <p> content.
        # OCA saint pages use deeply nested <p> tags, so get_text() would return
        # the same text repeated for every level of nesting.
        paragraphs = []
        for p in content.find_all("p"):
            direct = " ".join(
                s.strip() for s in p.children
                if isinstance(s, NavigableString) and s.strip()
            )
            if len(direct) > 30:
                paragraphs.append(direct)
        life_text = "\n\n".join(paragraphs) if paragraphs else content.get_text("\n", strip=True)
    else:
        life_text = soup.get_text("\n", strip=True)

    return {
        "name":      name,
        "icon_url":  icon_url,
        "life_text": life_text.strip(),
    }


# ── Main ──────────────────────────────────────────────────────────────────────

def run() -> None:
    dt       = today_et()
    date_str = fmt_date(dt)
    print(f"[daily_saints] {date_str}")

    saints = scrape_saints_index(dt)

    if not saints:
        tg_send(SAINTS_CHANNEL, f"Error retrieving saints. Visit: {OCA_BASE}/saints/lives")
        sys.exit(1)

    # ── Message 1: Header ────────────────────────────────────────────────────
    header_lines = [f"✝️ {date_str}", "", "Today's Commemorations:"]
    for s in saints:
        header_lines.append(f"— {s['name']}")

    tg_send(SAINTS_CHANNEL, "\n".join(header_lines))
    time.sleep(0.5)

    # ── Per-saint messages ───────────────────────────────────────────────────
    for s in saints:
        print(f"  Fetching: {s['name']}...")
        data = scrape_saint_page(s["url"])

        if not data:
            print(f"    ⚠️ No data returned for {s['name']}")
            continue

        life_text = data.get("life_text", "").strip()

        if not life_text or SKIP_PHRASE in life_text:
            print(f"    Skipping (no info): {s['name']}")
            continue

        name     = data.get("name") or s["name"]
        icon_url = data.get("icon_url")

        if icon_url:
            print(f"    Sending icon: {icon_url}")
            success = tg_photo(SAINTS_CHANNEL, icon_url, caption=name)
            if not success:
                # If photo fails, send name as text instead
                tg_send(SAINTS_CHANNEL, name)
        else:
            tg_send(SAINTS_CHANNEL, name)

        tg_send(SAINTS_CHANNEL, life_text)
        time.sleep(1.5)

    print("[daily_saints] Done.")


if __name__ == "__main__":
    run()
