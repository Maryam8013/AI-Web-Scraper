# Can an LLM write reusable scraping rules — and can we catch it when it's wrong?

## Summary

This repo turns a small AI web scraper (Groq-hosted LLM + BeautifulSoup) into a
reproducible evaluation: the LLM looks at **one** product page per site and writes
a BeautifulSoup extraction plan (CSS selectors, regexes); that plan is then reused,
with **no further LLM calls**, on every other page of the same site. The study asks
three questions: (1) how accurate is that one-shot rule generation, on the page it
saw vs. pages it didn't; (2) can a gold-label-free validator catch the extractor's
silent errors automatically; (3) how consistent is the LLM when asked to generate
rules for the same page more than once.

**Headline result:** not yet available — this requires the real dataset (5–6
sites × 5 pages, hand-labelled). See [Pipeline validation](#pipeline-validation-smoke-test)
below for a worked example on one site that confirms the pipeline itself is
correct end to end. Once `data/gold.csv` is filled in and
`run_rules.py && evaluate.py && validator.py && consistency.py` have been run on
the real data, replace this paragraph and the tables in
[Results](#results) with the numbers from `results/eval_summary.csv`,
`results/flags.csv`, `results/validator_performance.csv` and
`results/consistency.csv`.

## Research question

Can a large language model write a reusable, deterministic extraction rule from
a single example page, well enough that plain BeautifulSoup can apply it to the
rest of a site — and when that extraction is wrong, can an automatic,
label-free check catch it?

## How the system works

1. **Rule generation (one LLM call per site).** `rules_engine.generate_rules()`
   sends page1's HTML to an LLM (Groq, `openai/gpt-oss-20b` — the project
   originally targeted `llama-3.1-8b-instant`, which Groq has since
   decommissioned; see [Cleanup notes](#part-1-cleanup-notes)) and asks for a
   JSON plan: for each target field (`title`, `price`, `currency`,
   `availability`, `image_url`), a list of CSS selectors, optional table
   headers, an optional regex, and which attribute to read. The plan is saved
   to `rules/<site_id>.json`.
2. **Rule application (BeautifulSoup only, no LLM).** `rules_engine.apply_rules()`
   loads that plan and runs it against any page's HTML with plain selector
   lookups and regexes. This is what actually runs on pages 2–5 of each site —
   the LLM is never consulted again for that site.
3. **Evaluation.** `evaluate.py` compares the applied rules' output against
   hand-labelled `data/gold.csv`.
4. **Validation.** `validator.py` re-examines the same output with no access
   to gold labels, flagging records that look wrong on their own terms (empty
   required fields, implausible prices, disallowed currencies, broken image
   URLs, nav-like titles).

The original ad-hoc scraper (`app.py` Flask form, `cli.py` command line) still
works and still produces a Shopify CSV; it uses the same `rules_engine`
functions internally but regenerates a plan per URL rather than reusing a
saved one, since there's no "site" concept for a single ad-hoc scrape.

## Dataset

To fill in once data collection is done:

- Number of sites: **TODO** (target 5–6)
- Pages per site: **TODO** (target 5: 1 used to generate rules, 4 unseen)
- Fields labelled: `title`, `price`, `currency`, `availability`, `image_url`
- Date snapshotted: see `data/manifest.csv` → `saved_on`

## Method

- `snapshot.py` downloads each URL in `data/urls.csv` once with `requests`, a
  polite User-Agent, a 2-second delay between requests, and a robots.txt
  check; HTML is frozen to `data/html/<site_id>/<page_id>.html` so the study
  is reproducible even if the live sites change later.
- `run_rules.py` generates one rule set per site from `page1` only, applies it
  to every page of that site, and writes `results/rules_output.csv` (same
  columns as `data/gold.csv`) plus a per-site generation log
  (`results/generation_log.csv`: success, elapsed time, token usage).
- `evaluate.py` normalizes both the gold and extracted values (lowercase,
  trim, price parsed to a number) and classifies each (page, field) as
  `correct`, `wrong` (extracted but doesn't match) or `missing` (gold has a
  value, nothing extracted). `precision = correct / (correct + wrong)`,
  `recall = correct / (gold values that exist)`. Reported separately for
  page1 ("seen") and pages 2+ ("unseen").
- `validator.py` flags suspicious records without ever reading gold.csv, then
  (only for scoring, not for flagging) checks its flags against
  `results/errors.csv` from `evaluate.py` to report how many real errors it
  caught vs. how many false alarms it raised.
- `consistency.py` generates rules 3 times from the same page1 for up to 3
  sites and reports whether the rules and the resulting extractions differ
  between runs.

## Results

Run `evaluate.py` after filling in `data/gold.csv` for the real dataset; the
tables below should be copied in from `results/eval_summary.csv`.

| scope | field | correct | wrong | missing | precision | recall |
|---|---|---|---|---|---|---|
| *(fill in from results/eval_summary.csv)* | | | | | | |

### What the validator caught and missed

Copied in from `results/validator_performance.csv` after running
`validator.py` on the real dataset:

| true_positives | false_negatives | false_positives | precision | recall |
|---|---|---|---|---|
| *(fill in)* | | | | |

### Consistency findings

Copied in from `results/consistency.csv`:

| site_id | run | rules_identical_to_run1 | fields_changed_vs_run1 |
|---|---|---|---|
| *(fill in)* | | | |

### Failure patterns

Group the rows of `results/errors.csv` into 3–4 recurring types once there are
real failures to group, each with one concrete example (site_id/page_id,
field, gold value, extracted value). *(To fill in.)*

## Pipeline validation (smoke test)

Before handing this over, the full pipeline was run end to end on one real
site — [books.toscrape.com](http://books.toscrape.com), a static site built
for scraping practice (no `robots.txt` restrictions), 5 pages, hand-labelled
by reading the HTML directly. This is **not** the research dataset, just proof
the scripts work together; its artifacts are kept in `smoke_test/` rather than
`data/`, `rules/` or `results/` so they don't get mixed up with the real
study.

- `run_rules.py`: rule generation succeeded on the first page, 1.86s, 3773
  tokens; the plan (`smoke_test/rules/books.json`) selected `div.product_main
  > h1` for title, `p.price_color` for price/currency, `p.instock.availability`
  for availability, and `#product_gallery img[src]` for the image — it also
  correctly separated the `£` prefix into a `currency` regex rather than
  bundling it with price.
- `evaluate.py`: applying that one plan to all 5 pages (1 seen + 4 unseen)
  matched the gold labels exactly — precision 1.0, recall 1.0, 0 wrong, 0
  missing, both seen and unseen.
- To check the evaluation and validator logic themselves (not just the happy
  path), 4 errors were deliberately injected into a copy of
  `rules_output.csv` (a negative price, a blanked title, a disallowed
  currency, an invalid availability string). `evaluate.py` correctly
  classified all 4 as wrong/missing, and `validator.py` — using no gold
  labels — independently flagged all 4 with 0 false alarms
  (precision = recall = 1.0 on this injected set). This is encouraging but
  small and synthetic; the real dataset's errors.csv will say more.
- `consistency.py`: 3 rule-generation runs on the same page1 produced the
  same 5 fields and the same extracted values each time, though the raw JSON
  plan text itself wasn't always byte-identical (run 3 differed from run 1 in
  formatting/regex phrasing without changing what was extracted) — a sign
  that generation is *functionally* more stable than its literal JSON output.
  With only 1 available site and 3 runs this is too small to generalize from;
  the real run should cover 2–3 of the actual study sites.

All of the above is real, unmodified tool output; see `smoke_test/results/`.

## Limitations

- Small sample: 5–6 sites, 5 pages each. Not statistically powerful; treat
  results as indicative, not conclusive.
- Static HTML only. Sites that need JavaScript rendering to show price/stock
  (the original Flask app uses Playwright for exactly this reason) will not
  snapshot correctly with `snapshot.py`'s plain `requests` GET.
- One LLM (`openai/gpt-oss-20b` via Groq). Results may not generalize to other
  models.
- Gold labels were hand-entered by one person, from the frozen HTML snapshots,
  not cross-checked by a second labeller.
- The free Groq tier has a low tokens-per-minute limit; `rules_engine.py`
  retries on rate-limit/transient errors, but a run on 5–6 sites can take
  several minutes of real time if it's rate-limited (see `elapsed_seconds` in
  `results/generation_log.csv` — not a reflection of model latency alone).

## Next steps

- Expand the field set (e.g. `sku`, `vendor`) and re-run the same evaluation.
- Compare `openai/gpt-oss-20b` against another Groq-hosted model on the same
  pages, to see how much of the result is model-specific.
- Try generating rules from a page other than `page1` (e.g. a page with
  missing/alternate markup) to see whether "seen vs. unseen" recall gap
  shrinks or grows.

## Reproduce

```bash
pip install -r requirements.txt
cp .env.example .env          # then put your real GROQ_API_KEY in .env
playwright install chromium   # only needed for app.py / cli.py (live scrape)

# 1. Fill in data/urls.csv: site_id,page_id,url (5-6 sites x 5 pages)
# 2. Snapshot the pages
python snapshot.py
# 3. Hand-label data/gold.csv (snapshot.py already added empty rows for you)
# 4. Generate + apply rules
python run_rules.py
# 5. Evaluate against gold
python evaluate.py
# 6. Validate without gold, then score the validator against evaluate.py's errors
python validator.py
# 7. Check how consistent rule generation is
python consistency.py
```

The ad-hoc single-URL scraper still works independently:

```bash
python cli.py "https://example.com/product/123"        # CLI, no Flask
python app.py                                           # Flask form at :5000
```

## Part 1 cleanup notes

- **No API keys were ever committed to git.** The repository's only commit
  ("first commit") already used `os.getenv("GROQ_API_KEY")` — `git log --all -p`
  turned up no literal key. Nothing to revoke. Going forward, the key lives in
  `.env` (gitignored; `.env.example` shows the expected variable).
- Rule generation (`rules_engine.generate_rules`, one LLM call) is now
  separate from rule application (`rules_engine.apply_rules`, pure
  BeautifulSoup); rules are persisted as one JSON file per site under
  `rules/`.
- `cli.py` runs the scraper from the command line with no Flask; `app.py`
  still runs the Flask form.
- `llama-3.1-8b-instant` (the model the project was originally built against)
  has been decommissioned by Groq; it's been swapped for `openai/gpt-oss-20b`
  in both `rules_engine.py` and `ai_engine.py`. If you have access to a
  different/better model on your Groq account, change the `model=` default in
  those two places.

## What you need to do manually

1. Choose 5–6 sites × 5 product pages each; put them in `data/urls.csv`
   (`site_id,page_id,url` — use `page1` for the page rules should be generated
   from).
2. Run `python snapshot.py`.
3. Fill in `data/gold.csv` by hand (it's pre-populated with empty rows for
   every page `snapshot.py` saved — one row per site/page already there,
   just add the values). Price is a number only; availability is `in_stock`
   or `out_of_stock`; leave a cell empty if that field doesn't exist on the
   page.
4. Run, in order: `python run_rules.py`, then `python evaluate.py`, then
   `python validator.py` (it needs `evaluate.py`'s `results/errors.csv` to
   score itself), then `python consistency.py`.
5. Fill in the placeholder tables and sections in this README from the
   resulting CSVs (search for "TODO" and "fill in").
