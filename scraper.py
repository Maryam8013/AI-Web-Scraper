from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup

def scrape_page(url):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(url, timeout=60000)
        page.wait_for_timeout(5000)

        html = page.content()
        browser.close()

    soup = BeautifulSoup(html, "html.parser")

    text = soup.get_text(separator=" ", strip=True)

    json_ld_blocks = []
    for tag in soup.find_all("script", type="application/ld+json"):
        content = (tag.string or tag.get_text() or "").strip()
        if content:
            json_ld_blocks.append(content)

    meta_pairs = []
    for tag in soup.find_all("meta"):
        key = tag.get("property") or tag.get("name")
        value = tag.get("content")
        if key and value:
            meta_pairs.append(f"{key}: {value}")

    enrichment = "\n\n".join([
        "JSON-LD:\n" + "\n".join(json_ld_blocks[:5]),
        "META:\n" + "\n".join(meta_pairs[:40]),
    ]).strip()

    combined_text = (text + "\n\n" + enrichment).strip()

    return {
        "html": html,
        "text": combined_text[:20000]  # limit for AI
    }
