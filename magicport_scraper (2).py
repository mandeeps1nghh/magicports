"""
MagicPort Ship Agents Scraper — FINAL
======================================
Correctly parses the branch structure:

  <h3>Branches</h3>
  <div class="box__content">          ← ONE sibling div holds ALL branches
    <div class="slider">
      <div>                           ← one card per branch
        <h3>Head Office</h3>
        <ul>
          <li><span><a href="tel:+962...">+962...</a></span></li>
          <li><span><a href="/cdn-cgi/l/email-protection#...">...</a></span></li>
          <li><span>Address text</span></li>
        </ul>
      </div>
      ...more branch divs...
    </div>
  </div>

INCREMENTAL: saves every 10 agents to magicport_progress.json
             → safe to stop and restart, already-done agents are skipped

TEST MODE: set TEST_MODE = True to scrape first 5 agents and print contacts

Requirements:  pip install requests beautifulsoup4
Usage:         python magicport_scraper.py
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

# ── CONFIG ──────────────────────────────────────────────────────────────────
BASE_URL       = "https://magicport.ai"
LIST_URL       = "https://magicport.ai/ship-agents"
HEADERS        = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
DELAY          = 1.2
OUTPUT_CSV     = "magicport_ship_agents.csv"
OUTPUT_JSON    = "magicport_ship_agents.json"
PROGRESS_FILE  = "magicport_progress.json"
SAVE_EVERY     = 10
TEST_MODE      = False   # ← set True to test on 5 agents first


# ── CLOUDFLARE EMAIL DECODER ─────────────────────────────────────────────────
def cf_decode(encoded: str) -> str:
    try:
        key = int(encoded[:2], 16)
        return "".join(chr(int(encoded[i:i+2], 16) ^ key) for i in range(2, len(encoded), 2))
    except Exception:
        return ""


# ── HTTP ─────────────────────────────────────────────────────────────────────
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


# ── PAGINATION ───────────────────────────────────────────────────────────────
def get_total_pages(soup: BeautifulSoup) -> int:
    max_page = 1
    for a in soup.find_all("a", href=True):
        m = re.search(r"[?&]page=(\d+)", a["href"])
        if m:
            max_page = max(max_page, int(m.group(1)))
    return max_page


# ── LISTING PAGE → stub list ─────────────────────────────────────────────────
def parse_listing(soup: BeautifulSoup) -> list[dict]:
    agents = []
    for view_link in soup.find_all("a", string=lambda s: s and "View Ship Agent" in s):
        href = view_link.get("href", "")
        if not href:
            continue
        profile_url = href if href.startswith("http") else BASE_URL + href
        parts = href.strip("/").split("/")
        country = parts[-2].replace("-", " ").title() if len(parts) >= 3 else ""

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


# ── DETAIL PAGE → branches with contacts ─────────────────────────────────────
#
# CONFIRMED DOM STRUCTURE (from debug output):
#
#   <h3 class="...box__title...">
#     <span class="box__title-label">Branches</span>
#   </h3>
#   <div class="box__content">          ← direct next sibling
#     <div class="slider-wrapper">
#       <div class="slider">
#         <div>                         ← one card per branch
#           <h3>Head Office</h3>
#           <ul>
#             <li><span><a href="tel:+962...">phone</a></span></li>
#             <li><span><a href="/cdn-cgi/...#hex">email</a></span></li>
#             <li><span>Address text here</span></li>
#           </ul>
#         </div>
#         ...
#       </div>
#     </div>
#   </div>
#
def parse_detail(soup: BeautifulSoup) -> list[dict]:
    branches = []

    # Find the Branches h3 — its label span contains "Branches"
    branches_h3 = None
    for h3 in soup.find_all("h3"):
        label = h3.find("span", class_="box__title-label")
        if label and label.get_text(strip=True).lower() == "branches":
            branches_h3 = h3
            break
        # fallback: plain h3 with text "Branches"
        if h3.get_text(strip=True) == "Branches":
            branches_h3 = h3
            break

    if branches_h3 is None:
        return branches

    # The next sibling is the box__content div holding all branch cards
    box_content = branches_h3.find_next_sibling("div")
    if box_content is None:
        return branches

    # Each branch card has an h3 (branch name) + ul (contacts)
    # They can be at any nesting depth inside box_content — use find_all
    # Strategy: find all h3 tags inside box_content → each is a branch name
    # Then find the ul immediately following that h3 (its next sibling)

    branch_h3s = box_content.find_all("h3")
    for bh3 in branch_h3s:
        branch_name = bh3.get_text(strip=True)
        if not branch_name:
            continue

        phone   = ""
        email   = ""
        address = ""

        # Find the <ul> that is the next sibling of this branch h3
        ul = bh3.find_next_sibling("ul")
        if ul is None:
            # Sometimes the ul is a cousin — look in parent
            parent = bh3.find_parent()
            if parent:
                ul = parent.find("ul")

        if ul:
            for li in ul.find_all("li"):
                # ── Phone: <a href="tel:..."> inside a <span> inside <li> ──
                tel_a = li.find("a", href=lambda h: h and h.startswith("tel:"))
                if tel_a and not phone:
                    phone = tel_a.get_text(strip=True)
                    continue

                # ── Email: Cloudflare-encoded <a href="/cdn-cgi/..."> ──
                cf_a = li.find("a", href=lambda h: h and "/cdn-cgi/l/email-protection#" in h)
                if cf_a and not email:
                    enc = cf_a["href"].split("#")[-1]
                    email = cf_decode(enc)
                    continue

                # ── Email: data-cfemail attribute ──
                cf_span = li.find(attrs={"data-cfemail": True})
                if cf_span and not email:
                    email = cf_decode(cf_span["data-cfemail"])
                    continue

                # ── Email: plain mailto ──
                mailto_a = li.find("a", href=lambda h: h and h.startswith("mailto:"))
                if mailto_a and not email:
                    email = mailto_a["href"][7:].strip()
                    continue

                # ── Address: everything else ──
                li_text = li.get_text(strip=True)
                if li_text and not address:
                    # skip if it looks like a phone number only
                    if not re.match(r"^[\+\d\s\(\)\-,]+$", li_text):
                        address = li_text

        branches.append({
            "branch_name": branch_name,
            "phone":       phone,
            "email":       email,
            "address":     address,
        })

    return branches


# ── PROGRESS ─────────────────────────────────────────────────────────────────
def load_progress() -> dict:
    if os.path.exists(PROGRESS_FILE):
        try:
            with open(PROGRESS_FILE, encoding="utf-8") as f:
                records = json.load(f)
            log.info(f"Resuming: {len(records)} agents already done.")
            return {r["profile_url"]: r for r in records}
        except Exception as e:
            log.warning(f"Could not load progress: {e}")
    return {}


def save_progress(done: dict):
    with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
        json.dump(list(done.values()), f, ensure_ascii=False, indent=2)


CSV_FIELDS = [
    "name", "country", "profile_url",
    "services", "ports_count", "branches_count", "certifications",
    "branch_name", "phone", "email", "address",
]

def flush_outputs(done: dict):
    records = list(done.values())
    if not records:
        return

    rows = []
    for rec in records:
        bs = rec.get("branches", [])
        if bs:
            for b in bs:
                row = {k: rec.get(k, "") for k in CSV_FIELDS}
                row.update(b)
                rows.append(row)
        else:
            rows.append({k: rec.get(k, "") for k in CSV_FIELDS})

    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)

    log.info(f"  Saved {len(records)} agents / {len(rows)} rows → {OUTPUT_CSV}")


# ── MAIN ─────────────────────────────────────────────────────────────────────
def main():
    log.info("Fetching page 1...")
    soup1 = get_soup(LIST_URL)
    if not soup1:
        raise RuntimeError("Cannot reach listing page.")

    total_pages = get_total_pages(soup1)
    log.info(f"Total pages: {total_pages}")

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
            log.info(f"Page {page}/{total_pages}: +{len(new)}  (total: {len(stubs)})")
    else:
        stubs = stubs[:5]
        log.info(f"TEST MODE: {len(stubs)} agents only")

    done = load_progress()
    todo = [s for s in stubs if s["profile_url"] not in done]
    log.info(f"{len(done)} already done, {len(todo)} to go.\n")

    for i, stub in enumerate(todo, 1):
        time.sleep(DELAY)
        log.info(f"[{i}/{len(todo)}] {stub['name']} ({stub['country']})")

        detail_soup = get_soup(stub["profile_url"])
        branches = parse_detail(detail_soup) if detail_soup else []

        record = {**stub, "branches": branches}
        done[stub["profile_url"]] = record

        if TEST_MODE:
            log.info(f"  → {len(branches)} branch(es) found")
            for b in branches:
                log.info(f"     Branch : {b['branch_name']}")
                log.info(f"     Phone  : {b['phone']}")
                log.info(f"     Email  : {b['email']}")
                log.info(f"     Address: {b['address']}")

        if i % SAVE_EVERY == 0:
            save_progress(done)
            flush_outputs(done)

    save_progress(done)
    flush_outputs(done)
    log.info(f"\n✅ Done! {len(done)} agents scraped → {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
