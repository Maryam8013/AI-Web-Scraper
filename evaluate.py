"""Compare an extracted CSV against hand-labelled gold.csv, field by field.

For each field, each row is classified as:
  correct  - normalized values match
  wrong    - a value was extracted but does not match gold
  missing  - gold has a value, nothing was extracted
(rows where gold has no value and nothing was extracted are not counted at all)

precision = correct / (correct + wrong)
recall    = correct / (number of gold values that exist)

Reported separately for page1 ("seen", used to generate the rules) and all
other pages ("unseen"), plus an overall combined table.

Writes results/eval_summary.csv, results/errors.csv and results/recall_by_field.png.

Run with no arguments: python evaluate.py
"""

import csv
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from normalize import normalize_price, normalize_text

GOLD_CSV = "data/gold.csv"
OUTPUT_CSV = "results/rules_output.csv"
SUMMARY_CSV = "results/eval_summary.csv"
ERRORS_CSV = "results/errors.csv"
CHART_PNG = "results/recall_by_field.png"
FIELDS = ["title", "price", "currency", "availability", "image_url"]

BLUE = "#257de0"
INK = "#191919"
SECONDARY_INK = "#666666"
GRIDLINE = "#e7e7e7"
BASELINE = "#c2c2c2"


def _load_rows(path):
    if not os.path.exists(path):
        raise SystemExit(f"{path} not found.")
    with open(path, newline="", encoding="utf-8") as f:
        return {(r["site_id"].strip(), r["page_id"].strip()): r for r in csv.DictReader(f)}


def _normalize_value(field, value):
    value = normalize_text(value)
    if not value:
        return ""
    if field == "price":
        price = normalize_price(value)
        return round(price, 2) if price is not None else ""
    return value.lower()


def _scope(page_id):
    return "seen" if page_id.lower() == "page1" else "unseen"


def _classify(gold_val, extracted_val):
    if gold_val == "":
        return None  # not applicable to precision/recall unless something was hallucinated
    if extracted_val == "":
        return "missing"
    return "correct" if gold_val == extracted_val else "wrong"


def main():
    gold = _load_rows(GOLD_CSV)
    output = _load_rows(OUTPUT_CSV)

    counts = {}  # (scope, field) -> {"correct":0,"wrong":0,"missing":0,"gold_total":0}
    errors = []

    for key, gold_row in gold.items():
        site_id, page_id = key
        scope = _scope(page_id)
        out_row = output.get(key, {})

        for field in FIELDS:
            gold_val = _normalize_value(field, gold_row.get(field, ""))
            extracted_val = _normalize_value(field, out_row.get(field, ""))

            classification = _classify(gold_val, extracted_val)

            # A value extracted where gold says none should exist: an over-extraction,
            # scored as "wrong" so it still hurts precision and shows up in errors.csv.
            if classification is None and extracted_val != "":
                classification = "wrong"

            for scope_key in (scope, "overall"):
                bucket = counts.setdefault((scope_key, field), {"correct": 0, "wrong": 0, "missing": 0, "gold_total": 0})
                if gold_val != "":
                    bucket["gold_total"] += 1
                if classification:
                    bucket[classification] += 1

            if classification in ("wrong", "missing"):
                errors.append({
                    "site_id": site_id, "page_id": page_id, "field": field, "scope": scope,
                    "classification": classification,
                    "gold_value": gold_row.get(field, ""), "extracted_value": out_row.get(field, ""),
                })

    os.makedirs("results", exist_ok=True)

    summary_rows = []
    for scope in ("seen", "unseen", "overall"):
        agg = {"correct": 0, "wrong": 0, "missing": 0, "gold_total": 0}
        for field in FIELDS:
            bucket = counts.get((scope, field), {"correct": 0, "wrong": 0, "missing": 0, "gold_total": 0})
            for k in agg:
                agg[k] += bucket[k]
            precision = bucket["correct"] / (bucket["correct"] + bucket["wrong"]) if (bucket["correct"] + bucket["wrong"]) else ""
            recall = bucket["correct"] / bucket["gold_total"] if bucket["gold_total"] else ""
            summary_rows.append({
                "scope": scope, "field": field, "correct": bucket["correct"], "wrong": bucket["wrong"],
                "missing": bucket["missing"], "gold_total": bucket["gold_total"],
                "precision": round(precision, 3) if precision != "" else "",
                "recall": round(recall, 3) if recall != "" else "",
            })
        precision = agg["correct"] / (agg["correct"] + agg["wrong"]) if (agg["correct"] + agg["wrong"]) else ""
        recall = agg["correct"] / agg["gold_total"] if agg["gold_total"] else ""
        summary_rows.append({
            "scope": scope, "field": "ALL", "correct": agg["correct"], "wrong": agg["wrong"],
            "missing": agg["missing"], "gold_total": agg["gold_total"],
            "precision": round(precision, 3) if precision != "" else "",
            "recall": round(recall, 3) if recall != "" else "",
        })

    with open(SUMMARY_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["scope", "field", "correct", "wrong", "missing", "gold_total", "precision", "recall"])
        writer.writeheader()
        writer.writerows(summary_rows)

    with open(ERRORS_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["site_id", "page_id", "field", "scope", "classification", "gold_value", "extracted_value"])
        writer.writeheader()
        writer.writerows(errors)

    _plot_recall_chart(summary_rows)

    print(f"Wrote {SUMMARY_CSV}, {ERRORS_CSV}, {CHART_PNG}")
    overall_all = next(r for r in summary_rows if r["scope"] == "overall" and r["field"] == "ALL")
    print(f"Overall: precision={overall_all['precision']} recall={overall_all['recall']} "
          f"(wrong={overall_all['wrong']}, missing={overall_all['missing']})")


def _plot_recall_chart(summary_rows):
    overall = {r["field"]: r["recall"] for r in summary_rows if r["scope"] == "overall" and r["field"] != "ALL"}
    fields = FIELDS
    values = [overall.get(f) if overall.get(f) != "" else 0 for f in fields]

    fig, ax = plt.subplots(figsize=(7, 4.5))
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")

    bars = ax.bar(fields, values, color=BLUE, width=0.6, zorder=3)
    for bar, value in zip(bars, values):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.02, f"{value:.2f}",
                 ha="center", va="bottom", fontsize=10, color=INK)

    ax.set_ylim(0, 1.1)
    ax.set_ylabel("Recall", color=SECONDARY_INK, fontsize=10)
    ax.set_title("Recall per field (overall)", color=INK, fontsize=13, pad=12)
    ax.tick_params(axis="x", colors=SECONDARY_INK, labelsize=10)
    ax.tick_params(axis="y", colors=SECONDARY_INK, labelsize=10)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_visible(False)
    ax.spines["bottom"].set_color(BASELINE)
    ax.yaxis.grid(True, color=GRIDLINE, linewidth=1, zorder=0)
    ax.set_axisbelow(True)

    fig.tight_layout()
    fig.savefig(CHART_PNG, dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    main()
