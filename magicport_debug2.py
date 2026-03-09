"""
Run this to trace exactly why branches are empty.
It prints every step of the parse_detail logic.
"""
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

url = "https://magicport.ai/ship-agents/jordan/7seas-group"
r = requests.get(url, headers=HEADERS, timeout=20)
soup = BeautifulSoup(r.text, "html.parser")

print("=== STEP 1: Find Branches h3 ===")
branches_h3 = None
for h3 in soup.find_all("h3"):
    label = h3.find("span", class_="box__title-label")
    if label and label.get_text(strip=True).lower() == "branches":
        branches_h3 = h3
        print(f"Found via box__title-label: {str(h3)[:150]}")
        break
    if h3.get_text(strip=True) == "Branches":
        branches_h3 = h3
        print(f"Found via plain text: {str(h3)[:150]}")
        break

if branches_h3 is None:
    print("ERROR: branches_h3 not found!")
    # Try looser search
    for h3 in soup.find_all("h3"):
        if "branch" in h3.get_text(strip=True).lower():
            print(f"  Loose match: '{h3.get_text(strip=True)}'  html={str(h3)[:150]}")
else:
    print(f"\n=== STEP 2: Find next sibling div ===")
    box_content = branches_h3.find_next_sibling("div")
    if box_content is None:
        print("ERROR: no next sibling div!")
        print("All next siblings:")
        sib = branches_h3.find_next_sibling()
        for _ in range(5):
            if sib is None: break
            print(f"  sibling: tag={sib.name!r}  class={sib.get('class',[])}  text={sib.get_text(strip=True)[:80]!r}")
            sib = sib.find_next_sibling()
    else:
        print(f"box_content found: class={box_content.get('class',[])}  text[:100]={box_content.get_text(strip=True)[:100]!r}")

        print(f"\n=== STEP 3: Find branch h3s inside box_content ===")
        branch_h3s = box_content.find_all("h3")
        print(f"  Found {len(branch_h3s)} h3 tags inside box_content")
        for bh3 in branch_h3s[:3]:
            print(f"  h3: '{bh3.get_text(strip=True)}'")
            print(f"       html: {str(bh3)[:200]}")
            ul = bh3.find_next_sibling("ul")
            print(f"       next sibling ul: {str(ul)[:200] if ul else 'NONE'}")
            if ul is None:
                parent = bh3.find_parent()
                print(f"       parent tag: {parent.name if parent else 'none'}  class={parent.get('class',[]) if parent else ''}")
                ul2 = parent.find("ul") if parent else None
                print(f"       ul in parent: {str(ul2)[:200] if ul2 else 'NONE'}")

        print(f"\n=== STEP 4: Direct search for tel/email in box_content ===")
        tel_links = box_content.find_all("a", href=lambda h: h and h.startswith("tel:"))
        print(f"  tel links found: {len(tel_links)}")
        for a in tel_links[:3]:
            print(f"    {a['href']}  parent={a.parent.name}  gp={a.parent.parent.name if a.parent.parent else '?'}  ggp={a.parent.parent.parent.name if a.parent.parent and a.parent.parent.parent else '?'}")

        cf_links = box_content.find_all("a", href=lambda h: h and "/cdn-cgi/" in h)
        print(f"  CF email links found: {len(cf_links)}")
