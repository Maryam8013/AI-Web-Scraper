import json
import os
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from dotenv import load_dotenv
from groq import Groq

import rules_engine

load_dotenv()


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


def _empty_result(error_message=""):
    result = {
        "entity_type": "record",
        "dynamic_attributes": {},
        "shopify": {
            "title": "",
            "body_html": "",
            "vendor": "",
            "variant_sku": "",
            "variant_price": "",
            "status": "draft",
        },
        "extraction_plan": {"fields": []},
        "confidence": 0.0,
    }
    if error_message:
        result["error"] = error_message
    return result


def _normalize_text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _clean_title(value):
    value = _normalize_text(value)
    if " | " in value:
        value = value.split(" | ")[0].strip()
    return value


_DESCRIPTION_SKIP_TAGS = {"a", "button", "li", "nav", "script", "style"}
_DESCRIPTION_SKIP_TEXT = {"description", "details", "product description", "overview"}


def _find_description_block(soup):
    """Look for an actual on-page product description (often in a tab/section
    labeled "Description"), which is usually more specific and accurate than
    the page's generic SEO <meta name="description"> tag."""
    seen = set()
    candidates = []
    for attr in ("id", "class"):
        for node in soup.find_all(attrs={attr: re.compile("description", re.I)}):
            if id(node) not in seen:
                seen.add(id(node))
                candidates.append(node)
    # A wrapper div (e.g. "description-and-detail") can match too, alongside the
    # specific description block nested inside it. Try the most specific
    # (deepest) matches first so we don't grab the whole wrapper's text.
    candidates.sort(key=lambda n: len(list(n.parents)), reverse=True)
    for node in candidates:
        if node.name in _DESCRIPTION_SKIP_TAGS:
            continue
        text = _normalize_text(node.get_text(" ", strip=True))
        if len(text) >= 20 and text.lower() not in _DESCRIPTION_SKIP_TEXT:
            return text
    return ""


def _vendor_from_url(page_url):
    if not page_url:
        return ""
    host = (urlparse(page_url).netloc or "").lower().replace("www.", "")
    if not host:
        return ""
    parts = host.split(".")
    seed = parts[0]
    if len(parts) >= 2 and parts[1] not in {"com", "org", "net", "io", "co"}:
        seed = f"{parts[0]} {parts[1]}"
    return seed.replace("-", " ").replace("_", " ").title().strip()


def _jsonld_product_nodes(node):
    found = []
    if isinstance(node, dict):
        node_type = node.get("@type")
        is_product = (
            any(str(t).lower() == "product" for t in node_type)
            if isinstance(node_type, list)
            else str(node_type).lower() == "product"
        )
        if is_product:
            found.append(node)
        for value in node.values():
            found.extend(_jsonld_product_nodes(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(_jsonld_product_nodes(item))
    return found


def _heuristic_extract(page_html, page_url=""):
    result = _empty_result()
    if not page_html:
        return result

    soup = BeautifulSoup(page_html, "html.parser")
    title = ""
    desc = ""
    vendor = ""
    sku = ""
    price = ""

    h1_node = soup.find("h1")
    h1_text = _normalize_text(h1_node.get_text(" ", strip=True)) if h1_node else ""

    og_title_node = soup.find("meta", attrs={"property": "og:title"})
    og_title_text = _normalize_text(og_title_node.get("content")) if og_title_node and og_title_node.get("content") else ""

    # Some sites share one generic og:title across many pages (a catalog-wide
    # tagline) and only the <h1> is actually specific to this page. If the two
    # don't relate to each other at all, trust the more specific h1 instead.
    title_og_mismatch = bool(
        h1_text and og_title_text and h1_text.lower() not in og_title_text.lower()
        and og_title_text.lower() not in h1_text.lower()
    )
    if title_og_mismatch:
        title = h1_text
    elif og_title_text:
        title = og_title_text
    elif h1_text:
        title = h1_text
    elif soup.title and soup.title.string:
        title = soup.title.string
    title = _clean_title(title)

    desc = _find_description_block(soup)
    desc_is_specific = bool(desc)
    if not desc:
        dtag = soup.find("meta", attrs={"name": "description"}) or soup.find(
            "meta", attrs={"property": "og:description"}
        )
        if dtag and dtag.get("content"):
            desc = dtag.get("content")
    if not desc:
        pdesc = soup.find(id="product_description")
        if pdesc:
            p = pdesc.find_next("p")
            if p:
                desc = p.get_text(" ", strip=True)
    desc = _normalize_text(desc)

    for tag in soup.find_all("script", type="application/ld+json"):
        raw = _normalize_text(tag.string or tag.get_text())
        if not raw:
            continue
        data = _safe_json_load(raw, {})
        for prod in _jsonld_product_nodes(data):
            title = title or _normalize_text(prod.get("name"))
            desc = desc or _normalize_text(prod.get("description"))
            sku = sku or _normalize_text(prod.get("sku"))
            brand = prod.get("brand", "")
            if isinstance(brand, dict):
                vendor = vendor or _normalize_text(brand.get("name"))
            else:
                vendor = vendor or _normalize_text(brand)
            offers = prod.get("offers", {})
            if isinstance(offers, list) and offers:
                offers = offers[0]
            if isinstance(offers, dict):
                price = price or _normalize_text(offers.get("price"))

    if not sku:
        for row in soup.select("table tr"):
            th = row.find("th")
            td = row.find("td")
            if not th or not td:
                continue
            key = _normalize_text(th.get_text()).lower()
            if any(x in key for x in ["sku", "upc", "ean", "isbn", "mpn"]):
                sku = _normalize_text(td.get_text())
                break

    if not price:
        pnode = soup.select_one("p.price_color, .price_color, [itemprop='price']")
        if pnode:
            price = _normalize_text(pnode.get("content") or pnode.get_text())
    if not price:
        full_text = soup.get_text(" ", strip=True)
        m = re.search(r"([$£€¥₹]\s*\d+(?:[.,]\d{2})?)", full_text)
        if m:
            price = _normalize_text(m.group(1))

    if not vendor and soup.title and soup.title.string and "|" in soup.title.string:
        right = soup.title.string.split("|", 1)[1].strip()
        vendor = right.split("-", 1)[0].strip()
    vendor = vendor or _vendor_from_url(page_url)

    result["entity_type"] = "product"
    result["dynamic_attributes"] = {
        "title": title,
        "description": desc,
        "vendor": vendor,
        "sku": sku,
        "price": price,
    }
    result["description_is_specific"] = desc_is_specific
    result["title_is_specific"] = title_og_mismatch
    result["shopify"]["title"] = title
    result["shopify"]["body_html"] = desc
    result["shopify"]["vendor"] = vendor
    result["shopify"]["variant_sku"] = sku
    result["shopify"]["variant_price"] = price
    result["confidence"] = 0.35
    return result


def _call_llm(client, prompt, temperature=0.1):
    completion = client.chat.completions.create(
        model="openai/gpt-oss-20b",
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature,
    )
    return completion.choices[0].message.content


def _merge_primary_with_fallback(primary, fallback):
    merged = _empty_result()
    if isinstance(primary, dict):
        merged.update({k: v for k, v in primary.items() if k in merged})
    merged["dynamic_attributes"] = dict((primary or {}).get("dynamic_attributes", {}))
    merged["shopify"] = dict((primary or {}).get("shopify", {})) or merged["shopify"]
    merged["extraction_plan"] = dict((primary or {}).get("extraction_plan", {})) or {"fields": []}
    merged["confidence"] = (primary or {}).get("confidence", 0.0)
    if (primary or {}).get("error"):
        merged["error"] = (primary or {})["error"]

    f_dyn = (fallback or {}).get("dynamic_attributes", {})
    p_dyn = merged.get("dynamic_attributes", {})
    if isinstance(f_dyn, dict):
        for key, value in f_dyn.items():
            if not _normalize_text(p_dyn.get(key, "")):
                p_dyn[key] = value

    f_shop = (fallback or {}).get("shopify", {})
    p_shop = merged.get("shopify", {})
    if isinstance(f_shop, dict):
        for key, value in f_shop.items():
            if not _normalize_text(p_shop.get(key, "")):
                p_shop[key] = value

    if not merged.get("entity_type"):
        merged["entity_type"] = (fallback or {}).get("entity_type", "record")
    merged["entity_type"] = _normalize_text(merged.get("entity_type")) or "record"
    merged["shopify"]["status"] = _normalize_text(merged["shopify"].get("status", "draft")) or "draft"
    return merged


# Generic field hints for the ad-hoc, single-URL flow (Flask app / cli.py).
# This is intentionally broader than the fixed 5-field evaluation schema used
# by run_rules.py, since here we don't know the site's shape in advance.
_GENERIC_FIELD_HINTS = {
    "title": "the product's name/title",
    "description": (
        "the specific, visible on-page product description (often inside a "
        "'Description' tab or section) — NOT the generic SEO <meta name=description> "
        "tag, which is usually boilerplate repeated across many products"
    ),
    "vendor": "the brand or manufacturer",
    "sku": "a SKU, product ID or model number",
    "price": "the current price, as text",
}


def extract_product_data(page_text, page_html="", page_url=""):
    """One-shot extraction for a single page: generate a plan, apply it with
    BeautifulSoup, then ask the LLM to map the results onto Shopify fields.
    Used by the Flask app and cli.py. The evaluation pipeline (run_rules.py)
    calls rules_engine.generate_rules/apply_rules directly instead, so it can
    reuse one plan across many pages without repeating the LLM call."""
    heuristic = _heuristic_extract(page_html, page_url)
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        return _merge_primary_with_fallback(
            _empty_result("Missing GROQ_API_KEY environment variable."),
            heuristic,
        )

    client = Groq(api_key=api_key)

    try:
        plan, _usage, _elapsed = rules_engine.generate_rules(
            page_html, page_text, page_url, field_hints=_GENERIC_FIELD_HINTS
        )
    except Exception:
        plan = {"entity_type": "record", "fields": []}

    bs_fields = rules_engine.apply_rules(page_html, plan)
    if not bs_fields and isinstance(heuristic.get("dynamic_attributes"), dict):
        bs_fields = dict(heuristic["dynamic_attributes"])

    # Second LLM call: normalize the extracted values onto fixed Shopify fields.
    finalize_prompt = f"""
You are given:
1) A page-analysis extraction plan.
2) Field values extracted by BeautifulSoup using that plan.
3) Page context.

Return valid JSON only, with this exact structure:
{{
  "entity_type": "record",
  "dynamic_attributes": {{"field": "value"}},
  "shopify": {{
    "title": "",
    "body_html": "",
    "vendor": "",
    "variant_sku": "",
    "variant_price": "",
    "status": "draft"
  }},
  "confidence": 0.0
}}

Rules:
- Keep all extracted fields in dynamic_attributes.
- Do not invent values; unknown => "".
- Map semantically to shopify fields when possible.
- For body_html/description: if the extracted "description" value looks like generic
  boilerplate (it repeats the title/SKU/brand in a templated way, e.g. "Shop <brand>
  online for ..."), but the page text below contains a more specific, human-written
  product description (e.g. under a "Description" heading or tab), use that specific
  one instead — it is almost always more accurate than a generic SEO meta description.
- Return JSON only.

Extraction plan:
{json.dumps(plan)}

BeautifulSoup extracted fields:
{json.dumps(bs_fields)}

URL:
{page_url}

Page text (trimmed):
{page_text[:12000]}
"""

    ai_result = _empty_result()
    ai_result["extraction_plan"] = plan
    try:
        raw_final = _call_llm(client, finalize_prompt, temperature=0.1)
        parsed = _safe_json_load(raw_final, {})
        if isinstance(parsed, dict):
            ai_result["entity_type"] = _normalize_text(parsed.get("entity_type", "record")) or "record"
            dyn = parsed.get("dynamic_attributes", {})
            ai_result["dynamic_attributes"] = dyn if isinstance(dyn, dict) else {}
            shop = parsed.get("shopify", {})
            if isinstance(shop, dict):
                ai_result["shopify"]["title"] = _normalize_text(shop.get("title", ""))
                ai_result["shopify"]["body_html"] = _normalize_text(shop.get("body_html", ""))
                ai_result["shopify"]["vendor"] = _normalize_text(shop.get("vendor", ""))
                ai_result["shopify"]["variant_sku"] = _normalize_text(shop.get("variant_sku", ""))
                ai_result["shopify"]["variant_price"] = _normalize_text(shop.get("variant_price", ""))
                ai_result["shopify"]["status"] = _normalize_text(shop.get("status", "draft")) or "draft"
            ai_result["confidence"] = parsed.get("confidence", 0.0)
    except Exception as exc:
        ai_result["error"] = f"AI finalization failed: {exc}"

    # Merge deterministic BeautifulSoup values into final output.
    for key, value in bs_fields.items():
        if not _normalize_text(ai_result["dynamic_attributes"].get(key, "")):
            ai_result["dynamic_attributes"][key] = value

    # Semantic backfill for Shopify mapping from dynamic attributes.
    dyn = ai_result["dynamic_attributes"]
    if not ai_result["shopify"]["title"]:
        ai_result["shopify"]["title"] = _clean_title(dyn.get("title") or dyn.get("name") or "")
    if not ai_result["shopify"]["body_html"]:
        ai_result["shopify"]["body_html"] = _normalize_text(
            dyn.get("description") or dyn.get("details") or dyn.get("summary") or ""
        )
    if not ai_result["shopify"]["vendor"]:
        ai_result["shopify"]["vendor"] = _normalize_text(
            dyn.get("vendor") or dyn.get("brand") or dyn.get("manufacturer") or ""
        )
    if not ai_result["shopify"]["variant_sku"]:
        ai_result["shopify"]["variant_sku"] = _normalize_text(
            dyn.get("sku") or dyn.get("upc") or dyn.get("product_id") or ""
        )
    if not ai_result["shopify"]["variant_price"]:
        ai_result["shopify"]["variant_price"] = _normalize_text(
            dyn.get("price") or dyn.get("amount") or dyn.get("cost") or ""
        )

    # The heuristic's description search specifically targets a narrow
    # "Description"-labeled block (see _find_description_block) and is more
    # reliable than a CSS selector the LLM wrote on the fly, which can grab a
    # wider wrapper (e.g. a details+description tab container). When the
    # heuristic found such a specific block, prefer it outright.
    if heuristic.get("description_is_specific"):
        specific_desc = _normalize_text(heuristic["shopify"]["body_html"])
        if specific_desc:
            ai_result["shopify"]["body_html"] = specific_desc
            ai_result["dynamic_attributes"]["description"] = specific_desc

    # Same idea for title: some sites share one generic og:title across many
    # pages while the <h1> is the real, specific product name.
    if heuristic.get("title_is_specific"):
        specific_title = _normalize_text(heuristic["shopify"]["title"])
        if specific_title:
            ai_result["shopify"]["title"] = specific_title
            ai_result["dynamic_attributes"]["title"] = specific_title

    ai_result["extraction_plan"] = plan
    return _merge_primary_with_fallback(ai_result, heuristic)
