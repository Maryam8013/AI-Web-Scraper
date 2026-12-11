"""Run the scraper from the command line, no Flask required.

Usage:
    python cli.py <url> [-o output.csv]
"""

import argparse

from dotenv import load_dotenv

from ai_engine import extract_product_data
from scraper import scrape_page
from shopify_export import to_shopify_csv

load_dotenv()


def main():
    parser = argparse.ArgumentParser(description="Scrape a single product page and export a Shopify CSV row.")
    parser.add_argument("url", help="Product page URL to scrape")
    parser.add_argument("-o", "--output", default="shopify.csv", help="Output CSV path (default: shopify.csv)")
    args = parser.parse_args()

    page = scrape_page(args.url)
    product = extract_product_data(page["text"], page["html"], args.url)
    path = to_shopify_csv(product, filename=args.output)
    print(f"Saved {path}")


if __name__ == "__main__":
    main()
