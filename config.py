"""
config.py — Shared configuration and helpers for OpenClaw cron replacement scripts.

All credentials are loaded from a .env file alongside these scripts (or from
environment variables already set in the shell). Copy .env.example to .env and
fill in your values — never commit .env to version control.
"""

from __future__ import annotations

import os
import re
import time
import requests
from dotenv import load_dotenv

load_dotenv()

# ── Telegram ──────────────────────────────────────────────────────────────────
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_API       = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"

READINGS_CHANNEL = os.getenv("READINGS_CHANNEL", "")
SAINTS_CHANNEL   = os.getenv("SAINTS_CHANNEL", "")
DIGEST_CHANNEL   = os.getenv("DIGEST_CHANNEL", "")

# ── Discord ───────────────────────────────────────────────────────────────────
DISCORD_DIGEST_WEBHOOK = os.getenv("DISCORD_DIGEST_WEBHOOK", "")

# ── OCA ───────────────────────────────────────────────────────────────────────
OCA_BASE = "https://www.oca.org"
OCA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:122.0) Gecko/20100101 Firefox/122.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}

# ── Weather ───────────────────────────────────────────────────────────────────
WEATHER_LAT = float(os.getenv("WEATHER_LAT", "0"))
WEATHER_LON = float(os.getenv("WEATHER_LON", "0"))

# ── Brave Search ──────────────────────────────────────────────────────────────
BRAVE_SEARCH_KEY = os.getenv("BRAVE_SEARCH_KEY", "")

# ── Message limits ────────────────────────────────────────────────────────────
TG_LIMIT = 4000   # Safe margin below Telegram's 4096-char limit
DC_LIMIT = 1900   # Safe margin below Discord's 2000-char limit


# ── Text helpers ──────────────────────────────────────────────────────────────

def chunk_text(text: str, max_len: int = TG_LIMIT) -> list[str]:
    """
    Split text into chunks at natural break points.
    Priority: double newline → single newline → sentence end → word boundary.
    """
    text = text.strip()
    if len(text) <= max_len:
        return [text]

    chunks: list[str] = []
    remaining = text

    while len(remaining) > max_len:
        # Double newline
        idx = remaining.rfind("\n\n", 0, max_len)
        if idx > 50:
            chunks.append(remaining[:idx].rstrip())
            remaining = remaining[idx:].lstrip()
            continue

        # Single newline
        idx = remaining.rfind("\n", 0, max_len)
        if idx > 50:
            chunks.append(remaining[:idx].rstrip())
            remaining = remaining[idx:].lstrip()
            continue

        # Sentence boundary
        broken = False
        for punct in (". ", "! ", "? "):
            idx = remaining.rfind(punct, 0, max_len)
            if idx > 50:
                split_at = idx + len(punct)
                chunks.append(remaining[:split_at].rstrip())
                remaining = remaining[split_at:].lstrip()
                broken = True
                break

        if broken:
            continue

        # Last resort: word boundary
        idx = remaining.rfind(" ", 0, max_len)
        if idx > 0:
            chunks.append(remaining[:idx])
            remaining = remaining[idx:].lstrip()
        else:
            chunks.append(remaining[:max_len])
            remaining = remaining[max_len:]

    if remaining.strip():
        chunks.append(remaining.strip())

    return [c for c in chunks if c.strip()]


# ── Telegram senders ──────────────────────────────────────────────────────────

def tg_send(chat_id: str, text: str) -> bool:
    """Send text to a Telegram channel. Splits automatically if needed."""
    all_ok = True
    for chunk in chunk_text(text, TG_LIMIT):
        try:
            r = requests.post(
                f"{TELEGRAM_API}/sendMessage",
                json={"chat_id": chat_id, "text": chunk},
                timeout=30,
            )
            if not r.ok:
                print(f"    [TG] Error {r.status_code}: {r.text[:300]}")
                all_ok = False
        except Exception as e:
            print(f"    [TG] Exception: {e}")
            all_ok = False
        time.sleep(0.4)
    return all_ok


def tg_photo(chat_id: str, photo_url: str, caption: str = "") -> bool:
    """Send a photo to Telegram by URL."""
    try:
        r = requests.post(
            f"{TELEGRAM_API}/sendPhoto",
            json={
                "chat_id": chat_id,
                "photo": photo_url,
                "caption": caption[:1024],
            },
            timeout=30,
        )
        if not r.ok:
            print(f"    [TG photo] Error {r.status_code}: {r.text[:300]}")
            return False
        return True
    except Exception as e:
        print(f"    [TG photo] Exception: {e}")
        return False


# ── Discord senders ───────────────────────────────────────────────────────────

def dc_send(webhook: str, content: str) -> bool:
    """Send text to a Discord webhook. Splits automatically if needed."""
    all_ok = True
    for chunk in chunk_text(content, DC_LIMIT):
        try:
            r = requests.post(webhook, json={"content": chunk}, timeout=30)
            if r.status_code == 429:
                retry_after = float(r.json().get("retry_after", 1))
                print(f"    [DC] Rate limited — sleeping {retry_after}s")
                time.sleep(retry_after + 0.5)
                r = requests.post(webhook, json={"content": chunk}, timeout=30)
            if not r.ok:
                print(f"    [DC] Error {r.status_code}: {r.text[:300]}")
                all_ok = False
        except Exception as e:
            print(f"    [DC] Exception: {e}")
            all_ok = False
        time.sleep(0.5)
    return all_ok


def dc_embed(
    webhook: str,
    title: str,
    image_url: str = "",
    description: str = "",
) -> bool:
    """Send a Discord embed (with optional image and description)."""
    embed: dict = {"title": title[:256]}
    if image_url:
        embed["image"] = {"url": image_url}
    if description:
        embed["description"] = description[:4096]
    try:
        r = requests.post(webhook, json={"embeds": [embed]}, timeout=30)
        if r.status_code == 429:
            retry_after = float(r.json().get("retry_after", 1))
            time.sleep(retry_after + 0.5)
            r = requests.post(webhook, json={"embeds": [embed]}, timeout=30)
        if not r.ok:
            print(f"    [DC embed] Error {r.status_code}: {r.text[:300]}")
            return False
        return True
    except Exception as e:
        print(f"    [DC embed] Exception: {e}")
        return False


# ── HTTP fetch ────────────────────────────────────────────────────────────────

def fetch(url: str) -> str | None:
    """GET a URL and return response text, or None on failure."""
    try:
        r = requests.get(url, headers=OCA_HEADERS, timeout=30)
        r.raise_for_status()
        return r.text
    except Exception as e:
        print(f"    [fetch] Error ({url}): {e}")
        return None
