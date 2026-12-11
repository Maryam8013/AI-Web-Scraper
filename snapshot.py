"""Freeze a static copy of each product page so the evaluation is reproducible.

Reads data/urls.csv (site_id, page_id, url), saves each page's HTML to
data/html/<site_id>/<page_id>.html, and records what happened in
data/manifest.csv. Also makes sure data/gold.csv has an (empty) row for every
page that was saved, without touching rows you've already filled in.

Run with no arguments: python snapshot.py
"""

import csv
import os
import time
import urllib.robotparser
from datetime import date
from urllib.parse import urlparse

import requests

URLS_CSV = "data/urls.csv"
HTML_DIR = "data/html"
MANIFEST_CSV = "data/manifest.csv"
GOLD_CSV = "data/gold.csv"
DELAY_SECONDS = 2
USER_AGENT = "AI-Scraper-Research-Bot/1.0 (+educational evaluation; contact via GitHub repo)"
GOLD_COLUMNS = ["site_id", "page_id", "title", "price", "currency", "availability", "image_url"]

_robots_cache = {}


def _robots_allowed(url):
    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    if origin not in _robots_cache:
        rp = urllib.robotparser.RobotFileParser()
        rp.set_url(f"{origin}/robots.txt")
        try:
            rp.read()
        except Exception:
            rp = None  # If robots.txt can't be read, don't block on it.
        _robots_cache[origin] = rp
    rp = _robots_cache[origin]
    if rp is None:
        return True
    try:
        return rp.can_fetch(USER_AGENT, url)
    except Exception:
        return True


def _read_urls():
    if not os.path.exists(URLS_CSV):
        raise SystemExit(f"{URLS_CSV} not found. Create it with columns site_id,page_id,url.")
    with open(URLS_CSV, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return [r for r in rows if r.get("url", "").strip()]


def _update_gold_template(saved_pages):
    existing = {}
    if os.path.exists(GOLD_CSV):
        with open(GOLD_CSV, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                key = (row.get("site_id", ""), row.get("page_id", ""))
                existing[key] = {col: row.get(col, "") for col in GOLD_COLUMNS}

    for site_id, page_id in saved_pages:
        key = (site_id, page_id)
        if key not in existing:
            existing[key] = {"site_id": site_id, "page_id": page_id, "title": "", "price": "",
                              "currency": "", "availability": "", "image_url": ""}

    with open(GOLD_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=GOLD_COLUMNS)
        writer.writeheader()
        for key in sorted(existing):
            writer.writerow(existing[key])


def main():
    rows = _read_urls()
    manifest_rows = []
    saved_pages = []

    for i, row in enumerate(rows):
        site_id = row["site_id"].strip()
        page_id = row["page_id"].strip()
        url = row["url"].strip()

        if i > 0:
            time.sleep(DELAY_SECONDS)

        status, error, http_status = "failed", "", ""
        if not _robots_allowed(url):
            error = "disallowed by robots.txt"
            print(f"[skip] {site_id}/{page_id}: {error}")
        else:
            try:
                resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=20)
                http_status = resp.status_code
                resp.raise_for_status()
                site_dir = os.path.join(HTML_DIR, site_id)
                os.makedirs(site_dir, exist_ok=True)
                html_path = os.path.join(site_dir, f"{page_id}.html")
                with open(html_path, "w", encoding="utf-8") as f:
                    f.write(resp.text)
                status = "ok"
                saved_pages.append((site_id, page_id))
                print(f"[ok]   {site_id}/{page_id}: saved ({len(resp.text)} bytes)")
            except Exception as exc:
                error = str(exc)
                print(f"[fail] {site_id}/{page_id}: {error}")

        manifest_rows.append({
            "site_id": site_id,
            "page_id": page_id,
            "url": url,
            "status": status,
            "http_status": http_status,
            "saved_on": date.today().isoformat(),
            "error": error,
        })

    with open(MANIFEST_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["site_id", "page_id", "url", "status", "http_status", "saved_on", "error"])
        writer.writeheader()
        writer.writerows(manifest_rows)

    _update_gold_template(saved_pages)

    ok_count = sum(1 for r in manifest_rows if r["status"] == "ok")
    print(f"\nSaved {ok_count}/{len(manifest_rows)} pages. Manifest: {MANIFEST_CSV}")
    print(f"Fill in {GOLD_CSV} by hand before running evaluate.py.")


if __name__ == "__main__":
    main()
