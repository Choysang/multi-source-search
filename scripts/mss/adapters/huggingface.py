"""Public Hugging Face repository and discussion API, without account tokens."""

import re
from urllib.parse import parse_qs, quote, urlsplit

from ..core import RetrievalError, result


def _repo(target):
    try:
        parsed = urlsplit(target)
        if parsed.hostname:
            if parsed.scheme != "https" or parsed.netloc.lower() != "huggingface.co":
                raise RetrievalError("invalid_target", "Expected an HTTPS huggingface.co repository URL")
        elif parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
            raise RetrievalError("invalid_target", "Expected a repository identifier")
        parts = parsed.path.strip("/").split("/")
    except ValueError as exc:
        raise RetrievalError("invalid_target", "Invalid Hugging Face repository target") from exc
    kind = {"datasets": "dataset", "spaces": "space"}.get(parts[0], "model")
    if kind != "model":
        parts = parts[1:]
    legacy = kind == "model" and len(parts) in {1, 3}
    name_parts = 1 if legacy else 2
    if len(parts) not in {name_parts, name_parts + 2} or (len(parts) == name_parts + 2 and parts[name_parts] != "discussions"):
        raise RetrievalError("invalid_target", "Expected a repository or discussion URL")
    name = "/".join(parts[:name_parts])
    discussion = parts[name_parts + 1] if len(parts) == name_parts + 2 else None
    pattern = r"[A-Za-z0-9_.-]+" if legacy else r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"
    if not re.fullmatch(pattern, name) or any(x in {".", ".."} for x in name.split("/")):
        raise RetrievalError("invalid_target", "Expected an owner/repository identifier")
    if discussion is not None and not discussion.isdigit():
        raise RetrievalError("invalid_target", "Expected a numeric discussion ID")
    return kind, name, discussion


def _offset(cursor):
    if cursor is None:
        return 0
    if not cursor.isdigit() or int(cursor) > 100000:
        raise RetrievalError("invalid_cursor", "Expected a numeric result offset")
    return int(cursor)


def _author(value):
    return value.get("name") if isinstance(value, dict) else value if isinstance(value, str) else None


def _repo_path(kind, name):
    return f"{kind}s/{name}" if kind != "model" else name


def _repo_item(kind, row):
    if not isinstance(row, dict):
        raise RetrievalError("invalid_response", "Repository has an unexpected shape")
    ident = row.get("id") or row.get("modelId")
    pattern = r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?" if kind == "model" else r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"
    if (not isinstance(ident, str) or not re.fullmatch(pattern, ident)
            or any(x in {".", ".."} for x in ident.split("/"))):
        raise RetrievalError("invalid_response", "Repository has an invalid identifier")
    path = _repo_path(kind, ident)
    return {"id": path, "repo_id": ident, "url": f"https://huggingface.co/{path}", "title": ident,
            "text": None, "author": row.get("author"), "published_at": row.get("createdAt"),
            "kind": kind, "parent_id": None, "downloads": row.get("downloads"),
            "likes": row.get("likes"), "task": row.get("pipeline_tag"), "sdk": row.get("sdk")}


def _discussion_item(kind, name, row):
    if not isinstance(row, dict):
        raise RetrievalError("invalid_response", "Discussion has an unexpected shape")
    num = row.get("num")
    if not isinstance(num, int):
        raise RetrievalError("invalid_response", "Discussion has no numeric identifier")
    path = _repo_path(kind, name)
    return {"id": f"{path}/discussions/{num}", "url": f"https://huggingface.co/{path}/discussions/{num}",
            "title": row.get("title"), "text": None, "author": _author(row.get("author")),
            "published_at": row.get("createdAt"), "kind": "discussion", "parent_id": path,
            "status": row.get("status"), "comment_count": row.get("numComments"),
            "is_pull_request": row.get("isPullRequest")}


def _next_repo_cursor(header, query, limit, plural):
    match = re.search(r'<([^>]+)>\s*;\s*rel="next"', header or "")
    if not match:
        return None
    parsed = urlsplit(match.group(1))
    qs = parse_qs(parsed.query)
    if (parsed.scheme != "https" or parsed.netloc.lower() != "huggingface.co" or parsed.path != f"/api/{plural}"
            or qs.get("search") != [query] or qs.get("limit") != [str(limit)] or len(qs.get("cursor", [])) != 1):
        raise RetrievalError("invalid_response", "Unexpected repository pagination link")
    return qs["cursor"][0]


def run(client, config, source, action, target, limit, cursor=None, **_):
    if action in {"search.models", "search.datasets", "search.spaces"}:
        plural = action.split(".", 1)[1]
        kind = {"models": "model", "datasets": "dataset", "spaces": "space"}[plural]
        base = f"https://huggingface.co/api/{plural}"
        if cursor and not re.fullmatch(r"[\x21-\x7e]{1,4096}", cursor):
            raise RetrievalError("invalid_cursor", "Invalid repository cursor")
        data, headers = client.json(base, params={"search": target, "limit": limit, "cursor": cursor}, same_origin=True)
        if not isinstance(data, list):
            raise RetrievalError("invalid_response", "Repository search returned an unexpected shape")
        nxt = _next_repo_cursor(headers.get("link"), target, limit, plural)
        return result(source, "huggingface_public_api", action, items=[_repo_item(kind, x) for x in data],
                      scope=f"public_{kind}_metadata", has_more=nxt is not None, next_cursor=nxt)
    kind, name, discussion = _repo(target)
    repo_url = f"https://huggingface.co/api/{kind}s/{quote(name, safe='/')}"
    path = _repo_path(kind, name)
    if action in {"read.model", "read.dataset", "read.space"}:
        if action != f"read.{kind}" or discussion is not None:
            raise RetrievalError("invalid_target", "Repository URL does not match the requested object type")
        data, _ = client.json(repo_url, same_origin=True)
        item = _repo_item(kind, data)
        canonical_name = item["repo_id"].lower()
        same_legacy_name = kind == "model" and "/" not in name and canonical_name.endswith("/" + name.lower())
        if canonical_name != name.lower() and not same_legacy_name:
            raise RetrievalError("invalid_response", "Repository response does not match the requested target")
        return result(source, "huggingface_public_api", action, items=[item],
                      scope=f"public_{kind}_metadata", has_more=False)
    if action == "list.discussions":
        offset = _offset(cursor)
        page_size = 50
        data, _ = client.json(f"{repo_url}/discussions", params={"p": offset // page_size}, same_origin=True)
        rows = data.get("discussions") if isinstance(data, dict) else None
        start = data.get("start") if isinstance(data, dict) else None
        count = data.get("count") if isinstance(data, dict) else None
        if not isinstance(rows, list) or not isinstance(start, int) or not isinstance(count, int) or start != (offset // page_size) * page_size:
            raise RetrievalError("invalid_response", "Discussion pagination has an unexpected shape")
        selected = rows[offset - start:offset - start + limit]
        if not selected and offset < count:
            raise RetrievalError("invalid_response", "Discussion page omitted expected results")
        items = [_discussion_item(kind, name, row) for row in selected]
        nxt = offset + len(items)
        more = nxt < count if items else False
        return result(source, "huggingface_public_api", action, items=items, scope=f"public_{kind}_discussions",
                      has_more=more, next_cursor=str(nxt) if more else None)
    if discussion is None:
        raise RetrievalError("invalid_target", "Expected a repository discussion URL")
    data, _ = client.json(f"{repo_url}/discussions/{discussion}", same_origin=True)
    events = data.get("events") if isinstance(data, dict) else None
    if not isinstance(events, list):
        raise RetrievalError("invalid_response", "Discussion details have an unexpected shape")
    if str(data.get("num")) != discussion:
        raise RetrievalError("invalid_response", "Discussion response does not match the requested target")
    if action == "read.discussion":
        item = _discussion_item(kind, name, data)
        first = next((e for e in events if e.get("type") == "comment"), None)
        if first:
            item["text"] = ((first.get("data") or {}).get("latest") or {}).get("raw")
        return result(source, "huggingface_public_api", action, items=[item], scope="public_discussion_opening", has_more=False)
    offset = _offset(cursor)
    comments = [e for e in events if e.get("type") == "comment"]
    items = [{"id": e.get("id"), "url": f"https://huggingface.co/{path}/discussions/{discussion}",
              "title": None, "text": ((e.get("data") or {}).get("latest") or {}).get("raw"),
              "author": _author(e.get("author")), "published_at": e.get("createdAt"), "kind": "comment",
              "parent_id": f"{path}/discussions/{discussion}"} for e in comments[offset:offset + limit]]
    nxt = offset + len(items)
    more = nxt < len(comments)
    return result(source, "huggingface_public_api", action, items=items, scope="public_discussion_comments",
                  relation="comments", has_more=more, next_cursor=str(nxt) if more else None)
