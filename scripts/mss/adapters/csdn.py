"""Read-only CSDN site search and comment snapshots, not an official open API."""

import re
from urllib.parse import urlsplit, urlunsplit

from ..core import RetrievalError, result
from .communities import clean

ROUTE = "csdn_public_site_api"


def _cursor(value):
    if value is None:
        return 1, 0
    match = re.fullmatch(r"([1-9]\d{0,5}):(\d{1,6})", value)
    if not match:
        raise RetrievalError("invalid_cursor", "Expected a CSDN page:offset cursor")
    return int(match.group(1)), int(match.group(2))


def _page_count(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or int(value) != value:
        raise RetrievalError("invalid_response", "CSDN returned an invalid page count")
    return int(value)


def _slice(rows, page, offset, limit, pages):
    if offset > len(rows):
        raise RetrievalError("invalid_cursor", "CSDN page changed since this cursor was issued")
    selected = rows[offset:offset + limit]
    end = offset + len(selected)
    if end < len(rows):
        return selected, True, f"{page}:{end}"
    if pages is None:
        return selected, None, None
    if page < pages and page < 999999:
        return selected, True, f"{page + 1}:0"
    return selected, False if page >= pages else None, None


def _article(target):
    parsed = urlsplit(target)
    if parsed.hostname:
        match = re.fullmatch(r"/[^/]+/article/details/(\d{1,20})/?", parsed.path)
        if parsed.scheme != "https" or parsed.hostname.lower() != "blog.csdn.net" or not match:
            raise RetrievalError("invalid_target", "Expected a blog.csdn.net article URL or numeric article ID")
        return match.group(1), urlunsplit(("https", "blog.csdn.net", parsed.path, "", ""))
    if not re.fullmatch(r"\d{1,20}", target):
        raise RetrievalError("invalid_target", "Expected a CSDN article ID")
    return target, None


def _comment(info, article_id, url, kind):
    if not isinstance(info, dict) or not re.fullmatch(r"\d{1,20}", str(info.get("commentId") or "")):
        raise RetrievalError("invalid_response", "CSDN comment lacks an ID")
    if info.get("articleId") is not None and str(info["articleId"]) != article_id:
        raise RetrievalError("invalid_response", "CSDN comment belongs to a different article")
    parent = info.get("parentId")
    return {"id": str(info["commentId"]), "url": url, "title": None,
            "text": clean(info.get("content") or ""), "author": info.get("nickName") or info.get("userName"),
            "published_at": info.get("postTime"), "kind": kind,
            "parent_id": str(parent) if parent else article_id}


def run(client, config, source, action, target, limit, cursor=None, parent_id=None, **_):
    page, offset = _cursor(cursor)
    if action == "search.blogs":
        data, _ = client.json("https://so.csdn.net/api/v3/search",
                              params={"q": target, "t": "blog", "p": page, "s": 0, "tm": 0, "pageSize": 30},
                              headers={"Referer": "https://so.csdn.net/"})
        rows = data.get("result_vos") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise RetrievalError("invalid_response", "CSDN search returned an unexpected shape")
        selected, more, next_cursor = _slice(rows, page, offset, limit, _page_count(data.get("total_page")))
        items = []
        for row in selected:
            if not isinstance(row, dict):
                raise RetrievalError("invalid_response", "CSDN search returned an invalid item")
            ident = row.get("articleid") or row.get("id")
            items.append({"id": str(ident) if ident is not None else None, "url": row.get("url"),
                          "title": clean(row.get("title") or ""), "text": clean(row.get("description") or "")[:500],
                          "author": row.get("nickname") or row.get("username"), "published_at": row.get("created_at"),
                          "kind": "article", "parent_id": None})
        return result(source, ROUTE, action, items=items, scope="site_blog_search", has_more=more,
                      next_cursor=next_cursor, hint="Search is a changing site snapshot; use the result URL to read the article")

    article_id, url = _article(target)
    if action == "list.replies" and not re.fullmatch(r"\d{1,20}", str(parent_id or "")):
        raise RetrievalError("invalid_request", "CSDN embedded replies require --parent-id and the comment's reply_cursor")
    data, _ = client.json(f"https://blog.csdn.net/phoenix/web/v1/comment/list/{article_id}",
                          params={"page": page, "size": 20, "commentId": "", "order": ""},
                          headers={"Referer": "https://blog.csdn.net/"})
    payload = data.get("data") if isinstance(data, dict) and data.get("code") == 200 else None
    rows = payload.get("list") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise RetrievalError("invalid_response", "CSDN comments returned an unexpected shape")
    if action == "list.replies":
        node = next((r for r in rows if isinstance(r, dict) and isinstance(r.get("info"), dict)
                     and str(r["info"].get("commentId")) == str(parent_id)), None)
        if node is None:
            raise RetrievalError("not_found", "Parent comment is not present on this comment page")
        replies = node.get("sub")
        if not isinstance(replies, list):
            raise RetrievalError("invalid_response", "CSDN embedded replies are unavailable")
        selected, more, next_cursor = _slice(replies, page, offset, limit, None)
        items = [_comment(x, article_id, url, "reply") for x in selected]
        return result(source, ROUTE, action, items=items, relation="replies", scope="embedded_replies_on_comment_page",
                      has_more=more, next_cursor=next_cursor,
                      hint="Only replies embedded in this response are shown; full reply coverage is unknown")
    selected, more, next_cursor = _slice(rows, page, offset, limit, _page_count(payload.get("pageCount")))
    items = []
    for node in selected:
        if not isinstance(node, dict):
            raise RetrievalError("invalid_response", "CSDN comment page contains an invalid item")
        item = _comment(node.get("info"), article_id, url, "comment")
        item["reply_cursor"] = f"{page}:0"
        items.append(item)
    return result(source, ROUTE, action, items=items, relation="comments", scope="top_level_comment_pages",
                  has_more=more, next_cursor=next_cursor,
                  hint="Use each comment's reply_cursor and ID to read replies embedded on that page")
