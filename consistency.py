"""How stable is LLM rule generation? Generate rules 3 times from the same
page1 for a few sites, and check whether the rules and the resulting
extractions actually differ between runs.

Kept small on purpose: 3 sites x 3 runs = 9 LLM calls total.

Writes results/consistency.csv.

Run with no arguments: python consistency.py
"""

import csv
import json
import os

from bs4 import BeautifulSoup
from dotenv import load_dotenv

import rules_engine
from normalize import normalize_availability, normalize_currency, normalize_image_url, normalize_price, normalize_text

load_dotenv()

MANIFEST_CSV = "data/manifest.csv"
URLS_CSV = "data/urls.csv"
HTML_DIR = "data/html"
CONSISTENCY_CSV = "results/consistency.csv"
N_SITES = 3
N_RUNS = 3


def _load_sites():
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
    with open(os.path.join(HTML_DIR, site_id, f"{page_id}.html"), "r", encoding="utf-8") as f:
        return f.read()


def _page_text(html):
    return BeautifulSoup(html, "html.parser").get_text(" ", strip=True)[:20000]


def _normalized_fields(raw_fields, page_url):
    return {
        "title": normalize_text(raw_fields.get("title", "")).lower(),
        "price": normalize_price(raw_fields.get("price", "")),
        "currency": normalize_currency(raw_fields.get("currency", "")),
        "availability": normalize_availability(raw_fields.get("availability", "")),
        "image_url": normalize_image_url(raw_fields.get("image_url", ""), page_url),
    }


def main():
    sites = _load_sites()
    test_sites = sorted(sites.keys())[:N_SITES]
    if not test_sites:
        raise SystemExit("No sites available. Run snapshot.py first.")

    result_rows = []

    for site_id in test_sites:
        pages = sites[site_id]
        page1_id, page1_url = _pick_page1(pages)
        page1_html = _read_html(site_id, page1_id)
        page1_text = _page_text(page1_html)

        page_htmls = {pid: _read_html(site_id, pid) for pid, _ in pages}
        page_urls = {pid: url for pid, url in pages}

        run_plans = []
        run_extractions = []  # list of {page_id: normalized_fields}

        for run in range(1, N_RUNS + 1):
            try:
                plan, usage, elapsed = rules_engine.generate_rules(page1_html, page1_text, page1_url)
            except Exception as exc:
                print(f"[{site_id}] run {run} generation FAILED: {exc}")
                plan = {"entity_type": "record", "fields": []}
            run_plans.append(plan)

            extraction = {}
            for page_id, _ in pages:
                raw_fields = rules_engine.apply_rules(page_htmls[page_id], plan)
                extraction[page_id] = _normalized_fields(raw_fields, page_urls[page_id])
            run_extractions.append(extraction)
            print(f"[{site_id}] run {run} done ({len(plan.get('fields', []))} fields)")

        baseline_plan_json = json.dumps(run_plans[0], sort_keys=True)
        baseline_extraction = run_extractions[0]
        total_field_slots = len(pages) * 5

        for run in range(1, N_RUNS + 1):
            rules_identical = json.dumps(run_plans[run - 1], sort_keys=True) == baseline_plan_json

            changed = 0
            for page_id, _ in pages:
                current = run_extractions[run - 1][page_id]
                baseline = baseline_extraction[page_id]
                for field in current:
                    if current[field] != baseline[field]:
                        changed += 1

            result_rows.append({
                "site_id": site_id,
                "run": run,
                "rules_identical_to_run1": rules_identical,
                "field_count": len(run_plans[run - 1].get("fields", [])),
                "fields_changed_vs_run1": changed,
                "total_field_slots": total_field_slots,
                "pct_fields_changed": round(changed / total_field_slots, 3) if total_field_slots else "",
            })

    os.makedirs("results", exist_ok=True)
    with open(CONSISTENCY_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["site_id", "run", "rules_identical_to_run1", "field_count",
                                                "fields_changed_vs_run1", "total_field_slots", "pct_fields_changed"])
        writer.writeheader()
        writer.writerows(result_rows)

    print(f"\nWrote {CONSISTENCY_CSV}")


if __name__ == "__main__":
    main()
