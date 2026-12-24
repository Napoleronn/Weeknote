#!/usr/bin/env python3
"""Fetch free public weekly promotion data for Jumbo, Lidl and Aldi.

Uses PrijsProfeet's keyless public promotion endpoint. Weeknote shows a visible
attribution in its UI. No account or paid API key is needed.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from curl_cffi import requests

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "other-offers.json"
API_URL = "https://www.prijsprofeet.nl/api/v1/products/promotional/all"
USER_AGENT = "Weeknote/1.0 (https://napoleronn.github.io/Weeknote/)"
RETAILERS = {
    "jumbo": {
        "name": "Jumbo",
        "folder_url": "https://www.jumbo.com/acties/weekaanbiedingen",
    },
    "lidl": {
        "name": "Lidl",
        "folder_url": "https://www.lidl.nl/",
    },
    "aldi": {
        "name": "ALDI",
        "folder_url": "https://www.aldi.nl/folders.html",
    },
}
PAGE_SIZE = 100
MAX_PAGES = 12
LOG = logging.getLogger("weeknote-offers")


def iso_date(value: Any) -> str:
    if not value:
        return ""
    return str(value)[:10]


def request_page(
    session: requests.Session,
    retailer: str,
    page: int,
    today: date,
) -> dict[str, Any]:
    params = {
        "retailer": retailer,
        "page": page,
        "page_size": PAGE_SIZE,
        "lang": "nl",
        "min_valid_from": (today - timedelta(days=10)).isoformat(),
        "max_valid_from": (today + timedelta(days=14)).isoformat(),
    }
    for attempt in range(4):
        response = session.get(API_URL, params=params, timeout=45)
        if response.status_code in (429, 503):
            wait = response.headers.get("Retry-After")
            try:
                delay = max(2, min(60, int(wait))) if wait else 4 * (attempt + 1)
            except ValueError:
                delay = 4 * (attempt + 1)
            LOG.warning("%s page %s returned %s; retrying in %ss", retailer, page, response.status_code, delay)
            time.sleep(delay)
            continue
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("products"), list):
            raise RuntimeError(f"Unexpected promotion response for {retailer}, page {page}")
        filter_notice = payload.get("retailer_filter")
        if isinstance(filter_notice, dict) and retailer not in (filter_notice.get("applied") or []):
            raise RuntimeError(
                f"Retailer filter was not applied for {retailer}: {filter_notice}"
            )
        return payload
    raise RuntimeError(f"Could not fetch {retailer} page {page} after retries")


def normalise_product(product: dict[str, Any], retailer: str) -> dict[str, Any] | None:
    name = str(product.get("name") or "").strip()
    if not name:
        return None

    price = product.get("price")
    original_price = product.get("original_price")
    keywords = product.get("promotional_keywords") or []
    if not isinstance(keywords, list):
        keywords = [str(keywords)]
    keywords = [str(item).strip() for item in keywords if str(item).strip()]

    valid_from = iso_date(product.get("valid_from"))
    valid_until = iso_date(product.get("valid_until"))
    status = str(product.get("promotion_status") or "").lower()

    return {
        "title": name,
        "brand": str(product.get("brand") or ""),
        "subtitle": str(product.get("quantity") or ""),
        "offerText": " · ".join(keywords),
        "section": str(product.get("unified_category") or product.get("retailer_category") or ""),
        "productUrl": str(product.get("product_url") or ""),
        "imageUrl": str(product.get("image_url") or ""),
        "retailer": retailer,
        "price": price if isinstance(price, (int, float)) else None,
        "originalPrice": original_price if isinstance(original_price, (int, float)) else None,
        "discountPercentage": product.get("discount_percentage"),
        "savingsPercentage": product.get("savings_percentage"),
        "multiBuyQuantity": product.get("multi_buy_quantity"),
        "multiBuyPrice": product.get("multi_buy_price"),
        "unitPrice": product.get("unit_price"),
        "unit": str(product.get("unit") or ""),
        "quantity": str(product.get("quantity") or ""),
        "promotionType": str(product.get("promotion_type") or ""),
        "promotionStatus": status,
        "validFrom": valid_from,
        "validUntil": valid_until,
        "loyaltyPrice": product.get("loyalty_price"),
        "loyaltyProgram": str(product.get("loyalty_program") or ""),
        "onlineOnly": product.get("online_only"),
        "inStoreOnly": product.get("in_store_only"),
        "extractedAt": str(product.get("extracted_at") or ""),
    }


def fetch_retailer(
    session: requests.Session,
    retailer: str,
    today: date,
) -> dict[str, Any]:
    products: list[dict[str, Any]] = []
    first = request_page(session, retailer, 1, today)
    total = int(first.get("total") or 0)
    page_count = min(MAX_PAGES, max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE))
    pages = [first]
    for page in range(2, page_count + 1):
        pages.append(request_page(session, retailer, page, today))
        time.sleep(0.25)

    seen: set[str] = set()
    for payload in pages:
        for raw in payload.get("products", []):
            if not isinstance(raw, dict):
                continue
            status = str(raw.get("promotion_status") or "").lower()
            if status and status not in {"active", "upcoming"}:
                continue
            end_date = iso_date(raw.get("valid_until"))
            if end_date and end_date < today.isoformat():
                continue
            offer = normalise_product(raw, retailer)
            if not offer:
                continue
            identity = str(raw.get("product_id") or (
                offer["title"] + "|" + offer["validFrom"] + "|" + offer["offerText"]
            ))
            if identity in seen:
                continue
            seen.add(identity)
            products.append(offer)

    if total > PAGE_SIZE * MAX_PAGES:
        raise RuntimeError(
            f"{retailer} returned {total} offers; pagination exceeded the safety limit."
        )
    if total and not products:
        raise RuntimeError(f"{retailer} returned {total} rows but none were usable.")

    config = RETAILERS[retailer]
    dates_from = [x["validFrom"] for x in products if x["validFrom"]]
    dates_until = [x["validUntil"] for x in products if x["validUntil"]]
    generated_at = datetime.now(ZoneInfo("Europe/Amsterdam")).isoformat(timespec="minutes")

    return {
        "status": "ok",
        "retailer": config["name"],
        "retailerKey": retailer,
        "folderUrl": config["folder_url"],
        "generatedAt": generated_at,
        "offerCount": len(products),
        "offers": sorted(
            products,
            key=lambda item: (item["validFrom"], item["title"].casefold()),
        ),
        "note": "Public promotions supplied by PrijsProfeet. Offers can be active or upcoming.",
    }


def main() -> None:
    today = datetime.now(ZoneInfo("Europe/Amsterdam")).date()
    session = requests.Session(impersonate="chrome120")
    session.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    })

    previous: dict[str, Any] = {}
    if OUTPUT.exists():
        try:
            previous = json.loads(OUTPUT.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previous = {}
    stored = previous.get("retailers", {}) if isinstance(previous, dict) else {}
    results: dict[str, Any] = {}

    for retailer in RETAILERS:
        try:
            result = fetch_retailer(session, retailer, today)
            results[retailer] = result
            LOG.info("%s: saved %s offers", retailer, result["offerCount"])
        except Exception as error:
            LOG.exception("%s: refresh failed", retailer)
            old = stored.get(retailer) if isinstance(stored, dict) else None
            if isinstance(old, dict) and isinstance(old.get("offers"), list) and old["offers"]:
                stale = dict(old)
                stale["status"] = "stale"
                stale["refreshError"] = str(error)
                results[retailer] = stale
                LOG.warning("%s: retaining previous offer data", retailer)
            else:
                results[retailer] = {
                    "status": "unavailable",
                    "retailer": RETAILERS[retailer]["name"],
                    "retailerKey": retailer,
                    "folderUrl": RETAILERS[retailer]["folder_url"],
                    "generatedAt": "",
                    "offerCount": 0,
                    "offers": [],
                    "refreshError": str(error),
                }

    output = {
        "source": "PrijsProfeet",
        "sourceUrl": "https://www.prijsprofeet.nl",
        "generatedAt": datetime.now(ZoneInfo("Europe/Amsterdam")).isoformat(timespec="minutes"),
        "retailers": results,
        "note": "Free public promotion data. Visible attribution to PrijsProfeet is required.",
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    failed = [key for key, value in results.items() if value["status"] == "unavailable"]
    counts = {key: value["offerCount"] for key, value in results.items()}
    print(f"Other-retailer offers: {counts}")
    if failed:
        raise SystemExit("No previous snapshot available for: " + ", ".join(failed))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    main()
