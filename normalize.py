"""Small, deterministic normalization helpers shared by run_rules, evaluate and validator.

Keeping these in one place means the same raw text is always turned into the
same comparable value, no matter which script is doing the comparing.
"""

import re
from urllib.parse import urljoin, urlparse

CURRENCY_SYMBOLS = {
    "$": "USD",
    "£": "GBP",
    "€": "EUR",
    "¥": "JPY",
    "₹": "INR",
    "₨": "PKR",
    "Rs": "PKR",
    "Rs.": "PKR",
}

IN_STOCK_HINTS = ["in stock", "in-stock", "add to cart", "add to bag", "available", "buy now"]
OUT_OF_STOCK_HINTS = ["out of stock", "out-of-stock", "sold out", "unavailable", "notify me", "pre-order"]

NAV_WORDS = {
    "home", "menu", "cart", "login", "sign in", "sign up", "search",
    "404", "page not found", "skip to content", "my account", "wishlist",
}


def normalize_text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def normalize_price(value):
    """Return a float, or None if no number could be found."""
    text = normalize_text(value)
    if not text:
        return None
    text = text.replace(",", "")
    match = re.search(r"\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def normalize_currency(value):
    text = normalize_text(value)
    if not text:
        return ""
    if text in CURRENCY_SYMBOLS:
        return CURRENCY_SYMBOLS[text]
    for symbol, code in CURRENCY_SYMBOLS.items():
        if symbol in text:
            return code
    letters = re.sub(r"[^A-Za-z]", "", text)
    if 2 <= len(letters) <= 3:
        return letters.upper()
    return text.lower()


def normalize_availability(value):
    text = normalize_text(value).lower()
    if not text:
        return ""
    if text in {"in_stock", "out_of_stock"}:
        return text
    for hint in OUT_OF_STOCK_HINTS:
        if hint in text:
            return "out_of_stock"
    for hint in IN_STOCK_HINTS:
        if hint in text:
            return "in_stock"
    return ""


def normalize_image_url(value, page_url=""):
    text = normalize_text(value)
    if not text:
        return ""
    if page_url and not urlparse(text).netloc:
        text = urljoin(page_url, text)
    return text


def is_valid_absolute_url(value):
    text = normalize_text(value)
    if not text:
        return False
    parsed = urlparse(text)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def looks_like_nav_text(value):
    text = normalize_text(value).lower()
    if not text:
        return False
    return any(word in text for word in NAV_WORDS)
