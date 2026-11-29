"""Instance-scoped Mastodon status and bounded thread-context reads."""

import re
from urllib.parse import urlsplit

from ..core import RetrievalError, _private_host, env_value, result, source_config
from .communities import clean


def _instance(config):
    cfg = source_config(config, "mastodon")
    base = cfg.get("base_url", "https://mastodon.social")
    if not isinstance(base, str):
        raise RetrievalError("invalid_config", "Mastodon base_url must be an HTTPS origin")
    parsed = urlsplit(base)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment or _private_host(parsed.hostname)):
        raise RetrievalError("invalid_config", "Mastodon base_url must be a public HTTPS origin")
    token = env_value(cfg.get("token_env", "MASTODON_ACCESS_TOKEN"))
    return base.rstrip("/"), {"Authorization": f"Bearer {token}"} if token else {}, parsed.hostname.lower()


def _status_id(target, host):
    parsed = urlsplit(target)
    if parsed.hostname:
        if parsed.hostname.lower() != host:
            raise RetrievalError("invalid_target", "Status URL must belong to the configured Mastodon instance")
        ident = parsed.path.rstrip("/").rsplit("/", 1)[-1]
    else:
        ident = target
    if not re.fullmatch(r"\d{1,30}", ident):
        raise RetrievalError("invalid_target", "Expected a numeric Mastodon status ID or URL")
    return ident


def _item(row):
    return {"id": row.get("id"), "url": row.get("url"), "title": None,
            "text": clean(row.get("content") or ""), "author": (row.get("account") or {}).get("acct"),
            "published_at": row.get("created_at"), "kind": "status", "parent_id": row.get("in_reply_to_id"),
            "reply_count": row.get("replies_count"), "visibility": row.get("visibility")}


def run(client, config, source, action, target, limit, cursor=None, **_):
    base, headers, host = _instance(config)
    if action == "search.statuses":
        if not headers:
            raise RetrievalError("authentication_required", "Mastodon full-text status search requires a user token and instance support",
                                 "Set a token reference only for an already authorized instance")
        if cursor is not None and (not cursor.isdigit() or int(cursor) > 10000):
            raise RetrievalError("invalid_cursor", "Expected a numeric search offset")
        offset = int(cursor) if cursor else 0
        data, _ = client.json(base + "/api/v2/search", params={"q": target, "type": "statuses", "limit": min(limit, 40), "offset": offset}, headers=headers)
        rows = data.get("statuses") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise RetrievalError("invalid_response", "Mastodon search returned an unexpected shape")
        return result(source, "mastodon_api", action, items=[_item(x) for x in rows], scope="instance_status_search",
                      has_more=None, next_cursor=str(offset + len(rows)) if rows else None,
                      hint="Full-text coverage depends on this instance's search backend")
    ident = _status_id(target, host)
    endpoint = base + "/api/v1/statuses/" + ident
    if action == "read.status":
        data, _ = client.json(endpoint, headers=headers)
        if not isinstance(data, dict) or not data.get("id"):
            raise RetrievalError("invalid_response", "Mastodon status has an unexpected shape")
        return result(source, "mastodon_api", action, items=[_item(data)], scope="instance_visible_status", has_more=False)
    if cursor is not None and (not cursor.isdigit() or int(cursor) > 100000):
        raise RetrievalError("invalid_cursor", "Expected a numeric context offset")
    offset = int(cursor) if cursor else 0
    data, _ = client.json(endpoint + "/context", headers=headers)
    rows = data.get("descendants") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise RetrievalError("invalid_response", "Mastodon context has an unexpected shape")
    items = [_item(x) for x in rows[offset:offset + limit]]
    nxt = offset + len(items)
    local_more = nxt < len(rows)
    return result(source, "mastodon_api", action, items=items, scope="instance_visible_thread_context",
                  relation="replies", has_more=True if local_more else None, next_cursor=str(nxt) if local_more else None,
                  hint="Context may be capped or still refreshing; descendants can include nested replies")
