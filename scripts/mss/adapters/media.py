"""Read-only YouTube Data API, optional transcript, and Reddit OAuth routes."""

import base64
import importlib.util
import json
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from ..core import RetrievalError, env_value, result, source_config
from .communities import unix_time

YOUTUBE_ACTIONS = {"search.videos", "read.video", "list.comments", "list.replies"}
REDDIT_ACTIONS = {"search.submissions", "read.submission", "list.comments", "list.replies"}


def youtube_id(value):
    parts = urlsplit(value)
    if not parts.scheme:
        ident = value
    elif parts.hostname in {"youtu.be", "www.youtu.be"}:
        ident = parts.path.strip("/").split("/")[0]
    elif parts.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        ident = parse_qs(parts.query).get("v", [None])[0]
        if not ident:
            match = re.match(r"/(?:shorts|embed|live)/([^/]+)", parts.path)
            ident = match.group(1) if match else None
    else:
        ident = None
    if not ident or not re.fullmatch(r"[A-Za-z0-9_-]{11}", ident):
        raise RetrievalError("invalid_target", "Expected a YouTube video ID or video URL")
    return ident


def youtube(client, config, action, target, limit, cursor=None, parent_id=None, **_):
    cfg = source_config(config, "youtube")
    key = env_value(cfg.get("api_key_env", "YOUTUBE_API_KEY"))
    if not key:
        raise RetrievalError("not_configured", "YouTube Data API key is not configured", "Set the environment variable referenced by sources.youtube.api_key_env")
    headers = {"x-goog-api-key": key}
    params = {"part": "snippet", "maxResults": min(limit, 50), "pageToken": cursor}
    if action == "search.videos":
        endpoint = "search"
        params.update({"q": target, "type": "video"})
    elif action == "read.video":
        endpoint = "videos"
        params = {"part": "snippet,contentDetails", "id": youtube_id(target)}
    elif action == "list.comments":
        endpoint = "commentThreads"
        params["videoId"] = youtube_id(target)
        params["textFormat"] = "plainText"
    elif action == "list.replies":
        endpoint = "comments"
        if not parent_id:
            raise RetrievalError("invalid_target", "YouTube replies require --parent-id")
        params.update({"parentId": parent_id, "textFormat": "plainText"})
    else:
        raise RetrievalError("not_implemented", "YouTube action is not implemented")
    data, _ = client.json(f"https://www.googleapis.com/youtube/v3/{endpoint}", params=params, headers=headers)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise RetrievalError("invalid_response", "YouTube returned an unexpected shape")
    items = []
    for row in data["items"]:
        if action in {"search.videos", "read.video"}:
            ident = row.get("id", {}).get("videoId") if isinstance(row.get("id"), dict) else row.get("id")
            snippet = row.get("snippet", {})
            items.append({"id": ident, "url": f"https://www.youtube.com/watch?v={ident}" if ident else None,
                          "title": snippet.get("title"), "text": (snippet.get("description") or "")[:12000],
                          "author": snippet.get("channelTitle"), "published_at": snippet.get("publishedAt"),
                          "kind": "video", "parent_id": None})
        else:
            comment = row.get("snippet", {}).get("topLevelComment", {}) if action == "list.comments" else row
            snippet = comment.get("snippet", {})
            ident = comment.get("id")
            vid = snippet.get("videoId") or youtube_id(target)
            items.append({"id": ident, "url": f"https://www.youtube.com/watch?v={vid}&lc={ident}" if vid and ident else None,
                          "title": None, "text": snippet.get("textDisplay"), "author": snippet.get("authorDisplayName"),
                          "published_at": snippet.get("publishedAt"), "kind": "comment" if action == "list.comments" else "reply",
                          "parent_id": snippet.get("parentId") or (vid if action == "list.comments" else parent_id),
                          "reply_count": row.get("snippet", {}).get("totalReplyCount") if action == "list.comments" else None})
    next_cursor = data.get("nextPageToken")
    return result("youtube", "data_api", action, items=items, relation=action.split(".")[1] if action.startswith("list.") else None,
                  scope="api_visible", has_more=bool(next_cursor), next_cursor=next_cursor)


def transcript(client, config, action, target, limit, cursor=None, **_):
    if importlib.util.find_spec("youtube_transcript_api") is None:
        raise RetrievalError("not_configured", "Optional youtube-transcript-api package is not installed", "Install and configure the transcript backend only if desired")
    client.consume()
    from youtube_transcript_api import YouTubeTranscriptApi
    ident = youtube_id(target)
    cfg = source_config(config, "youtube")
    languages = cfg.get("transcript_languages", ["zh-Hans", "zh", "en"])
    try:
        transcript_data = YouTubeTranscriptApi().fetch(ident, languages=languages)
    except Exception as exc:
        # The exception message may contain a URL; avoid copying credentials or long HTML to the result.
        raise RetrievalError("transcript_unavailable", f"Transcript could not be retrieved ({type(exc).__name__})") from exc
    offset = int(cursor) if cursor and cursor.isdigit() else 0
    rows = list(transcript_data)
    items = [{"id": f"{ident}:{offset + i}", "url": f"https://www.youtube.com/watch?v={ident}&t={int(row.start)}s",
              "title": None, "text": row.text, "author": None, "published_at": None, "kind": "transcript_segment",
              "parent_id": ident, "start_seconds": row.start, "duration_seconds": row.duration} for i, row in enumerate(rows[offset:offset + limit])]
    more = offset + len(items) < len(rows)
    return result("youtube", "transcript_api", action, items=items, relation="transcript", scope="available_transcript",
                  has_more=more, next_cursor=str(offset + len(items)) if more else None,
                  language=getattr(transcript_data, "language_code", None), generated=getattr(transcript_data, "is_generated", None))


def _reddit_id(value):
    parts = urlsplit(value)
    if parts.scheme and parts.hostname not in {"reddit.com", "www.reddit.com", "old.reddit.com", "np.reddit.com"}:
        raise RetrievalError("invalid_target", "Expected a reddit.com submission URL")
    match = re.search(r"/comments/([A-Za-z0-9]+)", parts.path)
    ident = match.group(1) if match else value if not parts.scheme else None
    if not ident or not re.fullmatch(r"[A-Za-z0-9]+", ident):
        raise RetrievalError("invalid_target", "Expected a Reddit submission ID or URL")
    return ident


def _reddit_headers(client, config):
    cfg = source_config(config, "reddit")
    client_id = env_value(cfg.get("client_id_env", "REDDIT_CLIENT_ID"))
    secret = env_value(cfg.get("client_secret_env", "REDDIT_CLIENT_SECRET"))
    user_agent = env_value(cfg.get("user_agent_env", "REDDIT_USER_AGENT"))
    if not client_id or not secret or not user_agent:
        raise RetrievalError("not_configured", "Reddit OAuth application credentials or User-Agent are missing", "Configure references for REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET and REDDIT_USER_AGENT")
    basic = base64.b64encode(f"{client_id}:{secret}".encode()).decode("ascii")
    data, _ = client.json("https://www.reddit.com/api/v1/access_token", data=urlencode({"grant_type": "client_credentials"}).encode(),
                          headers={"Authorization": f"Basic {basic}", "User-Agent": user_agent, "Content-Type": "application/x-www-form-urlencoded"})
    token = data.get("access_token") if isinstance(data, dict) else None
    if not token:
        raise RetrievalError("authentication_required", "Reddit did not issue an access token")
    return {"Authorization": f"Bearer {token}", "User-Agent": user_agent}


def _reddit_item(data, kind):
    ident = data.get("name") or data.get("id")
    permalink = data.get("permalink")
    return {"id": ident, "url": f"https://www.reddit.com{permalink}" if permalink else None,
            "title": data.get("title"), "text": data.get("selftext") if kind == "submission" else data.get("body"),
            "author": data.get("author"), "published_at": unix_time(data.get("created_utc")), "kind": kind,
            "parent_id": data.get("parent_id")}


def _encode_cursor(data):
    return base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode()


def _decode_cursor(value):
    try:
        data = json.loads(base64.urlsafe_b64decode(value.encode()).decode())
        if not isinstance(data, dict) or not isinstance(data.get("children"), list):
            raise ValueError()
        return data
    except (ValueError, TypeError, UnicodeError) as exc:
        raise RetrievalError("invalid_cursor", "Invalid Reddit comment cursor") from exc


def reddit(client, config, action, target, limit, cursor=None, parent_id=None, **_):
    if action == "search.submissions":
        headers = _reddit_headers(client, config)
        data, _ = client.json("https://oauth.reddit.com/search", params={"q": target, "limit": min(limit, 100), "after": cursor, "type": "link"}, headers=headers)
        listing = data.get("data", {}) if isinstance(data, dict) else {}
        if not isinstance(listing.get("children"), list):
            raise RetrievalError("invalid_response", "Reddit search returned an unexpected shape")
        rows = [_reddit_item(x.get("data", {}), "submission") for x in listing["children"] if x.get("kind") == "t3"]
        after = listing.get("after")
        return result("reddit", "reddit_oauth", action, items=rows, scope="oauth_visible", has_more=bool(after), next_cursor=after)
    ident = _reddit_id(target)
    if action == "list.replies" and not parent_id:
        raise RetrievalError("invalid_target", "Reddit replies require --parent-id")
    if cursor and action in {"list.comments", "list.replies"}:
        state = _decode_cursor(cursor)
        if state.get("link") != f"t3_{ident}" or state.get("action") != action or state.get("parent_id") != parent_id:
            raise RetrievalError("invalid_cursor", "Comment cursor belongs to another submission, action or parent")
        headers = _reddit_headers(client, config)
        pending = state.get("pending", [])
        children = state["children"]
        if not pending and children:
            batch, children = children[:min(limit, 100)], children[min(limit, 100):]
            data, _ = client.json("https://oauth.reddit.com/api/morechildren", params={"api_type": "json", "link_id": state["link"], "children": ",".join(batch)}, headers=headers)
            payload = data.get("json", {}) if isinstance(data, dict) else {}
            if payload.get("errors"):
                raise RetrievalError("backend_error", "Reddit rejected the comment continuation request")
            things = payload.get("data", {}).get("things")
            if not isinstance(things, list):
                raise RetrievalError("invalid_response", "Reddit comment continuation returned an unexpected shape")
            pending = [_reddit_item(x.get("data", {}), "comment") for x in things if x.get("kind") == "t1"]
            for thing in things:
                if thing.get("kind") == "more":
                    children.extend(thing.get("data", {}).get("children", []))
        rows, remaining = pending[:limit], pending[limit:]
        more = bool(remaining or children)
        next_cursor = _encode_cursor({"link": state["link"], "action": action, "parent_id": parent_id, "children": children, "pending": remaining}) if more else None
        return result("reddit", "reddit_oauth", action, items=rows, relation=action.split(".")[1], scope="oauth_visible",
                      has_more=more, next_cursor=next_cursor)
    params = {"limit": min(limit, 100), "raw_json": 1}
    if action == "list.replies":
        params.update({"comment": parent_id.removeprefix("t1_"), "context": 0})
    headers = _reddit_headers(client, config)
    data, _ = client.json(f"https://oauth.reddit.com/comments/{ident}", params=params, headers=headers)
    if not isinstance(data, list) or len(data) < 2:
        raise RetrievalError("invalid_response", "Reddit thread returned an unexpected shape")
    if action == "read.submission":
        posts = data[0].get("data", {}).get("children", [])
        if not posts:
            raise RetrievalError("not_found", "Reddit submission is unavailable")
        return result("reddit", "reddit_oauth", action, items=[_reddit_item(posts[0]["data"], "submission")], scope="oauth_visible", has_more=False)
    entries = data[1].get("data", {}).get("children", [])
    if action == "list.replies":
        parents = [x.get("data", {}) for x in entries if x.get("kind") == "t1"]
        entries = parents[0].get("replies", {}).get("data", {}).get("children", []) if parents and isinstance(parents[0].get("replies"), dict) else []
    rows = [_reddit_item(x.get("data", {}), "comment") for x in entries if x.get("kind") == "t1"]
    children = [child for x in entries if x.get("kind") == "more" for child in x.get("data", {}).get("children", [])]
    remaining = rows[limit:]
    rows = rows[:limit]
    more = bool(children or remaining)
    next_cursor = _encode_cursor({"link": f"t3_{ident}", "action": action, "parent_id": parent_id, "children": children, "pending": remaining}) if more else None
    return result("reddit", "reddit_oauth", action, items=rows, relation=action.split(".")[1], scope="oauth_visible",
                  has_more=more, next_cursor=next_cursor)
