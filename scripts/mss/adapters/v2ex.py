"""V2EX's read-only public topic and reply snapshots (not keyword search)."""

import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from ..core import RetrievalError, result


def _topic(target):
    parsed = urlsplit(target)
    if parsed.hostname:
        if parsed.hostname.lower() not in {"v2ex.com", "www.v2ex.com"}:
            raise RetrievalError("invalid_target", "Expected a V2EX topic URL")
        match = re.fullmatch(r"/t/(\d+)/?", parsed.path)
        ident = match.group(1) if match else ""
    else:
        ident = target
    if not ident.isdigit():
        raise RetrievalError("invalid_target", "Expected a numeric V2EX topic ID")
    return ident


def _when(value):
    try:
        return datetime.fromtimestamp(value, timezone.utc).isoformat() if isinstance(value, (int, float)) else None
    except (ValueError, OSError, OverflowError):
        return None


def _item(row, topic=None):
    ident = row.get("id")
    parent = str(row.get("topic_id") or topic) if topic else None
    return {"id": str(ident) if ident is not None else None,
            "url": f"https://www.v2ex.com/t/{parent}" if parent else row.get("url"),
            "title": row.get("title"), "text": row.get("content"),
            "author": (row.get("member") or {}).get("username"), "published_at": _when(row.get("created")),
            "kind": "reply" if parent else "topic", "parent_id": parent,
            "reply_count": row.get("replies") if not parent else None}


def run(client, config, source, action, target, limit, cursor=None, **_):
    if cursor is not None and (not cursor.isdigit() or int(cursor) > 100000):
        raise RetrievalError("invalid_cursor", "Expected a numeric snapshot offset")
    offset = int(cursor) if cursor else 0
    base = "https://www.v2ex.com/api"
    topic = None
    if action == "list.topics":
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,50}", target):
            raise RetrievalError("invalid_target", "Expected a V2EX node name")
        endpoint, params = "/topics/show.json", {"node_name": target}
        scope = "node_recent_snapshot"
    else:
        topic = _topic(target)
        endpoint = "/topics/show.json" if action == "read.topic" else "/replies/show.json"
        params = {"id": topic} if action == "read.topic" else {"topic_id": topic}
        scope = "public_topic" if action == "read.topic" else "public_replies_snapshot"
    data, _ = client.json(base + endpoint, params=params)
    if not isinstance(data, list):
        raise RetrievalError("invalid_response", "V2EX returned an unexpected response")
    selected = data[offset:offset + limit]
    items = [_item(row, topic if action in {"list.comments", "list.replies"} else None) for row in selected]
    if action == "read.topic" and not items:
        raise RetrievalError("not_found", "V2EX topic is unavailable")
    next_offset = offset + len(items)
    more = next_offset < len(data)
    return result(source, "v2ex_public_api", action, items=items, scope=scope,
                  relation="replies" if action in {"list.comments", "list.replies"} else None,
                  has_more=more, next_cursor=str(next_offset) if more else None,
                  hint="The public endpoint returns a snapshot; it does not establish complete historical coverage" if action != "read.topic" else None)
