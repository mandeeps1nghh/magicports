"""
Replicates parse_detail() line by line to find where it silently fails.
"""
import requests
from bs4 import BeautifulSoup

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

def cf_decode(encoded):
    try:
        key = int(encoded[:2], 16)
        return "".join(chr(int(encoded[i:i+2], 16) ^ key) for i in range(2, len(encoded), 2))
    except:
        return ""

url = "https://magicport.ai/ship-agents/jordan/7seas-group"
soup = BeautifulSoup(requests.get(url, headers=HEADERS, timeout=20).text, "html.parser")

# Step 1 - find Branches h3
branches_h3 = None
for h3 in soup.find_all("h3"):
    label = h3.find("span", class_="box__title-label")
    if label and label.get_text(strip=True).lower() == "branches":
        branches_h3 = h3
        break
    if h3.get_text(strip=True) == "Branches":
        branches_h3 = h3
        break
print(f"branches_h3 found: {branches_h3 is not None}")

# Step 2 - box content
box_content = branches_h3.find_next_sibling("div")
print(f"box_content found: {box_content is not None}")

# Step 3 - branch h3s
branch_h3s = box_content.find_all("h3")
print(f"branch h3s: {len(branch_h3s)}")

# Step 4 - loop exactly like parse_detail
for bh3 in branch_h3s[:3]:
    branch_name = bh3.get_text(strip=True)
    print(f"\n--- Branch: {branch_name!r} ---")

    ul = bh3.find_next_sibling("ul")
    print(f"  ul found via find_next_sibling: {ul is not None}")
    if ul is None:
        parent = bh3.find_parent()
        ul = parent.find("ul") if parent else None
        print(f"  ul found via parent.find: {ul is not None}")

    if ul:
        lis = ul.find_all("li")
        print(f"  li count: {len(lis)}")
        for li in lis:
            print(f"  li text: {li.get_text(strip=True)!r}")

            # Test tel lambda
            tel_a = li.find("a", href=lambda h: h and h.startswith("tel:"))
            print(f"    tel_a (lambda): {tel_a}")

            # Test tel without lambda
            for a in li.find_all("a"):
                href = a.get("href", "")
                print(f"    <a> href={href!r}")
                if href.startswith("tel:"):
                    print(f"    -> PHONE: {a.get_text(strip=True)}")
                elif "/cdn-cgi/" in href:
                    enc = href.split("#")[-1]
                    print(f"    -> EMAIL: {cf_decode(enc)}")
