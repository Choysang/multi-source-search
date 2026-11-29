"""FRED series discovery and observation retrieval using a user-provided API key."""

import re
from urllib.parse import urlsplit

from ..core import RetrievalError, env_value, result, source_config


def _series_id(target):
    parsed = urlsplit(target)
    if parsed.hostname:
        if parsed.hostname.lower() != "fred.stlouisfed.org" or not parsed.path.startswith("/series/"):
            raise RetrievalError("invalid_target", "Expected a FRED series URL")
        ident = parsed.path[len("/series/"):].strip("/")
    else:
        ident = target
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", ident):
        raise RetrievalError("invalid_target", "Expected a FRED series ID")
    return ident


def _series(row):
    ident = row.get("id")
    if not ident:
        raise RetrievalError("invalid_response", "FRED series lacks an ID")
    return {"id": ident, "url": f"https://fred.stlouisfed.org/series/{ident}", "title": row.get("title"),
            "text": row.get("notes"), "author": None, "published_at": None, "kind": "indicator_series",
            "parent_id": None, "units": row.get("units"), "frequency": row.get("frequency"),
            "updated_at": row.get("last_updated"), "observation_start": row.get("observation_start"),
            "observation_end": row.get("observation_end")}


def run(client, config, source, action, target, limit, cursor=None, **_):
    key = env_value(source_config(config, "fred").get("api_key_env", "FRED_API_KEY"))
    if not key:
        raise RetrievalError("not_configured", "FRED API key is not configured", "Set FRED_API_KEY in the environment")
    if cursor is not None and (not cursor.isdigit() or int(cursor) > 1_000_000):
        raise RetrievalError("invalid_cursor", "Expected a numeric result offset")
    offset = int(cursor) if cursor else 0
    params = {"api_key": key, "file_type": "json"}
    base = "https://api.stlouisfed.org/fred/series"
    if action == "search.series":
        endpoint = base + "/search"
        params.update({"search_text": target, "limit": limit, "offset": offset})
        field, scope = "seriess", "series_metadata_search"
    else:
        ident = _series_id(target)
        params["series_id"] = ident
        endpoint = base + "/observations" if action == "list.observations" else base
        field = "observations" if action == "list.observations" else "seriess"
        scope = "series_observations" if action == "list.observations" else "series_metadata"
        if action == "list.observations":
            params.update({"limit": limit, "offset": offset})
    data, _ = client.json(endpoint, params=params)
    rows = data.get(field) if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise RetrievalError("invalid_response", "FRED returned an unexpected response")
    if action == "list.observations":
        items = [{"id": f"{ident}:{x.get('date')}", "url": f"https://fred.stlouisfed.org/series/{ident}",
                  "title": ident, "text": None, "author": None, "published_at": None,
                  "kind": "indicator_observation", "parent_id": ident, "observation_date": x.get("date"),
                  "value": None if x.get("value") == "." else x.get("value"),
                  "realtime_start": x.get("realtime_start"), "realtime_end": x.get("realtime_end")} for x in rows]
    else:
        items = [_series(x) for x in rows]
    total = data.get("count")
    more = offset + len(items) < total if isinstance(total, int) and items else False if action == "read.series" else None
    return result(source, "fred_api", action, items=items, scope=scope, has_more=more,
                  next_cursor=str(offset + len(items)) if more else None)
