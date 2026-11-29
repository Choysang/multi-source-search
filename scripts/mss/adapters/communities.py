"""Public community adapters: Stack Exchange, Hacker News and Discourse."""

import html
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from ..core import RetrievalError, page_from_cursor, result, source_config

SUPPORTED = {
    "stack_exchange": {"search.questions", "read.question", "list.answers", "list.comments"},
    "hacker_news": {"search.stories", "read.item", "list.comments"},
    "discourse": {"search.topics", "read.topic", "list.posts"},
}


def clean(text):
    return html.unescape(re.sub(r"<[^>]+>", " ", text or "")).strip()[:12000]


def unix_time(value):
    if not value:
        return None
    try:
        return datetime.fromtimestamp(int(value), timezone.utc).isoformat()
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def stack(client, config, action, target, limit, cursor=None, **_):
    cfg = source_config(config, "stack_exchange")
    site = cfg.get("site", "stackoverflow")
    if not re.fullmatch(r"[a-z0-9.-]+", site):
        raise RetrievalError("invalid_config", "Invalid Stack Exchange site")
    page = page_from_cursor(cursor)
    params = {"site": site, "page": page, "pagesize": min(limit, 100)}
    if action == "search.questions":
        path = "search/advanced"
        params.update({"q": target, "order": "desc", "sort": "relevance"})
    else:
        params["filter"] = "withbody"
        match = re.search(r"/(?:questions|q)/(\d+)", urlsplit(target).path)
        if not match:
            raise RetrievalError("invalid_target", "Expected a Stack Exchange question URL")
        ident = match.group(1)
        path = f"questions/{ident}" + ("/answers" if action == "list.answers" else "/comments" if action == "list.comments" else "")
    data, _ = client.json(f"https://api.stackexchange.com/2.3/{path}", params=params)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise RetrievalError("invalid_response", "Stack Exchange returned an unexpected shape")
    items = []
    for row in data["items"]:
        kind = "answer" if row.get("answer_id") else "comment" if row.get("comment_id") else "question"
        ident = row.get(f"{kind}_id")
        items.append({"id": str(ident) if ident is not None else None, "url": row.get("link") or (target if action != "search.questions" else None),
                      "title": html.unescape(row.get("title", "")), "text": clean(row.get("body")),
                      "author": (row.get("owner") or {}).get("display_name"), "published_at": unix_time(row.get("creation_date")),
                      "kind": kind, "parent_id": str(row.get("question_id")) if kind != "question" and row.get("question_id") else None})
    more = bool(data.get("has_more"))
    return result("stack_exchange", "stack_exchange_api", action, items=items, scope="site_public", has_more=more,
                  next_cursor=str(page + 1) if more else None, relation=action.split(".")[1] if action.startswith("list.") else None)


def hn(client, config, action, target, limit, cursor=None, **_):
    base = "https://hacker-news.firebaseio.com/v0/item"
    if action == "search.stories":
        page = int(cursor) if cursor and cursor.isdigit() else 0
        data, _ = client.json("https://hn.algolia.com/api/v1/search", params={"query": target, "tags": "story", "hitsPerPage": limit, "page": page})
        if not isinstance(data, dict) or not isinstance(data.get("hits"), list):
            raise RetrievalError("invalid_response", "HN search returned an unexpected shape")
        items = [{"id": str(row.get("objectID")), "url": f"https://news.ycombinator.com/item?id={row.get('objectID')}",
                  "title": row.get("title"), "text": clean(row.get("story_text")), "author": row.get("author"),
                  "published_at": row.get("created_at"), "kind": "story", "parent_id": None, "external_url": row.get("url")}
                 for row in data["hits"]]
        more = page + 1 < data.get("nbPages", 0)
        return result("hacker_news", "algolia_hn_search", action, items=items, scope="search_index", has_more=more, next_cursor=str(page + 1) if more else None)
    from urllib.parse import parse_qs
    value = parse_qs(urlsplit(target).query).get("id", [target])[0]
    if not value.isdigit():
        raise RetrievalError("invalid_target", "Expected an HN item ID or URL")
    data, _ = client.json(f"{base}/{value}.json")
    if not isinstance(data, dict):
        raise RetrievalError("not_found", "HN item is unavailable")
    def item(row):
        return {"id": str(row.get("id")), "url": f"https://news.ycombinator.com/item?id={row.get('id')}",
                "title": row.get("title"), "text": clean(row.get("text")), "author": row.get("by"),
                "published_at": unix_time(row.get("time")), "kind": row.get("type"),
                "parent_id": str(row["parent"]) if row.get("parent") else None}
    if action == "read.item":
        return result("hacker_news", "hacker_news_official_api", action, items=[item(data)], scope="public", has_more=False)
    kids = data.get("kids") or []
    offset = int(cursor) if cursor and cursor.isdigit() else 0
    items, errors, consumed = [], 0, 0
    for child in kids[offset:offset + limit]:
        try:
            row, _ = client.json(f"{base}/{child}.json")
            consumed += 1
            if isinstance(row, dict) and not row.get("deleted"):
                items.append(item(row))
        except RetrievalError:
            errors += 1
            break
    more = offset + consumed < len(kids)
    return result("hacker_news", "hacker_news_official_api", action, items=items, relation="comments", scope="direct_children",
                  has_more=more, next_cursor=str(offset + consumed) if more else None,
                  status="partial" if errors else "ok", error="Some comments could not be read" if errors else None)


def _discourse_cursor(cursor):
    if cursor is None:
        return 1, 0
    # Preserve the previous numeric page cursor while exposing an offset for
    # results left on that same upstream page.
    match = re.fullmatch(r"(\d+)(?::(\d+))?", cursor)
    if not match:
        raise RetrievalError("invalid_cursor", "Expected a Discourse page:offset cursor")
    page, offset = int(match.group(1)), int(match.group(2) or 0)
    if not 1 <= page <= 1000 or offset > 10000:
        raise RetrievalError("invalid_cursor", "Discourse page or offset is out of range")
    return page, offset


def _discourse_origin(parsed):
    try:
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None or parsed.password is not None:
            return None
        port = parsed.port
        return parsed.scheme, parsed.hostname.lower(), port if port is not None else (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return None


def discourse(client, config, action, target, limit, cursor=None, **_):
    cfg = source_config(config, "discourse")
    base = cfg.get("base_url", "")
    if not base:
        raise RetrievalError("not_configured", "Discourse instance URL is missing", "Set sources.discourse.base_url")
    if not isinstance(base, str):
        raise RetrievalError("invalid_config", "Discourse instance URL must be a string")
    base = base.rstrip("/")
    try:
        base_parts = urlsplit(base)
    except ValueError as exc:
        raise RetrievalError("invalid_config", "Invalid Discourse instance URL") from exc
    if _discourse_origin(base_parts) is None or base_parts.query or base_parts.fragment:
        raise RetrievalError("invalid_config", "Invalid Discourse instance URL")
    from ..core import env_value
    key = env_value(cfg.get("api_key_env"))
    username = cfg.get("api_username")
    headers = {"Api-Key": key, "Api-Username": username} if key and username else {}
    if action == "search.topics":
        page, offset = _discourse_cursor(cursor)
        data, _ = client.json(f"{base}/search.json", params={"q": target, "page": page}, headers=headers)
        rows = data.get("posts") if isinstance(data, dict) else None
        topic_rows = data.get("topics") if isinstance(data, dict) else None
        if (not isinstance(rows, list) or not isinstance(topic_rows, list)
                or any(not isinstance(p, dict) or any(p.get(k) is None for k in ("id", "topic_id", "post_number")) for p in rows)):
            raise RetrievalError("invalid_response", "Discourse search returned an unexpected shape")
        if offset and offset >= len(rows):
            raise RetrievalError("invalid_cursor", "Search page changed or offset is outside the page")
        topics = {t.get("id"): t for t in topic_rows if isinstance(t, dict)}
        selected = rows[offset:offset + limit]
        items = [{"id": str(p.get("id")), "url": f"{base}/t/{p.get('topic_id')}/{p.get('post_number')}",
                  "title": topics.get(p.get("topic_id"), {}).get("title"), "text": clean(p.get("blurb")),
                  "author": p.get("username"), "published_at": p.get("created_at"), "kind": "post", "parent_id": None,
                  "topic_id": str(p.get("topic_id")), "post_number": p.get("post_number")} for p in selected]
        local_more = offset + len(selected) < len(rows)
        grouped = data.get("grouped_search_result") or {}
        upstream_more = grouped.get("more_full_page_results") if isinstance(grouped, dict) else None
        more = True if local_more else upstream_more if isinstance(upstream_more, bool) else None
        next_cursor = f"{page}:{offset + len(selected)}" if local_more else f"{page + 1}:0" if more and page < 1000 else None
        return result("discourse", "discourse_api", action, items=items, scope="instance_search",
                      has_more=more, next_cursor=next_cursor)
    try:
        parsed = urlsplit(target)
    except ValueError as exc:
        raise RetrievalError("invalid_target", "Expected a topic URL on the configured Discourse instance") from exc
    base_path = base_parts.path.rstrip("/")
    path = parsed.path
    if base_path and path.startswith(base_path + "/"):
        path = path[len(base_path):]
    elif base_path:
        path = ""
    match = re.fullmatch(r"/t/(?:(?!\d+(?:/|$))[^/]+/)?(\d+)(?:/\d+)?/?", path)
    if not match or _discourse_origin(parsed) != _discourse_origin(base_parts):
        raise RetrievalError("invalid_target", "Expected a topic URL on the configured Discourse instance")
    ident = match.group(1)
    page, offset = _discourse_cursor(cursor) if action == "list.posts" else (1, 0)
    params = {"page": page} if action == "list.posts" else None
    data, _ = client.json(f"{base}/t/{ident}.json", params=params, headers=headers)
    stream = data.get("post_stream") if isinstance(data, dict) else None
    if not isinstance(data, dict) or str(data.get("id")) != ident or not isinstance(stream, dict):
        raise RetrievalError("invalid_response", "Discourse returned a different topic or an unexpected shape")
    rows = stream.get("posts")
    if not isinstance(rows, list) or any(not isinstance(p, dict) or p.get("id") is None or p.get("post_number") is None for p in rows):
        raise RetrievalError("invalid_response", "Discourse topic posts have an unexpected shape")
    if offset and offset >= len(rows):
        raise RetrievalError("invalid_cursor", "Topic page changed or offset is outside the page")
    post_ids = {str(p["post_number"]): str(p["id"]) for p in rows}
    selected = rows[:1] if action == "read.topic" else rows[offset:offset + limit]
    items = [{"id": str(p.get("id")), "url": f"{base}/t/{ident}/{p.get('post_number')}", "title": data.get("title"),
              "text": clean(p.get("cooked")), "author": p.get("username"), "published_at": p.get("created_at"),
              "kind": "post", "topic_id": ident, "post_number": p.get("post_number"),
              "reply_to_post_number": p.get("reply_to_post_number"),
              "parent_id": post_ids.get(str(p.get("reply_to_post_number"))) if p.get("reply_to_post_number") else None} for p in selected]
    local_more = action == "list.posts" and offset + len(selected) < len(rows)
    more, next_cursor = (True, f"{page}:{offset + len(selected)}") if local_more else (None, None)
    stream_ids = stream.get("stream")
    if action == "list.posts" and not local_more and isinstance(stream_ids, list):
        ids = [str(value) for value in stream_ids]
        row_ids = [str(p["id"]) for p in rows]
        total = data.get("posts_count")
        complete_stream = isinstance(total, int) and total <= len(ids)
        if not row_ids and not ids and complete_stream:
            more = False
        elif row_ids and all(value in ids for value in row_ids):
            positions = [ids.index(value) for value in row_ids]
            if positions == list(range(positions[0], positions[0] + len(positions))):
                more = True if positions[-1] < len(ids) - 1 else False if complete_stream else None
                if more and page < 1000:
                    next_cursor = f"{page + 1}:0"
    # Stream and search pages can change between requests; unknown parents are
    # left null instead of confusing post numbers with global post IDs.
    return result("discourse", "discourse_api", action, items=items, relation="posts" if action == "list.posts" else None,
                  scope="instance_visible", has_more=more, next_cursor=next_cursor)
