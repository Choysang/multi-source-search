"""Read-only Juejin public hot-list and recommended-feed snapshots."""

import json
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from ..core import RetrievalError, result

CATEGORIES = {"backend": "6809637769959178254", "frontend": "6809637767543259144",
              "android": "6809635626879549454", "ios": "6809635626661445640", "ai": "6809637773935378440"}


def _date(value):
    try:
        return datetime.fromtimestamp(int(value), timezone.utc).isoformat() if str(value).isdigit() and int(value) > 0 else None
    except (ValueError, OSError, OverflowError):
        return None


def _item(row, hot):
    info = row.get("content") if hot else (row.get("item_info") or {}).get("article_info")
    author = row.get("author") if hot else (row.get("item_info") or {}).get("author_user_info")
    counts = row.get("content_counter") if hot else info
    if not isinstance(info, dict):
        raise RetrievalError("invalid_response", "Juejin entry lacks article metadata")
    ident = str(info.get("content_id") if hot else info.get("article_id") or "")
    if not re.fullmatch(r"\d{16,20}", ident):
        raise RetrievalError("invalid_response", "Juejin article ID has an unexpected form")
    counts = counts if isinstance(counts, dict) else {}
    author = author if isinstance(author, dict) else {}
    return {"id": ident, "url": f"https://juejin.cn/post/{ident}", "title": info.get("title"),
            "text": info.get("brief") if hot else info.get("brief_content"),
            "author": author.get("name") if hot else author.get("user_name"),
            "published_at": _date(info.get("ctime")), "kind": "article", "parent_id": None,
            "views": counts.get("view") if hot else counts.get("view_count"),
            "comment_count": counts.get("comment_count")}


def run(client, config, source, action, target, limit, cursor=None, parent_id=None, **_):
    headers = {"User-Agent": "multi-source-search/1.0 (read-only)", "Accept": "application/json"}
    if action == "list.replies":
        if not re.fullmatch(r"\d{1,20}", str(parent_id or "")):
            raise RetrievalError("invalid_request", "Embedded replies require a parent comment ID")
        match = re.fullmatch(r"(\d{1,100}):([1-9]\d{0,2}):(\d{1,4})", cursor or "")
        if not match or int(match.group(2)) > 100:
            raise RetrievalError("invalid_cursor", "Use the parent comment's reply_cursor")
        page_cursor, page_size, reply_offset = match.group(1), int(match.group(2)), int(match.group(3))
    elif cursor is not None and (not cursor.isdigit() or len(cursor) > 100):
        raise RetrievalError("invalid_cursor", "Expected a numeric feed cursor")
    if action in {"list.comments", "list.replies"}:
        parsed = urlsplit(target)
        if parsed.hostname:
            if parsed.hostname.lower() != "juejin.cn":
                raise RetrievalError("invalid_target", "Expected a juejin.cn article URL")
            match = re.fullmatch(r"/post/(\d{16,20})/?", parsed.path)
            ident = match.group(1) if match else ""
        else:
            ident = target
        if not re.fullmatch(r"\d{16,20}", ident):
            raise RetrievalError("invalid_target", "Expected a Juejin article ID")
        page_cursor = page_cursor if action == "list.replies" else cursor or "0"
        page_size = page_size if action == "list.replies" else limit
        body = json.dumps({"item_id": ident, "item_type": 2, "cursor": page_cursor,
                           "limit": page_size, "client_type": 2608}).encode("utf-8")
        headers["Content-Type"] = "application/json"
        data, _ = client.json("https://api.juejin.cn/interact_api/v1/comment/list", data=body, headers=headers)
        rows = data.get("data") if isinstance(data, dict) else None
        more = data.get("has_more") if isinstance(data, dict) else None
        nxt = data.get("cursor") if isinstance(data, dict) else None
        if (not isinstance(data, dict) or data.get("err_no") != 0 or not isinstance(rows, list)
                or len(rows) > page_size or not isinstance(more, bool)
                or (more and (not isinstance(nxt, str) or not nxt.isdigit() or nxt == page_cursor))):
            raise RetrievalError("invalid_response", "Juejin comments have an unexpected shape")
        if action == "list.replies":
            node = next((row for row in rows if isinstance(row, dict)
                         and isinstance(row.get("comment_info"), dict)
                         and str(row["comment_info"].get("comment_id")) == str(parent_id)), None)
            if node is None:
                raise RetrievalError("not_found", "Parent comment is not present on this comment page")
            replies = node.get("reply_infos")
            if not isinstance(replies, list):
                raise RetrievalError("invalid_response", "Juejin embedded replies are unavailable")
            if reply_offset > len(replies):
                raise RetrievalError("invalid_cursor", "Reply offset is beyond this embedded preview")
            items = []
            for row in replies[reply_offset:reply_offset + limit]:
                info = row.get("reply_info") if isinstance(row, dict) else None
                user = row.get("user_info") if isinstance(row, dict) else None
                if (not isinstance(info, dict) or not info.get("reply_id")
                        or str(info.get("reply_comment_id")) != str(parent_id)
                        or (info.get("item_id") is not None and str(info["item_id"]) != ident)):
                    raise RetrievalError("invalid_response", "Juejin reply does not match the requested comment or article")
                reply_to = info.get("reply_to_reply_id")
                reply_to = str(reply_to) if reply_to is not None else None
                actual_parent = str(parent_id) if reply_to == "0" else reply_to if reply_to and reply_to.isdigit() else None
                items.append({"id": str(info["reply_id"]), "url": f"https://juejin.cn/post/{ident}",
                              "title": None, "text": info.get("reply_content"),
                              "author": user.get("user_name") if isinstance(user, dict) else None,
                              "published_at": _date(info.get("ctime")), "kind": "reply", "parent_id": actual_parent,
                              "thread_id": str(parent_id)})
            end = reply_offset + len(items)
            preview_remaining = end < len(replies)
            reply_count = node["comment_info"].get("reply_count")
            known_empty = ((isinstance(reply_count, int) and not isinstance(reply_count, bool) and reply_count == 0)
                           or (isinstance(reply_count, str) and reply_count.isdigit() and int(reply_count) == 0))
            unavailable = not replies and not known_empty
            return result(source, "juejin_public_site_api", action, items=items, relation="replies",
                          status="partial" if unavailable else "ok", scope="embedded_reply_preview",
                          has_more=True if preview_remaining else None,
                          next_cursor=f"{page_cursor}:{page_size}:{end}" if preview_remaining else None,
                          hint="Only replies embedded on this comment page are available; full reply coverage is unknown")
        items = []
        for row in rows:
            info = row.get("comment_info")
            user = row.get("user_info") or {}
            if not isinstance(info, dict) or not info.get("comment_id"):
                raise RetrievalError("invalid_response", "Juejin comment lacks an ID")
            items.append({"id": str(info["comment_id"]), "url": f"https://juejin.cn/post/{ident}",
                          "title": None, "text": info.get("comment_content"), "author": user.get("user_name"),
                          "published_at": _date(info.get("ctime")), "kind": "comment", "parent_id": ident,
                          "reply_count": info.get("reply_count"), "reply_cursor": f"{page_cursor}:{page_size}:0"})
        return result(source, "juejin_public_site_api", action, items=items, scope="visible_top_level_comments",
                      relation="comments", has_more=more, next_cursor=nxt if more else None,
                      hint="Use the comment ID and reply_cursor to read the embedded reply preview; full replies are not guaranteed")
    if action == "list.hot":
        category = CATEGORIES.get(target.lower(), target)
        if not re.fullmatch(r"\d{16,20}", category):
            raise RetrievalError("invalid_target", "Use backend, frontend, android, ios, ai or a category ID")
        data, _ = client.json("https://api.juejin.cn/content_api/v1/content/article_rank",
                              params={"category_id": category, "type": "hot"}, headers=headers)
        rows = data.get("data") if isinstance(data, dict) else None
        if not isinstance(data, dict) or data.get("err_no") != 0 or not isinstance(rows, list):
            raise RetrievalError("invalid_response", "Juejin hot list is unavailable or has an unexpected shape")
        offset = int(cursor) if cursor else 0
        items = [_item(x, True) for x in rows[offset:offset + limit]]
        nxt = offset + len(items)
        more = nxt < len(rows)
        return result(source, "juejin_public_site_api", action, items=items, scope="category_hot_snapshot",
                      has_more=more, next_cursor=str(nxt) if more else None,
                      hint="The result is a hot-list snapshot, not keyword search or full history")
    if target not in {"all", "recommended"}:
        raise RetrievalError("invalid_target", "Recommended feed target must be 'all' or 'recommended'")
    body = json.dumps({"id_type": 2, "client_type": 2608, "sort_type": 200,
                       "limit": limit, "cursor": cursor or "0"}).encode("utf-8")
    headers["Content-Type"] = "application/json"
    data, _ = client.json("https://api.juejin.cn/recommend_api/v1/article/recommend_all_feed", data=body, headers=headers)
    rows = data.get("data") if isinstance(data, dict) else None
    more = data.get("has_more") if isinstance(data, dict) else None
    nxt = data.get("cursor") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or data.get("err_no") != 0 or not isinstance(rows, list)
            or (more is not None and not isinstance(more, bool)) or (more and (not isinstance(nxt, str) or not nxt.isdigit()))):
        raise RetrievalError("invalid_response", "Juejin recommended feed has an unexpected shape")
    items = [_item(x, False) for x in rows]
    return result(source, "juejin_public_site_api", action, items=items, scope="recommended_article_feed",
                  has_more=more, next_cursor=nxt if more else None,
                  hint="Recommendations are a feed, not keyword search")
