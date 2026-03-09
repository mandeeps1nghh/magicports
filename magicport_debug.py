"""
Run this first to see exactly what Python/BeautifulSoup sees on the page.
It will print all tags between ### Branches and ### Ports Served.
"""
import requests
from bs4 import BeautifulSoup, Tag, NavigableString

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

url = "https://magicport.ai/ship-agents/jordan/7seas-group"
r = requests.get(url, headers=HEADERS, timeout=20)
soup = BeautifulSoup(r.text, "html.parser")

print("=== ALL H3 tags on page ===")
for i, h in enumerate(soup.find_all("h3")):
    print(f"  h3[{i}]: '{h.get_text(strip=True)}'  id={h.get('id','')}")

print("\n=== Raw HTML around 'Branches' ===")
for h in soup.find_all("h3"):
    if "branches" in h.get_text(strip=True).lower() and h.get('id','') != '':
        print("FOUND with id:", h)
        break
    if h.get_text(strip=True) == "Branches":
        print("FOUND exact match:", h)
        # Print next 20 siblings
        sib = h.find_next_sibling()
        for _ in range(30):
            if sib is None: break
            print(f"  SIBLING tag={sib.name!r} text={sib.get_text(strip=True)[:80]!r}")
            print(f"    HTML: {str(sib)[:200]}")
            sib = sib.find_next_sibling()
        break

print("\n=== All tel: links ===")
for a in soup.find_all("a", href=lambda h: h and h.startswith("tel:")):
    print(f"  {a['href']}  text={a.get_text(strip=True)}")
    print(f"  parent tag: {a.parent.name}, parent text: {a.parent.get_text(strip=True)[:100]!r}")
    print(f"  grandparent: {a.parent.parent.name if a.parent.parent else 'none'}")

print("\n=== All CF email links ===")
for a in soup.find_all("a", href=lambda h: h and "/cdn-cgi/" in h):
    print(f"  href={a['href'][:60]}")
    print(f"  parent: {a.parent.name}, gp: {a.parent.parent.name if a.parent.parent else 'none'}")
