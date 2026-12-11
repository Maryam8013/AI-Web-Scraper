"""Rule generation (one LLM call per site) and rule application (pure BeautifulSoup, no LLM).

This is the split the evaluation study depends on: generate_rules() is called once per
site, on page1 only. apply_rules() is deterministic and reused on every page of that
site with zero further LLM calls.
"""

import json
import os
import re
import time

from bs4 import BeautifulSoup
from groq import Groq

RULES_DIR = "rules"

DEFAULT_FIELD_HINTS = {
    "title": "the product's name/title as shown on the page",
    "price": "the product's current price, as text (currency symbol and number)",
    "currency": "the currency code or symbol shown next to the price",
    "availability": "text indicating whether the product is in stock or out of stock",
    "image_url": "the URL of the main product image",
}


def _extract_json_block(text):
    text = (text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def _safe_json_load(text, default):
    try:
        return json.loads(_extract_json_block(text))
    except Exception:
        return default


def _normalize_text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def normalize_plan(plan):
    if not isinstance(plan, dict):
        return {"entity_type": "record", "fields": []}
    fields = plan.get("fields", [])
    if not isinstance(fields, list):
        fields = []
    normalized_fields = []
    for field in fields:
        if not isinstance(field, dict):
            continue
        normalized_fields.append(
            {
                "name": _normalize_text(field.get("name", "")),
                "selectors": field.get("selectors", []) if isinstance(field.get("selectors"), list) else [],
                "table_headers": field.get("table_headers", [])
                if isinstance(field.get("table_headers"), list)
                else [],
                "regex": _normalize_text(field.get("regex", "")),
                "attr": _normalize_text(field.get("attr", "text")) or "text",
            }
        )
    return {
        "entity_type": _normalize_text(plan.get("entity_type", "record")) or "record",
        "fields": [f for f in normalized_fields if f["name"]],
    }


def generate_rules(page_html, page_text="", page_url="", field_hints=None, model="openai/gpt-oss-20b"):
    """Ask the LLM, once, for a field extraction plan. Returns (plan, usage_dict, elapsed_seconds)."""
    field_hints = field_hints or DEFAULT_FIELD_HINTS
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("Missing GROQ_API_KEY environment variable.")
    client = Groq(api_key=api_key)

    field_list = "\n".join(f'- "{name}": {hint}' for name, hint in field_hints.items())

    prompt = f"""
Analyze this webpage and infer a field extraction plan for BeautifulSoup.
Output valid JSON only, no commentary.

Required JSON schema:
{{
  "entity_type": "product",
  "fields": [
    {{
      "name": "field_name",
      "selectors": ["css.selector1", "css.selector2"],
      "table_headers": ["header label 1"],
      "regex": "optional regex with a capture group",
      "attr": "text|content|href|src|value"
    }}
  ]
}}

Produce one field entry for each of the following, when present on the page:
{field_list}

Rules:
- Prefer robust, reusable CSS selectors over brittle nth-child selectors, since these
  rules will be re-applied to other pages of the same site.
- "attr" should be "src" or "content" for image_url, "text" otherwise, unless the value
  lives in an attribute.
- Return JSON only.

URL:
{page_url}

Page text (trimmed):
{page_text[:15000]}

Page HTML (trimmed):
{page_html[:18000]}
"""

    # The free Groq tier has a low tokens-per-minute limit, and the API
    # occasionally returns a rate-limit error or a truncated response under
    # load. Retry a few times with backoff rather than silently giving up
    # with an empty plan.
    max_attempts = 4
    last_exc = None
    start = time.time()
    for attempt in range(1, max_attempts + 1):
        try:
            completion = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.0,
            )
        except Exception as exc:
            last_exc = exc
            time.sleep(min(20 * attempt, 60))
            continue

        raw = completion.choices[0].message.content
        parsed = _safe_json_load(raw, None)
        plan = normalize_plan(parsed or {"entity_type": "record", "fields": []})
        usage = getattr(completion, "usage", None)
        usage_dict = {
            "prompt_tokens": getattr(usage, "prompt_tokens", 0) if usage else 0,
            "completion_tokens": getattr(usage, "completion_tokens", 0) if usage else 0,
            "total_tokens": getattr(usage, "total_tokens", 0) if usage else 0,
        }

        if plan["fields"] or attempt == max_attempts:
            elapsed = time.time() - start
            return plan, usage_dict, elapsed

        # Parsed but empty (likely a truncated or malformed response): retry.
        time.sleep(min(20 * attempt, 60))

    elapsed = time.time() - start
    if last_exc:
        raise last_exc
    return {"entity_type": "record", "fields": []}, {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}, elapsed


def _extract_by_table_headers(soup, headers):
    wanted = [h.lower() for h in headers if _normalize_text(h)]
    if not wanted:
        return ""
    for row in soup.select("table tr"):
        th = row.find("th")
        td = row.find("td")
        if not th or not td:
            continue
        key = _normalize_text(th.get_text()).lower()
        if any(h in key for h in wanted):
            return _normalize_text(td.get_text())
    return ""


def _extract_from_field(soup, full_text, field):
    for selector in field.get("selectors", []):
        try:
            node = soup.select_one(selector)
        except Exception:
            node = None
        if node:
            attr = field.get("attr", "text")
            if attr != "text" and node.has_attr(attr):
                value = _normalize_text(node.get(attr))
            else:
                value = _normalize_text(node.get_text(" ", strip=True))
            if value:
                return value

    by_table = _extract_by_table_headers(soup, field.get("table_headers", []))
    if by_table:
        return by_table

    regex = field.get("regex", "")
    if regex:
        try:
            m = re.search(regex, full_text, flags=re.IGNORECASE)
            if m:
                return _normalize_text(m.group(1) if m.groups() else m.group(0))
        except re.error:
            pass
    return ""


def apply_rules(page_html, plan):
    """Pure BeautifulSoup application of an already-generated plan. No LLM calls."""
    if not page_html:
        return {}
    soup = BeautifulSoup(page_html, "html.parser")
    full_text = soup.get_text(" ", strip=True)
    out = {}
    for field in plan.get("fields", []):
        name = field.get("name", "")
        if not name:
            continue
        value = _extract_from_field(soup, full_text, field)
        if value:
            out[name] = value
    return out


def rules_path(site_id, rules_dir=RULES_DIR):
    return os.path.join(rules_dir, f"{site_id}.json")


def save_rules(site_id, plan, rules_dir=RULES_DIR):
    os.makedirs(rules_dir, exist_ok=True)
    path = rules_path(site_id, rules_dir)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(plan, f, indent=2)
    return path


def load_rules(site_id, rules_dir=RULES_DIR):
    path = rules_path(site_id, rules_dir)
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
