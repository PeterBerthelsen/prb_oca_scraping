#!/usr/bin/env python3
"""
morning_digest.py — Post Peter's morning digest to Telegram.

Schedule: 6:35 AM ET
Target:   Telegram channel (DIGEST_CHANNEL)

Replaces the 'Morning Digest' OpenClaw cron job.

Sections (all included even if a source fails):
  ⛪ LITURGICAL DAY  — OCA readings page
  🌤️ WEATHER         — Open-Meteo API (no auth required)
  🎭 LOCAL EVENTS    — Brave Search API
  🧪 EXPERIMENTAL    — Anthropic Haiku API call (requires ANTHROPIC_API_KEY env var)

The experimental section uses a minimal direct Haiku call — far cheaper than a
full agent session. Set ANTHROPIC_API_KEY in your WSL ~/.profile or .env file.
If the key isn't found, the section falls back to a static message.
"""

import json
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from config import (
    OCA_BASE,
    DIGEST_CHANNEL,
    WEATHER_LAT,
    WEATHER_LON,
    BRAVE_SEARCH_KEY,
    fetch,
    tg_send,
)

ET = ZoneInfo("America/New_York")

WEATHER_CODES: dict[int, str] = {
    0:  "Clear sky",
    1:  "Mostly clear",
    2:  "Partly cloudy",
    3:  "Overcast",
    45: "Foggy",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Drizzle",
    55: "Heavy drizzle",
    61: "Light rain",
    63: "Rain",
    65: "Heavy rain",
    71: "Light snow",
    73: "Snow",
    75: "Heavy snow",
    80: "Rain showers",
    81: "Showers",
    82: "Heavy showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Heavy thunderstorm with hail",
}


def today_et() -> datetime:
    return datetime.now(tz=ET)


def fmt_date(dt: datetime) -> str:
    return dt.strftime("%A, %B %-d %Y")


# ── Liturgical info ───────────────────────────────────────────────────────────

def get_liturgical_info() -> dict:
    """
    Scrape OCA readings page for liturgical day designation and fasting rule.

    Returns: {"day": str, "fasting": str, "upcoming": str}
    """
    html = fetch(f"{OCA_BASE}/readings")
    if not html:
        return {"day": "⚠️ Unavailable", "fasting": "⚠️ Unavailable", "upcoming": ""}

    soup      = BeautifulSoup(html, "html.parser")
    page_text = soup.get_text(" ", strip=True)

    # Liturgical day from first meaningful heading
    day = ""
    for tag_name in ("h1", "h2", "h3"):
        h = soup.find(tag_name)
        if h and len(h.get_text(strip=True)) > 5:
            day = h.get_text(strip=True)
            break
    if not day:
        day = "⚠️ Could not determine liturgical day"

    # Fasting rule
    fasting_m = re.search(
        r"\b(Strict Fast|Wine and Oil|Fish Allowed|No Fast|Fast[- ]?Free)\b",
        page_text,
        re.IGNORECASE,
    )
    fasting = fasting_m.group(0) if fasting_m else "⚠️ Fasting rule not found"

    # Major upcoming feasts (within-page mention is enough to note)
    upcoming = ""
    feast_m = re.search(
        r"\b(Great Lent|Holy Week|Pascha|Bright Week|Christmas|Theophany|"
        r"Transfiguration|Dormition|Nativity of the Theotokos|Annunciation)\b",
        page_text,
        re.IGNORECASE,
    )
    if feast_m:
        upcoming = f"Upcoming: {feast_m.group(0)}"

    return {"day": day, "fasting": fasting, "upcoming": upcoming}


# ── Weather ───────────────────────────────────────────────────────────────────

def get_weather() -> str:
    """
    Fetch current conditions and today's forecast from Open-Meteo.
    No API key required.
    """
    url = (
        f"https://api.open-meteo.com/v1/forecast"
        f"?latitude={WEATHER_LAT}&longitude={WEATHER_LON}"
        f"&current=temperature_2m,weather_code,wind_speed_10m"
        f"&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
        f"&temperature_unit=fahrenheit&wind_speed_unit=mph"
        f"&timezone=America%2FNew_York&forecast_days=1"
    )
    try:
        r = requests.get(url, timeout=15)
        r.raise_for_status()
        data = r.json()

        cur    = data["current"]
        day    = data["daily"]
        temp   = round(cur["temperature_2m"])
        wind   = round(cur["wind_speed_10m"])
        cond   = WEATHER_CODES.get(cur["weather_code"], f"Code {cur['weather_code']}")
        hi     = round(day["temperature_2m_max"][0])
        lo     = round(day["temperature_2m_min"][0])
        precip = day["precipitation_probability_max"][0]

        return (
            f"Now: {temp}°F, {cond}, wind {wind} mph\n"
            f"High {hi}°F / Low {lo}°F — {precip}% chance of precipitation"
        )
    except Exception as e:
        print(f"    [weather] Error: {e}")
        return "⚠️ Weather unavailable"


# ── Local events ──────────────────────────────────────────────────────────────

def get_local_events() -> str:
    """
    Search Brave for Spartanburg SC events this week.
    Returns 2–3 bullet points, or "No events scheduled" on failure.
    """
    try:
        r = requests.get(
            "https://api.search.brave.com/res/web/search",
            headers={
                "Accept":           "application/json",
                "Accept-Encoding":  "gzip",
                "X-Subscription-Token": BRAVE_SEARCH_KEY,
            },
            params={
                "q":        "Spartanburg SC events this week",
                "count":    5,
                "country":  "us",
                "freshness": "pw",
            },
            timeout=15,
        )
        r.raise_for_status()
        results = r.json().get("web", {}).get("results", [])

        if not results:
            return "No events scheduled"

        lines: list[str] = []
        for item in results[:3]:
            title = item.get("title", "").split(" - ")[0].strip()
            desc  = item.get("description", "").split(".")[0].strip()
            if title:
                entry = f"• {title}"
                if desc and desc.lower() != title.lower():
                    entry += f" — {desc}"
                lines.append(entry)

        return "\n".join(lines) if lines else "No events scheduled"

    except Exception as e:
        print(f"    [events] Error: {e}")
        return "No events scheduled"


# ── Experimental section ──────────────────────────────────────────────────────

def _find_anthropic_key() -> str:
    """
    Look for the Anthropic API key in order:
      1. ANTHROPIC_API_KEY environment variable
      2. ~/.openclaw/agents/summarize/agent/auth-profiles.json
      3. ~/.openclaw/agents/main/agent/auth-profiles.json
    """
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if key:
        return key

    candidates = [
        os.path.expanduser("~/.openclaw/agents/summarize/agent/auth-profiles.json"),
        os.path.expanduser("~/.openclaw/agents/main/agent/auth-profiles.json"),
    ]
    for path in candidates:
        try:
            with open(path) as f:
                profiles = json.load(f)
            for profile in profiles.values():
                k = profile.get("apiKey", "")
                if k:
                    return k
        except Exception:
            continue

    return ""


def get_experimental(liturgical_day: str) -> str:
    """
    Generate a 2–3 sentence experimental item via Anthropic Haiku.

    Rotates between: WWII naval history, patristic quote, liturgical meditation.
    If the API key isn't available, returns a static fallback message.
    """
    api_key = _find_anthropic_key()
    if not api_key:
        return (
            "⚠️ Set ANTHROPIC_API_KEY in your environment to enable this section. "
            "Add it to ~/.profile in WSL: export ANTHROPIC_API_KEY=sk-ant-..."
        )

    try:
        import anthropic

        client = anthropic.Anthropic(api_key=api_key)
        msg = client.messages.create(
            model="claude-haiku-4-5",
            max_tokens=120,
            messages=[{
                "role": "user",
                "content": (
                    f"Today's liturgical observance: {liturgical_day}.\n\n"
                    "Write exactly 2–3 sentences on ONE of these topics — choose the best fit:\n"
                    "  A) A specific WWII naval history fact or incident\n"
                    "  B) A patristic quote with brief context (author + work)\n"
                    "  C) A brief meditation on today's liturgical observance\n\n"
                    "Rules: Be substantive. No fluff. No opening phrases like "
                    "'Here is' or 'Today we reflect on'. Start directly with the content."
                ),
            }],
        )
        return msg.content[0].text.strip()

    except Exception as e:
        print(f"    [experimental] Error: {e}")
        return "⚠️ Experimental section unavailable."


# ── Main ──────────────────────────────────────────────────────────────────────

def run() -> None:
    dt       = today_et()
    date_str = fmt_date(dt)
    print(f"[morning_digest] {date_str}")

    print("  Getting liturgical info...")
    lit = get_liturgical_info()

    print("  Getting weather...")
    weather = get_weather()

    print("  Getting local events...")
    events = get_local_events()

    print("  Getting experimental item...")
    experimental = get_experimental(lit.get("day", ""))

    # ── Liturgical section ───────────────────────────────────────────────────
    lit_lines = [f"⛪ LITURGICAL DAY", lit["day"], f"Fasting: {lit['fasting']}"]
    if lit.get("upcoming"):
        lit_lines.append(lit["upcoming"])
    lit_section = "\n".join(lit_lines)

    # ── Compile full digest ───────────────────────────────────────────────────
    digest = "\n\n".join([
        f"✝️ {date_str}",
        lit_section,
        f"🌤️ WEATHER\n{weather}",
        f"🎭 LOCAL EVENTS\n{events}",
        f"🧪 EXPERIMENTAL\n{experimental}",
    ])

    print(f"  Sending digest ({len(digest)} chars)...")
    tg_send(DIGEST_CHANNEL, digest)
    print("[morning_digest] Done.")


if __name__ == "__main__":
    run()
