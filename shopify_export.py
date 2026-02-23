import pandas as pd
import re


def _flatten_dict(data, parent_key="", sep="."):
    items = {}
    if isinstance(data, dict):
        for key, value in data.items():
            new_key = f"{parent_key}{sep}{key}" if parent_key else str(key)
            if isinstance(value, dict):
                items.update(_flatten_dict(value, new_key, sep=sep))
            else:
                items[new_key] = value
    return items


def _pick_by_keywords(data, keywords):
    flat = _flatten_dict(data)

    def normalize_tokens(key):
        cleaned = re.sub(r"[^a-zA-Z0-9]+", " ", str(key)).strip().lower()
        return [t for t in cleaned.split(" ") if t]

    keyword_sets = []
    for kw in keywords:
        kw_tokens = normalize_tokens(kw)
        if kw_tokens:
            keyword_sets.append(kw_tokens)

    for key, value in flat.items():
        key_tokens = normalize_tokens(key)
        if not key_tokens:
            continue

        for kw_tokens in keyword_sets:
            if len(kw_tokens) == 1:
                if kw_tokens[0] in key_tokens:
                    if value is not None and str(value).strip():
                        return str(value).strip()
            else:
                joined = " ".join(key_tokens)
                target = " ".join(kw_tokens)
                if target in joined:
                    if value is not None and str(value).strip():
                        return str(value).strip()
    return ""


def to_shopify_csv(product, filename="shopify.csv"):
    shopify = product.get("shopify", {}) if isinstance(product, dict) else {}
    dynamic = product.get("dynamic_attributes", {}) if isinstance(product, dict) else {}

    title = str(shopify.get("title", "")).strip() or _pick_by_keywords(
        dynamic, ["title", "name", "product_name", "headline"]
    )
    if not title and isinstance(product, dict):
        title = _pick_by_keywords(product, ["title", "name", "product_name", "headline"])

    price = str(shopify.get("variant_price", "")).strip() or _pick_by_keywords(
        dynamic, ["price", "amount", "cost", "sale_price", "current_price"]
    )
    if not price and isinstance(product, dict):
        price = _pick_by_keywords(product, ["price", "amount", "cost", "sale_price", "current_price"])

    brand = str(shopify.get("vendor", "")).strip() or _pick_by_keywords(
        dynamic, ["brand", "vendor", "manufacturer", "maker", "seller"]
    )
    if not brand and isinstance(product, dict):
        brand = _pick_by_keywords(product, ["brand", "vendor", "manufacturer", "maker", "seller"])

    sku = str(shopify.get("variant_sku", "")).strip() or _pick_by_keywords(
        dynamic, ["sku", "product_id", "item_number", "mpn"]
    )
    if not sku and isinstance(product, dict):
        sku = _pick_by_keywords(product, ["sku", "product_id", "item_number", "mpn"])

    description = str(shopify.get("body_html", "")).strip() or _pick_by_keywords(
        dynamic, ["description", "details", "about", "summary", "overview"]
    )
    if not description and isinstance(product, dict):
        description = _pick_by_keywords(product, ["description", "details", "about", "summary", "overview"])

    status = str(shopify.get("status", "draft")).strip() or "draft"

    if "|" in title:
        title = title.split("|")[0].strip()

    handle = title.lower() if title else ""
    handle = handle.replace("/", "-").replace(" ", "-")
    handle = re.sub(r"[^a-z0-9-]+", "", handle)
    handle = re.sub(r"-{2,}", "-", handle).strip("-")

    row = {
        "Handle": handle,
        "Title": title,
        "Body (HTML)": description,
        "Vendor": brand,
        "Variant SKU": sku,
        "Variant Price": price,
        "Status": status
    }

    # Add dynamic attributes as separate CSV columns.
    if isinstance(dynamic, dict):
        for key, value in dynamic.items():
            col = f"Attr {str(key).strip()}"
            if col not in row:
                row[col] = "" if value is None else str(value).strip()

    df = pd.DataFrame([row])

    df.to_csv(filename, index=False)

    return filename
