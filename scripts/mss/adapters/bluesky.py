"""Public Bluesky post and visible direct-reply snapshots."""

import re
from urllib.parse import urlsplit

from ..core import RetrievalError, result


def _uri(client, target):
    if target.startswith("at://"):
        match = re.fullmatch(r"at://(did:[A-Za-z0-9:._%-]+)/app\.bsky\.feed\.post/([A-Za-z0-9._~:-]{1,512})", target)
        if not match:
            raise RetrievalError("invalid_target", "Expected an AT post URI")
        return target
    parsed = urlsplit(target)
    if parsed.hostname != "bsky.app":
        raise RetrievalError("invalid_target", "Expected a bsky.app post URL")
    match = re.fullmatch(r"/profile/([A-Za-z0-9:._%-]+)/post/([A-Za-z0-9._~:-]{1,512})/?", parsed.path)
    if not match:
        raise RetrievalError("invalid_target", "Expected a bsky.app profile/post URL")
    actor, record = match.groups()
    if not actor.startswith("did:"):
        data, _ = client.json("https://public.api.bsky.app/xrpc/app.bsky.actor.getProfile", params={"actor": actor})
        actor = data.get("did") if isinstance(data, dict) else None
    if not isinstance(actor, str) or not re.fullmatch(r"did:[A-Za-z0-9:._%-]+", actor):
        raise RetrievalError("invalid_response", "Bluesky profile did not resolve to a DID")
    return f"at://{actor}/app.bsky.feed.post/{record}"


def _item(post):
    uri = post.get("uri")
    match = re.fullmatch(r"at://(did:[A-Za-z0-9:._%-]+)/app\.bsky\.feed\.post/([A-Za-z0-9._~:-]+)", uri or "")
    if not match:
        raise RetrievalError("invalid_response", "Bluesky post has an invalid AT URI")
    actor, record_id = match.groups()
    record = post.get("record") or {}
    reply = record.get("reply") or {}
    parent = (reply.get("parent") or {}).get("uri") if isinstance(reply, dict) else None
    return {"id": uri, "url": f"https://bsky.app/profile/{actor}/post/{record_id}", "title": None,
            "text": record.get("text"), "author": (post.get("author") or {}).get("handle"),
            "published_at": record.get("createdAt"), "kind": "post", "parent_id": parent,
            "reply_count": post.get("replyCount"), "like_count": post.get("likeCount")}


def run(client, config, source, action, target, limit, cursor=None, **_):
    if cursor is not None and (not cursor.isdigit() or int(cursor) > 100000):
        raise RetrievalError("invalid_cursor", "Expected a numeric snapshot offset")
    uri = _uri(client, target)
    data, _ = client.json("https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread",
                          params={"uri": uri, "depth": 0 if action == "read.post" else 1, "parentHeight": 0})
    thread = data.get("thread") if isinstance(data, dict) else None
    if not isinstance(thread, dict) or not isinstance(thread.get("post"), dict):
        raise RetrievalError("unreadable", "Bluesky post is unavailable or not visible")
    if action == "read.post":
        return result(source, "bluesky_public_api", action, items=[_item(thread["post"])], scope="public_post", has_more=False)
    rows = thread.get("replies", [])
    if not isinstance(rows, list):
        raise RetrievalError("invalid_response", "Bluesky thread replies have an unexpected shape")
    offset = int(cursor) if cursor else 0
    selected = rows[offset:offset + limit]
    items = [_item(x["post"]) for x in selected if isinstance(x, dict) and isinstance(x.get("post"), dict)]
    gaps = len(selected) - len(items)
    nxt = offset + len(selected)
    local_more = nxt < len(rows)
    return result(source, "bluesky_public_api", action, items=items, status="partial" if gaps else "ok",
                  scope="public_direct_reply_snapshot", relation="replies", has_more=True if local_more else None,
                  next_cursor=str(nxt) if local_more else None, unavailable_count=gaps,
                  hint="Thread visibility and upstream reply limits can change; nested replies require their own post read")
