"""Silent-error detection: flag suspicious extracted records WITHOUT using gold labels.

This is the core research question: can an automatic check catch the same
problems a human labeller would catch, without ever seeing the labels?

Flags written to results/flags.csv: empty required fields, an implausible
price for that site, a currency outside an allowed list, an availability
value outside {in_stock, out_of_stock}, an image_url that isn't a valid
absolute URL, and a title that's too short or looks like navigation text.

If results/errors.csv already exists (produced by evaluate.py, using gold),
also scores the validator against it: how many real wrong/missing values it
caught vs. how many false alarms it raised. Written to
results/validator_performance.csv. This scoring step is the only place gold
labels touch this script - the flags themselves never use them.

Run with no arguments: python validator.py
"""

import csv
import os
import statistics

from normalize import is_valid_absolute_url, looks_like_nav_text, normalize_text

OUTPUT_CSV = "results/rules_output.csv"
ERRORS_CSV = "results/errors.csv"
FLAGS_CSV = "results/flags.csv"
PERFORMANCE_CSV = "results/validator_performance.csv"

REQUIRED_FIELDS = ["title", "price"]
ALLOWED_CURRENCIES = {"USD", "EUR", "GBP", "PKR", "INR", "JPY", "CAD", "AUD", "AED", "SAR", "CNY", "TRY"}
ALLOWED_AVAILABILITY = {"in_stock", "out_of_stock"}
MIN_TITLE_LENGTH = 3
PRICE_RANGE_MULTIPLIER = 5  # flag if outside [site_median / 5, site_median * 5]


def _load_rows(path):
    if not os.path.exists(path):
        raise SystemExit(f"{path} not found. Run run_rules.py first.")
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _site_price_medians(rows):
    by_site = {}
    for row in rows:
        try:
            price = float(row["price"])
        except (ValueError, TypeError):
            continue
        if price > 0:
            by_site.setdefault(row["site_id"], []).append(price)
    return {site: statistics.median(prices) for site, prices in by_site.items() if prices}


def _flag_row(row, median_by_site):
    flags = []
    site_id, page_id = row["site_id"], row["page_id"]

    for field in REQUIRED_FIELDS:
        if not normalize_text(row.get(field, "")):
            flags.append((field, "empty_required_field", row.get(field, "")))

    price_raw = normalize_text(row.get("price", ""))
    if price_raw:
        try:
            price = float(price_raw)
            if price <= 0:
                flags.append(("price", "price_not_positive", price_raw))
            else:
                median = median_by_site.get(site_id)
                if median and not (median / PRICE_RANGE_MULTIPLIER <= price <= median * PRICE_RANGE_MULTIPLIER):
                    flags.append(("price", "price_outside_plausible_range_for_site", price_raw))
        except ValueError:
            flags.append(("price", "price_not_a_number", price_raw))

    currency = normalize_text(row.get("currency", ""))
    if currency and currency.upper() not in ALLOWED_CURRENCIES:
        flags.append(("currency", "currency_not_allowed", currency))

    availability = normalize_text(row.get("availability", ""))
    if availability and availability not in ALLOWED_AVAILABILITY:
        flags.append(("availability", "availability_not_allowed", availability))

    image_url = normalize_text(row.get("image_url", ""))
    if image_url and not is_valid_absolute_url(image_url):
        flags.append(("image_url", "image_url_not_valid_absolute_url", image_url))

    title = normalize_text(row.get("title", ""))
    if title:
        if len(title) < MIN_TITLE_LENGTH:
            flags.append(("title", "title_too_short", title))
        elif looks_like_nav_text(title):
            flags.append(("title", "title_looks_like_navigation", title))

    return [{"site_id": site_id, "page_id": page_id, "field": f, "issue": issue, "value": value}
            for f, issue, value in flags]


def _score_against_real_errors(flag_rows):
    if not os.path.exists(ERRORS_CSV):
        print(f"{ERRORS_CSV} not found yet (run evaluate.py first to score the validator). Skipping scoring.")
        return

    with open(ERRORS_CSV, newline="", encoding="utf-8") as f:
        real_errors = {(r["site_id"], r["page_id"], r["field"]) for r in csv.DictReader(f)}

    flagged = {(r["site_id"], r["page_id"], r["field"]) for r in flag_rows}

    true_positives = flagged & real_errors
    false_negatives = real_errors - flagged
    false_positives = flagged - real_errors

    tp, fn, fp = len(true_positives), len(false_negatives), len(false_positives)
    precision = tp / (tp + fp) if (tp + fp) else ""
    recall = tp / (tp + fn) if (tp + fn) else ""

    with open(PERFORMANCE_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["true_positives", "false_negatives", "false_positives", "precision", "recall"])
        writer.writeheader()
        writer.writerow({
            "true_positives": tp, "false_negatives": fn, "false_positives": fp,
            "precision": round(precision, 3) if precision != "" else "",
            "recall": round(recall, 3) if recall != "" else "",
        })

    print(f"Validator vs. real errors: caught {tp}/{tp + fn} real errors, {fp} false alarms "
          f"(precision={precision}, recall={recall}). Wrote {PERFORMANCE_CSV}")


def main():
    rows = _load_rows(OUTPUT_CSV)
    median_by_site = _site_price_medians(rows)

    flag_rows = []
    for row in rows:
        flag_rows.extend(_flag_row(row, median_by_site))

    os.makedirs("results", exist_ok=True)
    with open(FLAGS_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["site_id", "page_id", "field", "issue", "value"])
        writer.writeheader()
        writer.writerows(flag_rows)

    print(f"Flagged {len(flag_rows)} issues across {len(rows)} records. Wrote {FLAGS_CSV}")

    _score_against_real_errors(flag_rows)


if __name__ == "__main__":
    main()
