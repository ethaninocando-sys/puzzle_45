#!/usr/bin/env python3
"""
Product scraper: extracts product title, price, reviews (or count), and URL from an
e-commerce category page using Playwright and exports to CSV.

Target: Myprotein (US) protein list. To scrape another site, change START_URL and
the selectors in the CONFIG section below.

Run once: playwright install chromium
Then: python scrape_products.py
"""

import csv
import re
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright

# -----------------------------------------------------------------------------
# CONFIG — Change URL and selectors here to target a different e-commerce site.
# -----------------------------------------------------------------------------
BASE_URL = "https://us.myprotein.com"
# Category page with product grid. We use domcontentloaded (not networkidle)
# plus an explicit wait for product links so the script does not hang on
# slow or never-quiet networks.
START_URL = f"{BASE_URL}/nutrition/protein.list"
OUTPUT_CSV = "products.csv"
NA_VALUE = "N/A"
HEADLESS = True
GOTO_TIMEOUT_MS = 30000
CONSENT_TIMEOUT_MS = 5000
PRODUCT_WAIT_TIMEOUT_MS = 15000

# Selectors for Myprotein: product links point to /p/sports-nutrition/...;
# review count appears in a sibling link with text like "(54)". We find title
# links then derive card context for price/reviews via JS.
PRODUCT_LINK_SELECTOR = 'a[href*="/p/sports-nutrition/"]'
# Cookie consent: common button text (site may change; adjust if needed).
COOKIE_ACCEPT_SELECTORS = [
    'button:has-text("Accept all")',
    'button:has-text("Accept All")',
    'button:has-text("Accept")',
    '[data-testid="accept-cookies"]',
    'a:has-text("Accept all")',
]

CSV_HEADERS = ["Title", "Price", "Reviews", "Product URL"]


def get_text_from_element(element, selector: str, default: str = NA_VALUE) -> str:
    """
    Safe text extraction: returns text of the first child matching selector, or
    default if missing/empty. Use this for optional fields (e.g. reviews) so
    the script never crashes on missing values.
    """
    try:
        child = element.query_selector(selector)
        if child is None:
            return default
        text = (child.inner_text() or "").strip()
        return text if text else default
    except Exception:
        return default


def extract_price_and_reviews_from_card(link_handle) -> tuple[str, str]:
    """
    From a product title link, find the smallest surrounding card that
    contains both this link's text and a price, then extract price and review
    count. Ensures we don't use another product's card. Uses NA_VALUE when not found.
    """
    js = """
    (link) => {
        const linkText = (link.innerText || '').trim();
        let el = link.parentElement;
        let price = '', reviews = '';
        for (let i = 0; i < 15 && el; i++) {
            const text = el.innerText || '';
            if (linkText && text.indexOf(linkText) === -1) { el = el.parentElement; continue; }
            if (/[$£]\\d/.test(text)) {
                const priceEl = el.querySelector('[class*="price"]') || el.querySelector('[data-price]');
                if (priceEl) price = (priceEl.innerText || '').trim();
                if (!price) { const m = text.match(/[$£][\\d.,]+/); price = m ? m[0].trim() : ''; }
                const revMatch = text.match(/\\((\\d+)\\)/);
                if (revMatch) reviews = revMatch[1];
                if (price || reviews) break;
            }
            el = el.parentElement;
        }
        return { price: price || '', reviews: reviews || '' };
    }
    """
    try:
        result = link_handle.evaluate(js)
        price = (result.get("price") or "").strip() or NA_VALUE
        reviews = (result.get("reviews") or "").strip() or NA_VALUE
        return (price, reviews)
    except Exception:
        return (NA_VALUE, NA_VALUE)


def try_accept_cookies(page) -> None:
    """Click cookie consent if present; ignore if not (short timeout)."""
    for selector in COOKIE_ACCEPT_SELECTORS:
        try:
            btn = page.locator(selector).first
            if btn.is_visible(timeout=CONSENT_TIMEOUT_MS):
                btn.click(timeout=CONSENT_TIMEOUT_MS)
                print("Cookies accepted.")
                return
        except Exception:
            continue


def scrape_products() -> list[dict]:
    """Open START_URL, accept cookies, collect product rows, return list of dicts."""
    products: list[dict] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=HEADLESS)
        try:
            page = browser.new_page()
            page.set_default_timeout(GOTO_TIMEOUT_MS)
            print("Opening website...")
            # Use domcontentloaded to avoid long networkidle timeouts on dynamic sites.
            page.goto(START_URL, wait_until="domcontentloaded", timeout=GOTO_TIMEOUT_MS)
            try_accept_cookies(page)
            # Wait for product links to be in the DOM (attached); visible can fail if
            # the first match is a nav link off-screen.
            page.wait_for_selector(PRODUCT_LINK_SELECTOR, state="attached", timeout=PRODUCT_WAIT_TIMEOUT_MS)
            links = page.query_selector_all(PRODUCT_LINK_SELECTOR)
            # Collect (title, price, reviews) per URL; keep best title (longest) when duplicate URLs.
            url_to_row: dict[str, dict] = {}
            for link in links:
                href = link.get_attribute("href")
                if not href:
                    continue
                full_url = urljoin(BASE_URL, href)
                text = (link.inner_text() or "").strip()
                if re.match(r"^\(\d+\)$", text):
                    continue
                # Skip rating text (e.g. "4.48 out of 5 stars") and other non-title links.
                if re.match(r"^\d+\.?\d*\s*out of 5", text):
                    continue
                if not text or len(text) < 3:
                    continue
                if full_url in url_to_row and len(text) <= len(url_to_row[full_url]["Title"]):
                    continue
                price, reviews = extract_price_and_reviews_from_card(link)
                url_to_row[full_url] = {
                    "Title": text,
                    "Price": price,
                    "Reviews": reviews,
                    "Product URL": full_url,
                }
            for row in url_to_row.values():
                products.append(row)
                print(f"Scraped: {row['Title'][:50]}")
        finally:
            browser.close()
    return products


def write_csv(products: list[dict], path: str) -> None:
    """Write products to CSV with headers; newline='' and utf-8 per best practice."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADERS, quoting=csv.QUOTE_MINIMAL)
        writer.writeheader()
        if products:
            writer.writerows(products)
        else:
            writer.writerow({h: "No products found" for h in CSV_HEADERS})


def main() -> None:
    try:
        products = scrape_products()
        write_csv(products, OUTPUT_CSV)
        print(f"CSV saved successfully. Total products: {len(products)}")
    except TimeoutError as e:
        print(f"Timeout while loading the page. Try again or increase timeouts. {e}")
        raise
    except Exception as e:
        print(f"Error: {e}")
        raise


if __name__ == "__main__":
    main()
