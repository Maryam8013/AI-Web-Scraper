"""Generate one rule set per site (from page1 only) and apply it to every page.

Reads data/manifest.csv for the list of successfully-snapshotted pages, groups
them by site_id, and for each site:
  1. Calls the LLM once, on page1's HTML, to generate a field-extraction plan
     (rules_engine.generate_rules). Saves the plan to rules/<site_id>.json.
  2. Applies that plan with BeautifulSoup only (rules_engine.apply_rules) to
     every page of the site, page1 included. No further LLM calls.

Writes results/rules_output.csv (same columns as data/gold.csv) and
results/generation_log.csv (per-site success, timing and token usage).

Run with no arguments: python run_rules.py
"""

import csv
import os

from bs4 import BeautifulSoup
from dotenv import load_dotenv

import rules_engine
from normalize import (
    normalize_availability,
    normalize_currency,
    normalize_image_url,
    normalize_price,
    normalize_text,
)

load_dotenv()

MANIFEST_CSV = "data/manifest.csv"
URLS_CSV = "data/urls.csv"
HTML_DIR = "data/html"
OUTPUT_CSV = "results/rules_output.csv"
LOG_CSV = "results/generation_log.csv"
GOLD_COLUMNS = ["site_id", "page_id", "title", "price", "currency", "availability", "image_url"]


def _load_page_rows():
    if not os.path.exists(MANIFEST_CSV):
        raise SystemExit(f"{MANIFEST_CSV} not found. Run snapshot.py first.")
    with open(MANIFEST_CSV, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r.get("status") == "ok"]

    url_by_key = {}
    if os.path.exists(URLS_CSV):
        with open(URLS_CSV, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                url_by_key[(r["site_id"].strip(), r["page_id"].strip())] = r["url"].strip()

    sites = {}
    for row in rows:
        site_id, page_id = row["site_id"].strip(), row["page_id"].strip()
        url = url_by_key.get((site_id, page_id), row.get("url", ""))
        sites.setdefault(site_id, []).append((page_id, url))
    return sites


def _pick_page1(pages):
    for page_id, url in pages:
        if page_id.lower() == "page1":
            return page_id, url
    return sorted(pages, key=lambda p: p[0])[0]


def _read_html(site_id, page_id):
    path = os.path.join(HTML_DIR, site_id, f"{page_id}.html")
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _page_text(html):
    soup = BeautifulSoup(html, "html.parser")
    return soup.get_text(" ", strip=True)[:20000]


def _normalize_row(site_id, page_id, raw_fields, page_url):
    return {
        "site_id": site_id,
        "page_id": page_id,
        "title": normalize_text(raw_fields.get("title", "")),
        "price": normalize_price(raw_fields.get("price", "")) or "",
        "currency": normalize_currency(raw_fields.get("currency", "")),
        "availability": normalize_availability(raw_fields.get("availability", "")),
        "image_url": normalize_image_url(raw_fields.get("image_url", ""), page_url),
    }


def main():
    sites = _load_page_rows()
    if not sites:
        raise SystemExit("No successfully-snapshotted pages found. Run snapshot.py first.")

    output_rows = []
    log_rows = []

    for site_id, pages in sorted(sites.items()):
        page1_id, page1_url = _pick_page1(pages)
        page1_html = _read_html(site_id, page1_id)
        page1_text = _page_text(page1_html)

        log_entry = {"site_id": site_id, "generated_from": page1_id, "success": False,
                     "elapsed_seconds": "", "prompt_tokens": "", "completion_tokens": "",
                     "total_tokens": "", "error": ""}
        try:
            plan, usage, elapsed = rules_engine.generate_rules(page1_html, page1_text, page1_url)
            rules_engine.save_rules(site_id, plan)
            log_entry.update({
                "success": True,
                "elapsed_seconds": round(elapsed, 2),
                "prompt_tokens": usage["prompt_tokens"],
                "completion_tokens": usage["completion_tokens"],
                "total_tokens": usage["total_tokens"],
            })
            print(f"[{site_id}] rules generated from {page1_id} in {elapsed:.2f}s "
                  f"({usage['total_tokens']} tokens)")
        except Exception as exc:
            log_entry["error"] = str(exc)
            print(f"[{site_id}] rule generation FAILED: {exc}")
            plan = {"entity_type": "record", "fields": []}
        log_rows.append(log_entry)

        for page_id, page_url in sorted(pages, key=lambda p: p[0]):
            html = _read_html(site_id, page_id)
            raw_fields = rules_engine.apply_rules(html, plan)
            output_rows.append(_normalize_row(site_id, page_id, raw_fields, page_url))

    os.makedirs("results", exist_ok=True)
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=GOLD_COLUMNS)
        writer.writeheader()
        writer.writerows(output_rows)

    with open(LOG_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["site_id", "generated_from", "success", "elapsed_seconds",
                                                "prompt_tokens", "completion_tokens", "total_tokens", "error"])
        writer.writeheader()
        writer.writerows(log_rows)

    print(f"\nWrote {len(output_rows)} rows to {OUTPUT_CSV}")
    print(f"Wrote generation log to {LOG_CSV}")


if __name__ == "__main__":
    main()
