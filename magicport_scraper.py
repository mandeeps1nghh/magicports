"""
MagicPort Ship Agents Scraper (Fixed)
======================================
Scrapes all ship agent listings from https://magicport.ai/ship-agents
Saves results to magicport_ship_agents.csv and magicport_ship_agents.json

Requirements:
    pip install requests beautifulsoup4

Usage:
    python magicport_scraper.py
"""

import requests
from bs4 import BeautifulSoup
import csv
import json
import time
import re
import logging
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

BASE_URL        = "https://magicport.ai"
LIST_URL        = "https://magicport.ai/ship-agents"
HEADERS         = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
DELAY           = 1.0    # seconds between requests — be polite
FETCH_DETAILS   = False  # Set True to also scrape each agent's profile page
OUTPUT_CSV      = "magicport_ship_agents.csv"
OUTPUT_JSON     = "magicport_ship_agents.json"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def get_page(url: str, retries: int = 3) -> BeautifulSoup | None:
    for attempt in range(1, retries + 1):
        try:
            r = requests.get(url, headers=HEADERS, timeout=20)
            r.raise_for_status()
            return BeautifulSoup(r.text, "html.parser")
        except requests.RequestException as e:
            log.warning(f"Attempt {attempt}/{retries} failed for {url}: {e}")
            if attempt < retries:
                time.sleep(3 * attempt)
    log.error(f"Giving up on {url}")
    return None


def get_total_pages(soup: BeautifulSoup) -> int:
    """
    Pagination links look like:
      <a href="/ship-agents?page=246">246</a>
    Find all href values matching ?page=N and return the max.
    """
    max_page = 1
    for a in soup.find_all("a", href=True):
        m = re.search(r"[?&]page=(\d+)", a["href"])
        if m:
            max_page = max(max_page, int(m.group(1)))
    return max_page


# ---------------------------------------------------------------------------
# Listing page parser
# ---------------------------------------------------------------------------

def parse_listing_page(soup: BeautifulSoup) -> list[dict]:
    """
    Each agent card contains a 'View Ship Agent' link — one per agent.
    We use that as the anchor to find each card, then extract all fields.
    """
    agents = []

    view_links = soup.find_all(
        "a",
        string=lambda s: s and "View Ship Agent" in s
    )

    for view_link in view_links:
        href = view_link.get("href", "")
        if not href:
            continue
        profile_url = href if href.startswith("http") else BASE_URL + href

        # Country from URL pattern: /ship-agents/{country}/{slug}
        parts = href.strip("/").split("/")
        country = parts[-2].replace("-", " ").title() if len(parts) >= 3 else ""

        # Walk up the DOM to find the card container (has an h3 with agent name)
        card = view_link
        for _ in range(8):
            parent = card.find_parent()
            if parent is None:
                break
            if parent.find("h3"):
                card = parent
                break
            card = parent

        # ---- Name ----
        h3 = card.find("h3")
        name = h3.get_text(strip=True) if h3 else ""

        # ---- Services ----
        services = ""
        for tag in card.find_all(string=lambda t: t and "Services provided:" in t):
            services = tag.replace("Services provided:", "").strip()
            services = re.sub(r"\s*\.\.\.$", "", services).strip()
            break

        # ---- Ports count & Branches count ----
        ports_count = ""
        branches_count = ""
        for el in card.find_all(["li", "span", "div", "p"]):
            text = el.get_text(strip=True)
            if re.match(r"^\d+\s+port", text, re.I) and not ports_count:
                ports_count = text
            elif re.match(r"^\d+\s+branch", text, re.I) and not branches_count:
                branches_count = text

        # ---- Certifications (ISO badges) ----
        certs = []
        for tag in card.find_all(string=lambda t: t and re.match(r"ISO\s*\d+", t.strip())):
            c = tag.strip()
            if c and c not in certs:
                certs.append(c)

        # ---- Served ports (links to /ports/...) ----
        served_ports = []
        for port_link in card.find_all("a", href=lambda h: h and "/ports/" in h):
            p = port_link.get_text(strip=True)
            if p and p not in served_ports:
                served_ports.append(p)

        agents.append({
            "name":                name,
            "country":             country,
            "profile_url":         profile_url,
            "services":            services,
            "ports_count":         ports_count,
            "branches_count":      branches_count,
            "certifications":      ", ".join(certs),
            "served_ports_sample": "; ".join(served_ports),
        })

    return agents


# ---------------------------------------------------------------------------
# Optional: detail page scraper
# ---------------------------------------------------------------------------

def fetch_detail_page(url: str) -> dict:
    extra = {"address": "", "phone": "", "email": "", "website": "", "description": ""}
    soup = get_page(url)
    if not soup:
        return extra

    phone_tag = soup.find("a", href=lambda h: h and h.startswith("tel:"))
    if phone_tag:
        extra["phone"] = phone_tag.get_text(strip=True)

    email_tag = soup.find("a", href=lambda h: h and h.startswith("mailto:"))
    if email_tag:
        extra["email"] = email_tag.get_text(strip=True)

    for a in soup.find_all("a", href=True):
        h = a["href"]
        if h.startswith("http") and "magicport.ai" not in h and "linkedin" not in h:
            extra["website"] = h
            break

    meta = soup.find("meta", attrs={"name": "description"})
    if meta:
        extra["description"] = meta.get("content", "").strip()

    return extra


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def scrape_all() -> list[dict]:
    log.info("Fetching page 1 to determine total pages...")
    soup1 = get_page(LIST_URL)
    if not soup1:
        raise RuntimeError("Could not fetch the first listing page.")

    total_pages = get_total_pages(soup1)
    log.info(f"Total pages detected: {total_pages}")

    all_agents: list[dict] = []

    agents = parse_listing_page(soup1)
    all_agents.extend(agents)
    log.info(f"Page 1/{total_pages}: {len(agents)} agents  (running total: {len(all_agents)})")

    for page in range(2, total_pages + 1):
        time.sleep(DELAY)
        url = f"{LIST_URL}?page={page}"
        soup = get_page(url)
        if not soup:
            log.warning(f"Skipping page {page}")
            continue
        agents = parse_listing_page(soup)
        all_agents.extend(agents)
        log.info(f"Page {page}/{total_pages}: {len(agents)} agents  (running total: {len(all_agents)})")

    if FETCH_DETAILS:
        log.info("Fetching individual detail pages (this takes ~45 min for all agents)...")
        for i, agent in enumerate(all_agents, 1):
            time.sleep(DELAY)
            extra = fetch_detail_page(agent["profile_url"])
            agent.update(extra)
            if i % 100 == 0:
                log.info(f"  Detail pages: {i}/{len(all_agents)}")

    return all_agents


def save(agents: list[dict]):
    if not agents:
        log.warning("No agents found — nothing to save.")
        return

    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(agents[0].keys()))
        writer.writeheader()
        writer.writerows(agents)
    log.info(f"CSV saved -> {OUTPUT_CSV}  ({len(agents)} rows)")

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(agents, f, ensure_ascii=False, indent=2)
    log.info(f"JSON saved -> {OUTPUT_JSON}")


if __name__ == "__main__":
    agents = scrape_all()
    save(agents)
    log.info(f"Done! Scraped {len(agents)} ship agents.")
