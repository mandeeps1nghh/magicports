"""
MagicPort Ship Agents Scraper — with Branch Contacts
======================================================
Scrapes all 2,458 ship agents from https://magicport.ai/ship-agents
For each agent, visits their detail page and extracts:
  - Branch name(s)
  - Phone number(s)
  - Email address(es)  ← Cloudflare-protected, decoded automatically
  - Branch address(es)

Output: magicport_ship_agents.csv  +  magicport_ship_agents.json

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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

BASE_URL   = "https://magicport.ai"
LIST_URL   = "https://magicport.ai/ship-agents"
HEADERS    = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
DELAY        = 1.0   # seconds between requests
OUTPUT_CSV   = "magicport_ship_agents.csv"
OUTPUT_JSON  = "magicport_ship_agents.json"


# ---------------------------------------------------------------------------
# Cloudflare email decoder
# Cloudflare replaces mailto: links with /cdn-cgi/l/email-protection#<hex>
# The encoding: first byte is the XOR key; remaining bytes XOR with key = email chars
# ---------------------------------------------------------------------------

def decode_cf_email(encoded: str) -> str:
    """Decode a Cloudflare-protected email address."""
    try:
        r = int(encoded[:2], 16)
        email = "".join(
            chr(int(encoded[i:i+2], 16) ^ r)
            for i in range(2, len(encoded), 2)
        )
        return email
    except Exception:
        return ""


def extract_emails_from_soup(soup: BeautifulSoup) -> list[str]:
    """
    Find all Cloudflare-protected email links and decode them.
    Also catch any plain mailto: links.
    """
    emails = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "/cdn-cgi/l/email-protection#" in href:
            encoded = href.split("#")[-1]
            email = decode_cf_email(encoded)
            if email and email not in emails:
                emails.append(email)
        elif href.startswith("mailto:"):
            email = href[7:].strip()
            if email and email not in emails:
                emails.append(email)
    # Also check data-cfemail attributes (alternative CF encoding location)
    for tag in soup.find_all(attrs={"data-cfemail": True}):
        encoded = tag["data-cfemail"]
        email = decode_cf_email(encoded)
        if email and email not in emails:
            emails.append(email)
    return emails


# ---------------------------------------------------------------------------
# HTTP helper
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


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------

def get_total_pages(soup: BeautifulSoup) -> int:
    max_page = 1
    for a in soup.find_all("a", href=True):
        m = re.search(r"[?&]page=(\d+)", a["href"])
        if m:
            max_page = max(max_page, int(m.group(1)))
    return max_page


# ---------------------------------------------------------------------------
# Listing page — collect agent names + profile URLs
# ---------------------------------------------------------------------------

def parse_listing_page(soup: BeautifulSoup) -> list[dict]:
    agents = []
    view_links = soup.find_all(
        "a", string=lambda s: s and "View Ship Agent" in s
    )
    for view_link in view_links:
        href = view_link.get("href", "")
        if not href:
            continue
        profile_url = href if href.startswith("http") else BASE_URL + href

        parts = href.strip("/").split("/")
        country = parts[-2].replace("-", " ").title() if len(parts) >= 3 else ""

        # Walk up to find card container with h3
        card = view_link
        for _ in range(8):
            parent = card.find_parent()
            if parent is None:
                break
            if parent.find("h3"):
                card = parent
                break
            card = parent

        h3 = card.find("h3")
        name = h3.get_text(strip=True) if h3 else ""

        services = ""
        for tag in card.find_all(string=lambda t: t and "Services provided:" in t):
            services = tag.replace("Services provided:", "").strip()
            services = re.sub(r"\s*\.\.\.$", "", services).strip()
            break

        ports_count = branches_count = ""
        for el in card.find_all(["li", "span", "div", "p"]):
            text = el.get_text(strip=True)
            if re.match(r"^\d+\s+port", text, re.I) and not ports_count:
                ports_count = text
            elif re.match(r"^\d+\s+branch", text, re.I) and not branches_count:
                branches_count = text

        certs = []
        for tag in card.find_all(string=lambda t: t and re.match(r"ISO\s*\d+", t.strip())):
            c = tag.strip()
            if c and c not in certs:
                certs.append(c)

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
# Detail page — extract branches with phone / email / address
# ---------------------------------------------------------------------------

def parse_detail_page(soup: BeautifulSoup) -> dict:
    """
    The Branches section looks like:

      <h3>Branches</h3>
      <h4>Bogota</h4>          ← branch name
      <a href="tel:+57...">+57...</a>
      <a href="/cdn-cgi/l/email-protection#...">...</a>
      <text node>  manga. 25th st. ...  </text>

    We also grab the description from the About section.
    """
    result = {
        "description":  "",
        "branches":     [],   # list of dicts per branch
    }

    # ---- Description (About section) ----
    about_h3 = soup.find("h3", string=lambda s: s and "About" in s)
    if about_h3:
        about_p = about_h3.find_next_sibling("p") or about_h3.find_next("p")
        if about_p:
            result["description"] = about_p.get_text(strip=True)

    # ---- Branches section ----
    branches_h3 = soup.find("h3", string=lambda s: s and "Branches" in s)
    if not branches_h3:
        # Try fallback heading patterns
        for tag in soup.find_all(["h3", "h2"]):
            if "branch" in tag.get_text(strip=True).lower():
                branches_h3 = tag
                break

    if not branches_h3:
        return result

    # Everything between Branches heading and the next major section
    # Walk siblings until we hit the next h3 (Contacts / Reviews / etc.)
    branches_container = branches_h3.find_next_sibling()
    current_branch = None

    # Collect all relevant sibling elements
    sibling = branches_h3.find_next_sibling()
    while sibling:
        tag_name = sibling.name if sibling.name else ""

        # Stop at next major section heading
        if tag_name in ("h3", "h2") and sibling != branches_h3:
            break

        text = sibling.get_text(separator=" ", strip=True)

        # Branch name: h4 or h5 heading
        if tag_name in ("h4", "h5"):
            current_branch = {
                "branch_name": sibling.get_text(strip=True),
                "phones":      [],
                "emails":      [],
                "address":     "",
            }
            result["branches"].append(current_branch)

        elif current_branch is not None:
            # Phone links
            for a in sibling.find_all("a", href=lambda h: h and h.startswith("tel:")):
                phone = a.get_text(strip=True)
                if phone and phone not in current_branch["phones"]:
                    current_branch["phones"].append(phone)

            # Email links (Cloudflare-protected or plain mailto)
            for a in sibling.find_all("a", href=True):
                href = a["href"]
                if "/cdn-cgi/l/email-protection#" in href:
                    email = decode_cf_email(href.split("#")[-1])
                    if email and email not in current_branch["emails"]:
                        current_branch["emails"].append(email)
                elif href.startswith("mailto:"):
                    email = href[7:].strip()
                    if email and email not in current_branch["emails"]:
                        current_branch["emails"].append(email)

            # data-cfemail attributes
            for tag in sibling.find_all(attrs={"data-cfemail": True}):
                email = decode_cf_email(tag["data-cfemail"])
                if email and email not in current_branch["emails"]:
                    current_branch["emails"].append(email)

            # Address: plain text nodes that aren't phone/email links
            # Look for <li> items or direct text nodes that look like addresses
            for li in sibling.find_all("li"):
                li_text = li.get_text(strip=True)
                # Skip if it's a phone or email
                if li_text.startswith("+") or "@" in li_text or li_text.startswith("tel"):
                    continue
                if li_text and not current_branch["address"]:
                    current_branch["address"] = li_text

            # Also try direct text node (non-link text in the sibling)
            if not current_branch["address"] and tag_name not in ("h4", "h5"):
                # Strip out all link text, keep the rest
                raw = sibling.get_text(separator="|", strip=True)
                for a in sibling.find_all("a"):
                    raw = raw.replace(a.get_text(strip=True), "")
                addr_candidate = raw.replace("|", " ").strip()
                addr_candidate = re.sub(r"\s{2,}", " ", addr_candidate)
                if addr_candidate and len(addr_candidate) > 5 and not current_branch["address"]:
                    current_branch["address"] = addr_candidate

        sibling = sibling.find_next_sibling()

    return result


# ---------------------------------------------------------------------------
# Flatten branches into CSV-friendly columns
# ---------------------------------------------------------------------------

def flatten_agent(base: dict, detail: dict) -> dict:
    """
    Produce a flat dict per agent.
    Multiple branches are joined with ' | ' so they fit in a single CSV row.
    A separate JSON keeps the full nested structure.
    """
    branches = detail.get("branches", [])

    all_phones  = []
    all_emails  = []
    all_addrs   = []
    branch_names = []

    for b in branches:
        if b.get("branch_name"):
            branch_names.append(b["branch_name"])
        all_phones.extend(b.get("phones", []))
        all_emails.extend(b.get("emails", []))
        if b.get("address"):
            all_addrs.append(b["address"])

    flat = {**base}
    flat["description"]    = detail.get("description", "")
    flat["branch_names"]   = " | ".join(branch_names)
    flat["phones"]         = " | ".join(all_phones)
    flat["emails"]         = " | ".join(all_emails)
    flat["addresses"]      = " | ".join(all_addrs)
    flat["branches_raw"]   = branches   # kept for JSON only
    return flat


# ---------------------------------------------------------------------------
# Main scrape loop
# ---------------------------------------------------------------------------

def scrape_all() -> list[dict]:
    log.info("Fetching page 1 to determine total pages...")
    soup1 = get_page(LIST_URL)
    if not soup1:
        raise RuntimeError("Could not fetch the first listing page.")

    total_pages = get_total_pages(soup1)
    log.info(f"Total pages: {total_pages}  (~{total_pages * 10} agents)")

    # Step 1: collect all agent stubs from listing pages
    stubs: list[dict] = []
    stubs.extend(parse_listing_page(soup1))
    log.info(f"Page 1/{total_pages}: {len(stubs)} agents so far")

    for page in range(2, total_pages + 1):
        time.sleep(DELAY)
        soup = get_page(f"{LIST_URL}?page={page}")
        if not soup:
            log.warning(f"Skipping page {page}")
            continue
        new = parse_listing_page(soup)
        stubs.extend(new)
        log.info(f"Page {page}/{total_pages}: +{len(new)} agents  (total: {len(stubs)})")

    log.info(f"\nListing pages done. Now fetching {len(stubs)} detail pages...\n")

    # Step 2: visit each agent's profile page for branch contacts
    all_agents = []
    for i, stub in enumerate(stubs, 1):
        time.sleep(DELAY)
        detail_soup = get_page(stub["profile_url"])
        if detail_soup:
            detail = parse_detail_page(detail_soup)
        else:
            detail = {"description": "", "branches": []}

        flat = flatten_agent(stub, detail)
        all_agents.append(flat)

        if i % 50 == 0 or i == len(stubs):
            log.info(f"  Detail pages: {i}/{len(stubs)}")

    return all_agents


# ---------------------------------------------------------------------------
# Save
# ---------------------------------------------------------------------------

CSV_FIELDS = [
    "name", "country", "profile_url",
    "services", "ports_count", "branches_count", "certifications",
    "served_ports_sample", "description",
    "branch_names", "phones", "emails", "addresses",
]

def save(agents: list[dict]):
    if not agents:
        log.warning("No agents found.")
        return

    # CSV — flat columns
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(agents)
    log.info(f"CSV saved -> {OUTPUT_CSV}  ({len(agents)} rows)")

    # JSON — full nested structure (includes branches_raw)
    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(agents, f, ensure_ascii=False, indent=2)
    log.info(f"JSON saved -> {OUTPUT_JSON}")


if __name__ == "__main__":
    agents = scrape_all()
    save(agents)
    log.info(f"✅ Done! Scraped {len(agents)} ship agents with contact details.")
