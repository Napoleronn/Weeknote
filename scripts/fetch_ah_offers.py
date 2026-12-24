#!/usr/bin/env python3
"""Refresh Albert Heijn's public weekly Bonus offers for Weeknote.

The script discovers the active folder from the permanent AH folder overview,
then retrieves the corresponding public weekly offers through AH's anonymous
mobile-services endpoints. No account, personal Bonus Box, or API key is used.
"""
from __future__ import annotations

import html
import json
import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from curl_cffi import requests

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "ah-offers.json"
FOLDER_OVERVIEW = "https://www.ah.nl/bonus/folder"
API_ROOT = "https://api.ah.nl/mobile-services/"
AUTH_URL = "https://api.ah.nl/mobile-auth/v1/auth/token/anonymous"

BASE_HEADERS = {
    "x-dynatrace": "MT_3_4_772337796_1_fae7f753-3422-4a18-83c1-b8e8d21caace_0_1589_109",
    "x-application": "AHWEBSHOP",
    "user-agent": "Appie/8.8.2 Model/phone Android/7.0-API24",
    "content-type": "application/json; charset=UTF-8",
}


def fetch_folder_url(session: requests.Session, start_date: str) -> str:
    """Follow the permanent folder overview to the current weekly folder."""
    try:
        response = session.get(FOLDER_OVERVIEW, timeout=30)
        response.raise_for_status()
        match = re.search(
            r"""href\s*=\s*["']([^"']*/bonus/folder/bonus-week-\d{1,2}-\d{4}[^"']*)["']""",
            response.text,
            flags=re.IGNORECASE,
        )
        if match:
            return urljoin(FOLDER_OVERVIEW, html.unescape(match.group(1)))
    except Exception:
        # The offer API below remains authoritative; keep a predictable folder
        # link if the overview page is temporarily unavailable.
        pass

    week_date = date.fromisoformat(start_date)
    iso = week_date.isocalendar()
    return f"https://www.ah.nl/bonus/folder/bonus-week-{iso.week}-{iso.year}"


def api_json(
    session: requests.Session,
    url: str,
    *,
    headers: dict[str, str],
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    response = session.get(url, headers=headers, params=params, timeout=45)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError(f"Unexpected response from {url}: expected a JSON object")
    return payload


def product_image(product: dict[str, Any]) -> str | None:
    images = product.get("images") or product.get("image") or []
    if isinstance(images, dict):
        images = [images]
    if isinstance(images, list):
        for image in images:
            if isinstance(image, dict):
                value = image.get("url") or image.get("imageUrl")
                if value:
                    return str(value)
    return None


def first_text(*values: Any) -> str:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            for key in ("text", "description", "label", "value"):
                nested = value.get(key)
                if isinstance(nested, str) and nested.strip():
                    return nested.strip()
    return ""


def normalise_product(
    product: dict[str, Any],
    offer: dict[str, Any],
    section_name: str,
    start_date: str,
    end_date: str,
) -> dict[str, Any] | None:
    title = first_text(
        product.get("title"),
        product.get("name"),
        product.get("productName"),
        product.get("description"),
    )
    if not title:
        return None

    product_id = (
        product.get("webshopId")
        or product.get("productId")
        or product.get("product_id")
        or product.get("id")
    )
    product_url = product.get("url") or product.get("productUrl")
    if not product_url and product_id:
        product_id_text = str(product_id)
        if not product_id_text.startswith("wi"):
            product_id_text = "wi" + product_id_text
        product_url = f"https://www.ah.nl/producten/product/{product_id_text}"

    discount = product.get("discount") or product.get("bonus") or {}
    offer_text = first_text(
        offer.get("discountDescription"),
        offer.get("bonusMechanism"),
        offer.get("discountText"),
        offer.get("offerText"),
        offer.get("subtitle"),
        discount.get("text") if isinstance(discount, dict) else None,
        product.get("discountDescription"),
        product.get("bonusMechanism"),
        product.get("offerText"),
    )
    group_title = first_text(
        offer.get("segmentDescription"),
        offer.get("title"),
        offer.get("description"),
    )
    subtitle = first_text(
        product.get("subtitle"),
        product.get("unitSize"),
        product.get("salesUnitSize"),
        group_title,
    )

    return {
        "title": title,
        "subtitle": subtitle,
        "offerText": offer_text,
        "section": section_name,
        "productUrl": str(product_url) if product_url else "",
        "imageUrl": product_image(product) or "",
        "startDate": start_date,
        "endDate": end_date,
    }


def unpack_products(
    session: requests.Session,
    entries: list[dict[str, Any]],
    section_name: str,
    period_start: str,
    period_end: str,
    lookup_date: str,
    auth_headers: dict[str, str],
) -> list[dict[str, Any]]:
    products: list[dict[str, Any]] = []

    for entry in entries:
        if not isinstance(entry, dict):
            continue

        if isinstance(entry.get("product"), dict):
            item = normalise_product(
                entry["product"], entry, section_name, period_start, period_end
            )
            if item:
                products.append(item)

        group = entry.get("bonusGroup")
        if isinstance(group, dict) and group.get("id") is not None:
            payload = api_json(
                session,
                API_ROOT + "bonuspage/v1/segment",
                headers=auth_headers,
                params={
                    "date": lookup_date,
                    "segmentId": str(group["id"]),
                    "includeActivatableDiscount": "false",
                },
            )
            for product in payload.get("products", []):
                if not isinstance(product, dict):
                    continue
                # Some versions wrap products; others return product objects.
                product_data = product.get("product") if isinstance(product.get("product"), dict) else product
                item = normalise_product(
                    product_data, group, section_name, period_start, period_end
                )
                if item:
                    products.append(item)
            time.sleep(0.15)

        # Be tolerant of endpoints that return a product directly in the list.
        if "product" not in entry and "bonusGroup" not in entry and entry.get("title"):
            item = normalise_product(
                entry, entry, section_name, period_start, period_end
            )
            if item:
                products.append(item)

    return products




def fetch_graphql_offers(
    session: requests.Session,
    start_date: str,
    end_date: str,
) -> list[dict[str, Any]]:
    """Fetch national public Bonus promotions through AH's public web GraphQL API."""
    query = """
    query FetchBonusPromotions($periodStart: String, $periodEnd: String) {
      bonusPromotions(
        filterSet: WEB_BONUS_PAGE
        input: {
          periodStart: $periodStart
          periodEnd: $periodEnd
          filterUnavailableProducts: false
          forcePromotionVisibility: true
        }
      ) {
        id
        title
        promotionType
        price { now { amount } }
        product { title category }
      }
    }
    """
    headers = {
        "accept": "*/*",
        "accept-language": "nl-NL,nl;q=0.9,en-US;q=0.8,en;q=0.7",
        "client-name": "ah-bonus",
        "client-version": "3.544.16",
        "content-type": "application/json",
        "origin": "https://www.ah.nl",
        "referer": "https://www.ah.nl/bonus",
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
    }
    response = session.post(
        "https://www.ah.nl/gql",
        headers=headers,
        json={
            "operationName": "FetchBonusPromotions",
            "variables": {"periodStart": start_date, "periodEnd": end_date},
            "query": query,
        },
        timeout=45,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("errors"):
        raise RuntimeError("AH GraphQL returned errors: " + json.dumps(payload["errors"])[:800])

    promotions = (payload.get("data") or {}).get("bonusPromotions")
    if not isinstance(promotions, list):
        raise RuntimeError("AH GraphQL response did not contain bonusPromotions.")

    offers: list[dict[str, Any]] = []
    for promotion in promotions:
        if not isinstance(promotion, dict):
            continue
        products = promotion.get("product")
        if isinstance(products, dict):
            products = [products]
        if not isinstance(products, list) or not products:
            products = [{"title": promotion.get("title"), "category": ""}]
        for product in products:
            if not isinstance(product, dict):
                continue
            product_title = first_text(product.get("title"), promotion.get("title"))
            if not product_title:
                continue
            price = promotion.get("price") or {}
            now = ((price.get("now") or {}).get("amount")
                   if isinstance(price, dict) and isinstance(price.get("now"), dict)
                   else None)
            offer_parts = []
            promotion_type = first_text(promotion.get("promotionType")).lower()
            # The WEB_BONUS_PAGE feed also includes Gall, Etos, and delivery
            # incentives. Weeknote is comparing supermarket grocery offers.
            if promotion_type not in {"national", "ahonline"}:
                continue
            if promotion_type == "national":
                offer_parts.append("AH Bonus")
            elif promotion_type == "ahonline":
                offer_parts.append("AH online")
            if now is not None:
                offer_parts.append("€" + str(now))
            offers.append({
                "title": product_title,
                "subtitle": first_text(product.get("category")),
                "offerText": " · ".join(offer_parts),
                "section": "AH online" if promotion_type == "ahonline" else "AH Bonus",
                "productUrl": "",
                "imageUrl": "",
                "startDate": start_date,
                "endDate": end_date,
                "promotionId": str(promotion.get("id") or ""),
            })
    if not offers:
        raise RuntimeError("AH GraphQL returned no national Bonus products.")
    return offers


def offers_from_initial_state(html_text: str, start_date: str = "", end_date: str = "") -> list[dict[str, Any]]:
    """Fallback for the public AH Bonus page's server-rendered offer state."""
    for script_match in re.finditer(r"<script\b[^>]*>(.*?)</script\s*>", html_text, flags=re.IGNORECASE | re.DOTALL):
        script_text = html.unescape(script_match.group(1)).strip()
        state_match = re.match(
            r"window\.__INITIAL_STATE__\s*=\s*(.*?);?\s*$",
            script_text,
            flags=re.DOTALL,
        )
        if not state_match:
            continue
        json_text = state_match.group(1).strip().rstrip(";")
        json_text = re.sub(r":undefined(?=[,}])", ':"undefined"', json_text)
        state = json.loads(json_text)
        collections = state.get("collections", [])
        if isinstance(collections, dict):
            collections = list(collections.values())
        candidates = []
        if isinstance(collections, list):
            if len(collections) > 13 and isinstance(collections[13], dict):
                candidates = collections[13].get("items", [])
            if not candidates:
                for collection in collections:
                    if isinstance(collection, dict):
                        candidates.extend(collection.get("items", []))

        results = []
        for offer in candidates:
            if not isinstance(offer, dict):
                continue
            title = first_text(offer.get("title"), offer.get("name"))
            if not title:
                continue
            price = offer.get("price") or {}
            offer_text = first_text(
                offer.get("discountDescription"),
                offer.get("bonusMechanism"),
                offer.get("subtitle"),
            )
            if not offer_text and isinstance(price, dict):
                now = price.get("now")
                was = price.get("was")
                if now is not None and was is not None:
                    offer_text = f"{now} (was {was})"
                elif now is not None:
                    offer_text = str(now)
            product_ids = offer.get("productIds") or [None]
            for product_id in product_ids:
                url = ""
                if product_id:
                    product_id_text = str(product_id)
                    if not product_id_text.startswith("wi"):
                        product_id_text = "wi" + product_id_text
                    url = f"https://www.ah.nl/producten/product/{product_id_text}"
                results.append({
                    "title": title,
                    "subtitle": first_text(offer.get("subtitle")),
                    "offerText": offer_text,
                    "section": first_text(offer.get("segmentType"), "Bonus"),
                    "productUrl": url,
                    "imageUrl": "",
                    "startDate": start_date,
                    "endDate": end_date,
                })
        if results:
            return results
    return []


def get_active_period(periods: list[dict[str, Any]], today: date) -> dict[str, Any]:
    parsed: list[tuple[date, date, dict[str, Any]]] = []
    for period in periods:
        try:
            start = date.fromisoformat(period["bonusStartDate"])
            end = date.fromisoformat(period["bonusEndDate"])
            parsed.append((start, end, period))
        except (KeyError, TypeError, ValueError):
            continue

    for start, end, period in parsed:
        if start <= today <= end:
            return period

    upcoming = [row for row in parsed if row[0] > today]
    if upcoming:
        return min(upcoming, key=lambda row: row[0])[2]

    raise RuntimeError("AH did not return a current or upcoming Bonus period.")


def main() -> None:
    session = requests.Session(impersonate="chrome120")

    today = datetime.now(ZoneInfo("Europe/Amsterdam")).date()
    start_day = today.fromordinal(today.toordinal() - today.weekday())
    end_day = start_day.fromordinal(start_day.toordinal() + 6)
    start_date = start_day.isoformat()
    end_date = end_day.isoformat()
    folder_url = fetch_folder_url(session, start_date)

    all_offers: list[dict[str, Any]] = []
    source_used = ""

    # AH's anonymous web GraphQL endpoint is the first choice. It provides the
    # nationwide folder offers without requiring an account or mobile token.
    try:
        all_offers = fetch_graphql_offers(session, start_date, end_date)
        source_used = "AH public Bonus GraphQL"
    except Exception as graphql_error:
        print(f"AH GraphQL unavailable ({graphql_error}); trying mobile-services.")

    # Keep the documented anonymous mobile endpoint as a secondary source.
    if not all_offers:
        try:
            auth_response = session.post(
                AUTH_URL,
                headers=BASE_HEADERS,
                json={"clientId": "appie"},
                timeout=30,
            )
            auth_response.raise_for_status()
            token = auth_response.json().get("access_token")
            if not token:
                raise RuntimeError("AH did not return an anonymous access token.")

            auth_headers = {
                **BASE_HEADERS,
                "authorization": f"Bearer {token}",
            }
            metadata = api_json(
                session,
                API_ROOT + "bonuspage/v1/metadata",
                headers=auth_headers,
            )
            periods = metadata.get("periods", [])
            if not isinstance(periods, list) or not periods:
                raise RuntimeError("AH returned no Bonus periods.")

            period = get_active_period(periods, today)
            start_date = str(period["bonusStartDate"])
            end_date = str(period["bonusEndDate"])
            lookup_date = today.isoformat()
            if not (date.fromisoformat(start_date) <= today <= date.fromisoformat(end_date)):
                lookup_date = start_date
            folder_url = fetch_folder_url(session, start_date)

            for section in period.get("urlMetadataList", []):
                if not isinstance(section, dict) or not section.get("url"):
                    continue
                section_url = str(section["url"])
                full_url = section_url if section_url.startswith("http") else urljoin(API_ROOT, section_url.lstrip("/"))
                section_payload = api_json(session, full_url, headers=auth_headers)
                entries = section_payload.get("bonusGroupOrProducts", [])
                if not isinstance(entries, list):
                    continue
                section_name = first_text(
                    section.get("title"),
                    section.get("description"),
                    section.get("name"),
                    section_payload.get("sectionDescription"),
                    "Bonus",
                )
                all_offers.extend(
                    unpack_products(
                        session, entries, section_name, start_date, end_date,
                        lookup_date, auth_headers
                    )
                )
                time.sleep(0.15)
            source_used = "AH anonymous mobile-services"
        except Exception as mobile_error:
            print(f"AH mobile-services unavailable ({mobile_error}); trying the public Bonus page.")
            all_offers = []

    # Last fallback: extract the initial state embedded in the public Bonus page.
    if not all_offers:
        page_response = session.get("https://www.ah.nl/bonus", timeout=45)
        page_response.raise_for_status()
        all_offers = offers_from_initial_state(page_response.text, start_date, end_date)
        source_used = "AH public Bonus page"

    # Deduplicate overlapping products returned by multiple AH sections.
    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for offer in all_offers:
        key = (offer["title"].casefold(), offer["offerText"].casefold())
        unique[key] = offer

    offers = sorted(unique.values(), key=lambda item: item["title"].casefold())
    if not offers:
        raise RuntimeError(
            "No readable AH national Bonus products were found from GraphQL, "
            "mobile-services, or the public Bonus page. Previous data was not replaced."
        )

    output = {
        "status": "ok",
        "retailer": "Albert Heijn",
        "sourceUrl": FOLDER_OVERVIEW,
        "folderUrl": folder_url,
        "startDate": start_date,
        "endDate": end_date,
        "generatedAt": datetime.now(ZoneInfo("Europe/Amsterdam")).isoformat(timespec="minutes"),
        "source": source_used,
        "offerCount": len(offers),
        "offers": offers,
        "note": "Public national AH Bonus and AH online offers only. Gall, Etos, delivery incentives, and personal Bonus Box offers are excluded.",
    }

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(offers)} AH offers for {start_date} to {end_date}.")
    print(f"Source: {source_used}")
    print(f"Folder: {folder_url}")


if __name__ == "__main__":
    main()
