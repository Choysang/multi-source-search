"""Structured World Bank indicator series, separate from web or post search."""

import re
from urllib.parse import quote, urlencode

from ..core import RetrievalError, page_from_cursor, result

SUPPORTED = {"query.indicator_series", "list.countries"}


def _countries(client, source, target, limit, cursor):
    if not isinstance(target, str) or not re.fullmatch(r"[A-Za-z0-9]{2,3}", target):
        raise RetrievalError("invalid_target", "Provide all or one World Bank country or aggregate code")
    page = page_from_cursor(cursor)
    endpoint = "https://api.worldbank.org/v2/country"
    if target.lower() != "all":
        endpoint += "/" + target.upper()
    data, _ = client.json(endpoint, params={"format": "json", "per_page": limit, "page": page}, same_origin=True)
    if not isinstance(data, list) or len(data) != 2 or not isinstance(data[0], dict):
        raise RetrievalError("invalid_response", "World Bank country catalog returned an unexpected shape")
    metadata, rows = data
    rows = [] if rows is None else rows
    try:
        current, pages, total = int(metadata["page"]), int(metadata["pages"]), int(metadata["total"])
    except (KeyError, TypeError, ValueError) as exc:
        raise RetrievalError("invalid_response", "World Bank country pagination metadata is invalid") from exc
    expected_rows = min(limit, max(total - (page - 1) * limit, 0))
    if (not isinstance(rows, list) or len(rows) != expected_rows or current != page or pages < 0 or total < 0):
        raise RetrievalError("invalid_response", "World Bank country page is incomplete or inconsistent")
    items = []
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                or not re.fullmatch(r"[A-Za-z0-9]{2,3}", row["id"]) or not isinstance(row.get("name"), str)):
            raise RetrievalError("invalid_response", "World Bank country has an invalid identifier or name")
        region = row.get("region") if isinstance(row.get("region"), dict) else {}
        income = row.get("incomeLevel") if isinstance(row.get("incomeLevel"), dict) else {}
        code = row["id"]
        items.append({"id": code, "url": f"https://api.worldbank.org/v2/country/{code}?format=json",
                      "title": row["name"], "text": None, "author": "World Bank", "published_at": None,
                      "kind": "country_or_aggregate", "parent_id": None, "code2": row.get("iso2Code") or None,
                      "region_id": region.get("id"), "region_name": region.get("value"),
                      "income_level": income.get("value"), "capital_city": row.get("capitalCity") or None})
    more = current < pages
    return result(source, "world_bank_indicators_api_v2", "list.countries", items=items,
                  scope="country_and_aggregate_catalog", relation="countries", has_more=more,
                  next_cursor=str(current + 1) if more else None)


def world_bank(client, config, action, target, limit, cursor=None, country=None,
               start_year=None, end_year=None, **_):
    if action == "list.countries":
        return _countries(client, "world_bank", target, limit, cursor)
    if not country or not re.fullmatch(r"[A-Za-z0-9]{2,3}", country):
        raise RetrievalError("invalid_request", "Provide one two- or three-character World Bank country or aggregate code")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", target):
        raise RetrievalError("invalid_target", "Provide an exact World Bank indicator code")
    if (start_year is None) != (end_year is None):
        raise RetrievalError("invalid_request", "Specify both start and end year, or neither")
    if start_year is not None and not (1 <= start_year <= end_year <= 9999):
        raise RetrievalError("invalid_request", "Invalid observation year range")
    page = page_from_cursor(cursor)
    params = {"format": "json", "per_page": limit, "page": page}
    if start_year is not None:
        params["date"] = f"{start_year}:{end_year}"
    endpoint = f"https://api.worldbank.org/v2/country/{country.upper()}/indicator/{quote(target, safe='.-_')}"
    data, _ = client.json(endpoint, params=params)
    if not isinstance(data, list) or len(data) != 2 or not isinstance(data[0], dict):
        raise RetrievalError("invalid_response", "World Bank rejected the request or returned an unexpected shape")
    metadata, rows = data
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        raise RetrievalError("invalid_response", "World Bank observations are not a list")
    source_url = f"https://data.worldbank.org/indicator/{quote(target, safe='.-_')}?" + urlencode({"locations": country.upper()})
    items = [{"id": None, "url": source_url, "title": (row.get("indicator") or {}).get("value"),
              "text": None, "author": "World Bank", "published_at": None,
              "kind": "indicator_observation", "parent_id": None,
              "indicator_code": (row.get("indicator") or {}).get("id") or target,
              "country_code": row.get("countryiso3code") or (row.get("country") or {}).get("id"),
              "country_name": (row.get("country") or {}).get("value"), "period": row.get("date"),
              "value": row.get("value"), "unit": row.get("unit") or None,
              "observation_status": row.get("obs_status") or None} for row in rows]
    try:
        current, pages = int(metadata.get("page", page)), int(metadata.get("pages", 0))
    except (TypeError, ValueError) as exc:
        raise RetrievalError("invalid_response", "World Bank pagination metadata is invalid") from exc
    more = current < pages
    return result("world_bank", "world_bank_indicators_api_v2", action, items=items, scope="indicator_series",
                  has_more=more, next_cursor=str(current + 1) if more else None)
