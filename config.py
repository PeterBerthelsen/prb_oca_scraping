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


def _load_env() -> None:
    """Load .env from the same directory as config.py — no python-dotenv needed."""
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key   = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


_load_env()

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
TG_LIMIT     = 4000   # Safe margin below Telegram's 4096-char limit
DC_LIMIT     = 1900   # Safe margin below Discord's 2000-char limit
TIMEOUT      = 60     # Seconds before a request times out
RETRIES      = 2      # Number of retries after the initial attempt
RETRY_DELAY  = 5      # Seconds to wait between retries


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
        for attempt in range(1 + RETRIES):
            try:
                r = requests.post(
                    f"{TELEGRAM_API}/sendMessage",
                    json={"chat_id": chat_id, "text": chunk},
                    timeout=TIMEOUT,
                )
                if r.status_code == 429:
                    retry_after = float(r.json().get("parameters", {}).get("retry_after", 5))
                    print(f"    [TG] Rate limited — sleeping {retry_after}s")
                    time.sleep(retry_after + 0.5)
                    continue  # retry the same chunk
                if not r.ok:
                    print(f"    [TG] Error {r.status_code}: {r.text[:300]}")
                    all_ok = False
                break
            except requests.exceptions.ReadTimeout:
                # Don't retry — message may have already been delivered
                print(f"    [TG] Read timeout (not retrying to avoid duplicates)")
                all_ok = False
                break
            except Exception as e:
                if attempt < RETRIES:
                    print(f"    [TG] Attempt {attempt + 1} failed, retrying in {RETRY_DELAY}s: {e}")
                    time.sleep(RETRY_DELAY)
                else:
                    print(f"    [TG] Exception: {e}")
                    all_ok = False
        time.sleep(0.4)
    return all_ok


def tg_photo(chat_id: str, photo_url: str, caption: str = "") -> bool:
    """Send a photo to Telegram by URL."""
    for attempt in range(1 + RETRIES):
        try:
            r = requests.post(
                f"{TELEGRAM_API}/sendPhoto",
                json={
                    "chat_id": chat_id,
                    "photo": photo_url,
                    "caption": caption[:1024],
                },
                timeout=TIMEOUT,
            )
            if r.status_code == 429:
                retry_after = float(r.json().get("parameters", {}).get("retry_after", 5))
                print(f"    [TG photo] Rate limited — sleeping {retry_after}s")
                time.sleep(retry_after + 0.5)
                continue  # retry
            if not r.ok:
                print(f"    [TG photo] Error {r.status_code}: {r.text[:300]}")
                return False
            return True
        except requests.exceptions.ReadTimeout:
            print(f"    [TG photo] Read timeout (not retrying to avoid duplicates)")
            return False
        except Exception as e:
            if attempt < RETRIES:
                print(f"    [TG photo] Attempt {attempt + 1} failed, retrying in {RETRY_DELAY}s: {e}")
                time.sleep(RETRY_DELAY)
            else:
                print(f"    [TG photo] Exception: {e}")
    return False


# ── Discord senders ───────────────────────────────────────────────────────────

def dc_send(webhook: str, content: str) -> bool:
    """Send text to a Discord webhook. Splits automatically if needed."""
    all_ok = True
    for chunk in chunk_text(content, DC_LIMIT):
        for attempt in range(1 + RETRIES):
            try:
                r = requests.post(webhook, json={"content": chunk}, timeout=TIMEOUT)
                if r.status_code == 429:
                    retry_after = float(r.json().get("retry_after", 1))
                    print(f"    [DC] Rate limited — sleeping {retry_after}s")
                    time.sleep(retry_after + 0.5)
                    r = requests.post(webhook, json={"content": chunk}, timeout=TIMEOUT)
                if not r.ok:
                    print(f"    [DC] Error {r.status_code}: {r.text[:300]}")
                    all_ok = False
                break
            except Exception as e:
                if attempt < RETRIES:
                    print(f"    [DC] Attempt {attempt + 1} failed, retrying in {RETRY_DELAY}s: {e}")
                    time.sleep(RETRY_DELAY)
                else:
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
    for attempt in range(1 + RETRIES):
        try:
            r = requests.post(webhook, json={"embeds": [embed]}, timeout=TIMEOUT)
            if r.status_code == 429:
                retry_after = float(r.json().get("retry_after", 1))
                time.sleep(retry_after + 0.5)
                r = requests.post(webhook, json={"embeds": [embed]}, timeout=TIMEOUT)
            if not r.ok:
                print(f"    [DC embed] Error {r.status_code}: {r.text[:300]}")
                return False
            return True
        except Exception as e:
            if attempt < RETRIES:
                print(f"    [DC embed] Attempt {attempt + 1} failed, retrying in {RETRY_DELAY}s: {e}")
                time.sleep(RETRY_DELAY)
            else:
                print(f"    [DC embed] Exception: {e}")
    return False


# ── HTTP fetch ────────────────────────────────────────────────────────────────

def fetch(url: str) -> str | None:
    """GET a URL and return response text, or None on failure."""
    for attempt in range(1 + RETRIES):
        try:
            r = requests.get(url, headers=OCA_HEADERS, timeout=TIMEOUT)
            r.raise_for_status()
            return r.text
        except Exception as e:
            if attempt < RETRIES:
                print(f"    [fetch] Attempt {attempt + 1} failed, retrying in {RETRY_DELAY}s: {e}")
                time.sleep(RETRY_DELAY)
            else:
                print(f"    [fetch] Error ({url}): {e}")
    return None
