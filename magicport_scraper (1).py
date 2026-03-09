"""
MagicPort Ship Agents Scraper
==============================================
Scrapes all agents from https://magicport.ai/ship-agents
Extracts branch name, phone, email (CF-decoded), address from each detail page.

INCREMENTAL: saves progress every 10 agents → safe to stop/restart.
Already-scraped agents are skipped on restart.

TEST MODE: set TEST_MODE = True to scrape only the first 5 agents and print results.

Requirements:
    pip install requests beautifulsoup4

Usage:
    python magicport_scraper.py
"""

import requests
from bs4 import BeautifulSoup, Tag
import csv
import json
import time
import re
import os
import logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

# ─────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────
BASE_URL     = "https://magicport.ai"
LIST_URL     = "https://magicport.ai/ship-agents"
HEADERS      = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
DELAY        = 1.2          # seconds between requests
OUTPUT_CSV   = "magicport_ship_agents.csv"
OUTPUT_JSON  = "magicport_ship_agents.json"
PROGRESS_FILE = "magicport_progress.json"  # tracks already-scraped URLs
SAVE_EVERY   = 10           # flush to disk every N agents
TEST_MODE    = True        # True = only scrape first 5 agents, print output


# ─────────────────────────────────────────────
# CLOUDFLARE EMAIL DECODER
# ─────────────────────────────────────────────
def cf_decode(encoded: str) -> str:
    """Decode a Cloudflare-obfuscated email from its hex string."""
    try:
        key = int(encoded[:2], 16)
        return "".join(chr(int(encoded[i:i+2], 16) ^ key) for i in range(2, len(encoded), 2))
    except Exception:
        return ""


# ─────────────────────────────────────────────
# HTTP
# ─────────────────────────────────────────────
def get_soup(url: str, retries: int = 3) -> BeautifulSoup | None:
    for attempt in range(1, retries + 1):
        try:
            r = requests.get(url, headers=HEADERS, timeout=20)
            r.raise_for_status()
            return BeautifulSoup(r.text, "html.parser")
        except requests.RequestException as e:
            log.warning(f"  Attempt {attempt}/{retries} failed: {e}")
            if attempt < retries:
                time.sleep(3 * attempt)
    return None


# ─────────────────────────────────────────────
# PAGINATION
# ─────────────────────────────────────────────
def get_total_pages(soup: BeautifulSoup) -> int:
    max_page = 1
    for a in soup.find_all("a", href=True):
        m = re.search(r"[?&]page=(\d+)", a["href"])
        if m:
            max_page = max(max_page, int(m.group(1)))
    return max_page


# ─────────────────────────────────────────────
# LISTING PAGE  →  collect agent stub list
# ─────────────────────────────────────────────
def parse_listing(soup: BeautifulSoup) -> list[dict]:
    agents = []
    for view_link in soup.find_all("a", string=lambda s: s and "View Ship Agent" in s):
        href = view_link.get("href", "")
        if not href:
            continue
        profile_url = href if href.startswith("http") else BASE_URL + href
        parts = href.strip("/").split("/")
        country = parts[-2].replace("-", " ").title() if len(parts) >= 3 else ""

        # Find card container (has an h3 with agent name)
        card = view_link
        for _ in range(8):
            p = card.find_parent()
            if p is None:
                break
            if p.find("h3"):
                card = p
                break
            card = p

        h3 = card.find("h3")
        name = h3.get_text(strip=True) if h3 else ""

        services = ""
        for t in card.find_all(string=lambda s: s and "Services provided:" in s):
            services = re.sub(r"\s*\.\.\.$", "", t.replace("Services provided:", "")).strip()
            break

        ports_count = branches_count = ""
        for el in card.find_all(["li", "span", "div", "p"]):
            txt = el.get_text(strip=True)
            if re.match(r"^\d+\s+port", txt, re.I) and not ports_count:
                ports_count = txt
            elif re.match(r"^\d+\s+branch", txt, re.I) and not branches_count:
                branches_count = txt

        certs = []
        for t in card.find_all(string=lambda s: s and re.match(r"ISO\s*\d+", s.strip())):
            c = t.strip()
            if c and c not in certs:
                certs.append(c)

        agents.append({
            "name": name,
            "country": country,
            "profile_url": profile_url,
            "services": services,
            "ports_count": ports_count,
            "branches_count": branches_count,
            "certifications": ", ".join(certs),
        })
    return agents


# ─────────────────────────────────────────────
# DETAIL PAGE  →  extract branches
#
# HTML structure (from live pages):
#
#   <h3 id="branches">Branches</h3>      ← section heading
#   <h3>Head Office</h3>                 ← branch name (also h3!)
#   <ul>
#     <li><a href="tel:+45...">+45 47 97 16 33</a></li>
#     <li><a href="/cdn-cgi/l/email-protection#...">...</a></li>
#     <li>Ferry Road 6, 3390 Hundested, Denmark</li>
#   </ul>
#   <h3>Second Branch</h3>               ← next branch (if any)
#   <ul>...</ul>
#   <h3>Certificates</h3>                ← end of branches section
#
# ─────────────────────────────────────────────
def parse_detail(soup: BeautifulSoup) -> list[dict]:
    """
    Returns a list of branch dicts:
      { branch_name, phone, email, address }
    One dict per branch found on the page.
    """
    branches = []

    # ── Find the "Branches" section anchor ──
    # It can be <h3 id="branches"> or <h3>Branches</h3>
    branches_heading = None
    for tag in soup.find_all(["h3", "h2"]):
        txt = tag.get_text(strip=True).lower()
        if txt == "branches":
            branches_heading = tag
            break

    if branches_heading is None:
        return branches

    # ── Walk siblings after the Branches heading ──
    # Each branch starts with an <h3> (branch name) followed by a <ul> with <li> items.
    # We stop when we hit a heading that is NOT a branch name
    # (Certificates, Ports Served, Membership, Contacts, Reviews, FAQ…)
    STOP_HEADINGS = {
        "certificates", "ports served", "membership", "contacts",
        "reviews", "faq", "similar ship agents", "share", "report",
        "year's experience", "port served", "services", "about",
    }

    current_branch = None
    sibling = branches_heading.find_next_sibling()

    while sibling is not None:
        if not isinstance(sibling, Tag):
            sibling = sibling.find_next_sibling()
            continue

        tag_name = sibling.name
        text = sibling.get_text(strip=True)
        text_lower = text.lower()

        # ── Stop condition: hit a known non-branch section heading ──
        if tag_name in ("h2", "h3"):
            if text_lower in STOP_HEADINGS:
                break
            # Otherwise treat it as a new branch name
            current_branch = {
                "branch_name": text,
                "phone": "",
                "email": "",
                "address": "",
            }
            branches.append(current_branch)

        elif tag_name == "ul" and current_branch is not None:
            # Each <li> holds phone, email, or address
            for li in sibling.find_all("li"):
                li_text = li.get_text(strip=True)

                # ── Phone ──
                tel_link = li.find("a", href=lambda h: h and h.startswith("tel:"))
                if tel_link:
                    if not current_branch["phone"]:
                        current_branch["phone"] = tel_link.get_text(strip=True)
                    sibling = sibling.find_next_sibling()  # don't double-count
                    # reset to avoid the continue below eating the sibling
                    sibling = sibling  # no-op, just clarity
                    continue

                # ── Email (Cloudflare-encoded) ──
                cf_link = li.find("a", href=lambda h: h and "/cdn-cgi/l/email-protection#" in h)
                if cf_link:
                    enc = cf_link["href"].split("#")[-1]
                    decoded = cf_decode(enc)
                    if decoded and not current_branch["email"]:
                        current_branch["email"] = decoded
                    continue

                # ── Email (data-cfemail attribute) ──
                cf_span = li.find(attrs={"data-cfemail": True})
                if cf_span:
                    decoded = cf_decode(cf_span["data-cfemail"])
                    if decoded and not current_branch["email"]:
                        current_branch["email"] = decoded
                    continue

                # ── Plain mailto: ──
                mailto_link = li.find("a", href=lambda h: h and h.startswith("mailto:"))
                if mailto_link:
                    email = mailto_link["href"][7:].strip()
                    if email and not current_branch["email"]:
                        current_branch["email"] = email
                    continue

                # ── Address (anything else non-empty) ──
                if li_text and not current_branch["address"]:
                    # Skip if it looks like a phone number
                    if not re.match(r"^[\+\d\s\(\)\-]+$", li_text):
                        current_branch["address"] = li_text

        sibling = sibling.find_next_sibling()

    return branches


# ─────────────────────────────────────────────
# PROGRESS  (incremental save/restore)
# ─────────────────────────────────────────────
def load_progress() -> dict:
    """Returns dict of {profile_url: agent_record} already scraped."""
    if os.path.exists(PROGRESS_FILE):
        try:
            with open(PROGRESS_FILE, encoding="utf-8") as f:
                records = json.load(f)
            log.info(f"Resuming: {len(records)} agents already scraped.")
            return {r["profile_url"]: r for r in records}
        except Exception as e:
            log.warning(f"Could not load progress file: {e}")
    return {}


def save_progress(done: dict):
    records = list(done.values())
    with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)


def flush_outputs(done: dict):
    """Write current results to CSV and JSON."""
    records = list(done.values())
    if not records:
        return

    CSV_FIELDS = [
        "name", "country", "profile_url",
        "services", "ports_count", "branches_count", "certifications",
        "branch_name", "phone", "email", "address",
    ]

    # Expand one row per branch (or one row with blanks if no branches)
    rows = []
    for rec in records:
        branches = rec.get("branches", [])
        if branches:
            for b in branches:
                row = {k: rec.get(k, "") for k in CSV_FIELDS if k not in ("branch_name","phone","email","address")}
                row["branch_name"] = b.get("branch_name", "")
                row["phone"]       = b.get("phone", "")
                row["email"]       = b.get("email", "")
                row["address"]     = b.get("address", "")
                rows.append(row)
        else:
            row = {k: rec.get(k, "") for k in CSV_FIELDS}
            rows.append(row)

    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)

    log.info(f"  Flushed {len(records)} agents ({len(rows)} rows) → {OUTPUT_CSV}")


# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────
def main():
    # ── Step 1: collect all stubs from listing pages ──
    log.info("Fetching page 1 to count total pages...")
    soup1 = get_soup(LIST_URL)
    if not soup1:
        raise RuntimeError("Cannot fetch listing page 1.")

    total_pages = get_total_pages(soup1)
    log.info(f"Total listing pages: {total_pages}")

    stubs = parse_listing(soup1)
    log.info(f"Page 1/{total_pages}: {len(stubs)} stubs")

    if not TEST_MODE:
        for page in range(2, total_pages + 1):
            time.sleep(DELAY)
            soup = get_soup(f"{LIST_URL}?page={page}")
            if not soup:
                log.warning(f"Skipping page {page}")
                continue
            new = parse_listing(soup)
            stubs.extend(new)
            log.info(f"Page {page}/{total_pages}: +{len(new)}  (total stubs: {len(stubs)})")
    else:
        stubs = stubs[:5]
        log.info(f"TEST MODE: limiting to {len(stubs)} agents")

    # ── Step 2: load resume progress ──
    done = load_progress()
    todo = [s for s in stubs if s["profile_url"] not in done]
    log.info(f"\n{len(done)} already done, {len(todo)} remaining.\n")

    # ── Step 3: scrape each detail page ──
    for i, stub in enumerate(todo, 1):
        time.sleep(DELAY)
        log.info(f"[{i}/{len(todo)}] {stub['name']} ({stub['country']})  {stub['profile_url']}")

        detail_soup = get_soup(stub["profile_url"])
        if detail_soup:
            branches = parse_detail(detail_soup)
        else:
            branches = []
            log.warning(f"  Could not fetch detail page, skipping contacts.")

        record = {**stub, "branches": branches}
        done[stub["profile_url"]] = record

        # Print results in test mode
        if TEST_MODE:
            log.info(f"  Branches found: {len(branches)}")
            for b in branches:
                log.info(f"    Branch : {b['branch_name']}")
                log.info(f"    Phone  : {b['phone']}")
                log.info(f"    Email  : {b['email']}")
                log.info(f"    Address: {b['address']}")

        # Incremental save every N agents
        if i % SAVE_EVERY == 0:
            save_progress(done)
            flush_outputs(done)

    # ── Final save ──
    save_progress(done)
    flush_outputs(done)
    log.info(f"\n✅ Done! {len(done)} agents scraped → {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
