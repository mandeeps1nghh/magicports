"""
Prints the raw HTML of the first few <li> items inside the first branch ul.
"""
import requests
from bs4 import BeautifulSoup

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

url = "https://magicport.ai/ship-agents/jordan/7seas-group"
soup = BeautifulSoup(requests.get(url, headers=HEADERS, timeout=20).text, "html.parser")

# Get box_content
branches_h3 = next(h3 for h3 in soup.find_all("h3")
                   if h3.get_text(strip=True) == "Branches" or
                   (h3.find("span", class_="box__title-label") and
                    h3.find("span", class_="box__title-label").get_text(strip=True) == "Branches"))
box = branches_h3.find_next_sibling("div")

# First branch h3 + its ul
bh3 = box.find("h3")
ul  = bh3.find_next_sibling("ul")

print(f"Branch name: {bh3.get_text(strip=True)}")
print(f"ul class: {ul.get('class')}")
print()
for i, li in enumerate(ul.find_all("li")):
    print(f"--- li[{i}] ---")
    print(repr(str(li)))
    print(f"  .get_text(): {li.get_text(strip=True)!r}")
    # check every <a> inside
    for a in li.find_all("a"):
        print(f"  <a> href={a.get('href','')!r}  text={a.get_text(strip=True)!r}")
    print()
