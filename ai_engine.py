import json
import os
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from groq import Groq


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

    og_title = soup.find("meta", attrs={"property": "og:title"})
    if og_title and og_title.get("content"):
        title = og_title.get("content")
    if not title:
        h1 = soup.find("h1")
        if h1:
            title = h1.get_text(" ", strip=True)
    if not title and soup.title and soup.title.string:
        title = soup.title.string
    title = _clean_title(title)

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
    result["shopify"]["title"] = title
    result["shopify"]["body_html"] = desc
    result["shopify"]["vendor"] = vendor
    result["shopify"]["variant_sku"] = sku
    result["shopify"]["variant_price"] = price
    result["confidence"] = 0.35
    return result


def _call_llm(client, prompt, temperature=0.1):
    completion = client.chat.completions.create(
        model="llama-3.1-8b-instant",
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature,
    )
    return completion.choices[0].message.content


def _normalize_plan(plan):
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
            elif attr == "text":
                value = _normalize_text(node.get_text(" ", strip=True))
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


def _extract_with_bs(page_html, plan):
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


def extract_product_data(page_text, page_html="", page_url=""):
    heuristic = _heuristic_extract(page_html, page_url)
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        return _merge_primary_with_fallback(
            _empty_result("Missing GROQ_API_KEY environment variable."),
            heuristic,
        )

    client = Groq(api_key=api_key)

    # Prompt 1: analyze site structure and propose extraction plan.
    plan_prompt = f"""
Analyze this webpage and infer a field extraction plan for BeautifulSoup.
Output valid JSON only.

Required JSON schema:
{{
  "entity_type": "product|article|listing|profile|record",
  "fields": [
    {{
      "name": "field_name_snake_case",
      "selectors": ["css.selector1", "css.selector2"],
      "table_headers": ["header label 1", "header label 2"],
      "regex": "optional regex with capture group for value",
      "attr": "text|content|href|src|value"
    }}
  ]
}}

Rules:
- Include only fields likely present on this page.
- Prefer robust selectors over brittle nth-child selectors.
- Include canonical product fields when present (title, description, price, sku, vendor/brand).
- Return JSON only.

URL:
{page_url}

Page text (trimmed):
{page_text[:15000]}

Page HTML (trimmed):
{page_html[:18000]}
"""

    default_plan = {"entity_type": "record", "fields": []}
    try:
        raw_plan = _call_llm(client, plan_prompt, temperature=0.0)
        plan = _normalize_plan(_safe_json_load(raw_plan, default_plan))
    except Exception:
        plan = default_plan

    bs_fields = _extract_with_bs(page_html, plan)
    if not bs_fields and isinstance(heuristic.get("dynamic_attributes"), dict):
        bs_fields = dict(heuristic["dynamic_attributes"])

    # Prompt 2: normalize final data from extracted values.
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

    ai_result["extraction_plan"] = plan
    return _merge_primary_with_fallback(ai_result, heuristic)
