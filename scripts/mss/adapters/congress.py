"""Read-only Congress.gov bill listings and bill/member metadata."""

import re
from urllib.parse import urlsplit

from ..core import RetrievalError, env_value, result, source_config


def _key(config):
    key = env_value(source_config(config, "congress_gov").get("api_key_env", "CONGRESS_API_KEY"))
    if not key:
        raise RetrievalError("not_configured", "Congress.gov API key is not configured", "Set CONGRESS_API_KEY in the environment")
    return {"X-Api-Key": key}


def _bill_path(target):
    parsed = urlsplit(target)
    if parsed.hostname:
        if parsed.hostname.lower() != "api.congress.gov":
            raise RetrievalError("invalid_target", "Expected a Congress.gov API bill URL")
        target = parsed.path.removeprefix("/v3/bill/").strip("/")
    if not re.fullmatch(r"\d{1,3}/(?:hr|s|hjres|sjres|hconres|sconres|hres|sres)/\d+", target, re.IGNORECASE):
        raise RetrievalError("invalid_target", "Expected a bill identifier like 117/hr/3076")
    return target.lower()


def _bill(row):
    congress, typ, number = row.get("congress"), row.get("type"), row.get("number")
    if not (congress and typ and number):
        raise RetrievalError("invalid_response", "Congress.gov bill metadata lacks an identifier")
    ident = f"{congress}/{str(typ).lower()}/{number}"
    latest = row.get("latestAction") or {}
    return {"id": ident, "url": row.get("url") or f"https://api.congress.gov/v3/bill/{ident}",
            "title": row.get("title"), "text": latest.get("text"), "author": None, "published_at": None,
            "kind": "bill", "parent_id": None, "introduced_date": row.get("introducedDate"),
            "latest_action_date": latest.get("actionDate"), "updated_at": row.get("updateDate")}


def run(client, config, source, action, target, limit, cursor=None, **_):
    headers = _key(config)
    base = "https://api.congress.gov/v3"
    if action == "list.bills":
        if target != "all" and (not target.isdigit() or not 1 <= int(target) <= 999):
            raise RetrievalError("invalid_target", "Expected a congress number or 'all'")
        if cursor is not None and (not cursor.isdigit() or int(cursor) > 1_000_000):
            raise RetrievalError("invalid_cursor", "Expected a numeric result offset")
        offset = int(cursor) if cursor else 0
        suffix = "" if target == "all" else "/" + target
        data, _ = client.json(base + "/bill" + suffix, params={"format": "json", "limit": limit, "offset": offset}, headers=headers)
        rows = data.get("bills") if isinstance(data, dict) else None
        pagination = data.get("pagination", {}) if isinstance(data, dict) else {}
        if not isinstance(rows, list) or not isinstance(pagination, dict):
            raise RetrievalError("invalid_response", "Congress.gov bill list has an unexpected shape")
        more = bool(pagination.get("next"))
        return result(source, "congress_api", action, items=[_bill(x) for x in rows], scope="bill_metadata_list",
                      has_more=more, next_cursor=str(offset + len(rows)) if more and rows else None)
    if action == "read.member":
        parsed = urlsplit(target)
        if parsed.hostname and parsed.hostname.lower() != "api.congress.gov":
            raise RetrievalError("invalid_target", "Expected a Congress.gov API member URL")
        ident = parsed.path.rstrip("/").rsplit("/", 1)[-1] if parsed.hostname else target
        if not re.fullmatch(r"[A-Za-z]\d{6}", ident):
            raise RetrievalError("invalid_target", "Expected a member bioguide ID")
        data, _ = client.json(f"{base}/member/{ident.upper()}", params={"format": "json"}, headers=headers)
        member = data.get("member") if isinstance(data, dict) else None
        if not isinstance(member, dict):
            raise RetrievalError("invalid_response", "Congress.gov member metadata has an unexpected shape")
        item = {"id": ident.upper(), "url": f"{base}/member/{ident.upper()}", "title": member.get("directOrderName") or member.get("fullName") or member.get("name"),
                "text": None, "author": None, "published_at": None, "kind": "member", "parent_id": None,
                "state": member.get("state"), "party": member.get("partyName"), "party_history": member.get("partyHistory")}
        return result(source, "congress_api", action, items=[item], scope="member_metadata", has_more=False)
    ident = _bill_path(target)
    data, _ = client.json(f"{base}/bill/{ident}", params={"format": "json"}, headers=headers)
    row = data.get("bill") if isinstance(data, dict) else None
    if not isinstance(row, dict):
        raise RetrievalError("invalid_response", "Congress.gov bill metadata has an unexpected shape")
    return result(source, "congress_api", action, items=[_bill(row)], scope="bill_metadata", has_more=False,
                  hint="For statutory text, follow the bill's official text-version link")
