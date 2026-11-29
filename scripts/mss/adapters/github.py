"""GitHub public REST search, entity reads, and issue/PR comments."""

import re
from urllib.parse import parse_qs, urlsplit

from ..core import RetrievalError, env_value, page_from_cursor, result, source_config

SUPPORTED = {"search.repositories", "search.code", "search.issues", "search.pull_requests",
             "read.repository", "read.issue", "read.pull_request", "list.comments"}


def _headers(config):
    cfg = source_config(config, "github")
    token = env_value(cfg.get("token_env", "GITHUB_TOKEN"))
    return {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {token}"} if token else {})}


def _target(value):
    parsed = urlsplit(value)
    if parsed.hostname not in {"github.com", "www.github.com"}:
        raise RetrievalError("invalid_target", "Expected a github.com repository, issue, or pull request URL")
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2 or not all(re.fullmatch(r"[A-Za-z0-9_.-]+", p) for p in parts[:2]):
        raise RetrievalError("invalid_target", "Expected an owner/repository URL")
    if len(parts) >= 4 and parts[2] in {"issues", "pull"} and parts[3].isdigit():
        return parts[0], parts[1], parts[2], parts[3]
    if len(parts) == 2:
        return parts[0], parts[1], None, None
    raise RetrievalError("invalid_target", "This GitHub URL is not a supported repository, issue, or PR")


def _item(row, kind, text_limit=12000):
    text = row.get("body") or row.get("description") or ""
    return {"id": str(row.get("id")) if row.get("id") is not None else None,
            "url": row.get("html_url"), "title": row.get("title") or row.get("full_name") or row.get("path"),
            "text": text[:text_limit], "text_truncated": len(text) > text_limit,
            "author": (row.get("user") or row.get("owner") or {}).get("login"),
            "published_at": row.get("created_at"), "kind": kind, "parent_id": None}


def _next(headers, page):
    link = headers.get("link", "")
    return str(page + 1) if re.search(r'rel="next"', link) else None


def run(client, config, action, target, limit, cursor=None, **_):
    base = "https://api.github.com"
    headers = _headers(config)
    if action.startswith("search."):
        page = page_from_cursor(cursor)
        suffix = action.split(".", 1)[1]
        if suffix not in {"repositories", "code", "issues", "pull_requests"}:
            raise RetrievalError("not_implemented", "GitHub search object is not implemented")
        query = target + (" is:pr" if suffix == "pull_requests" else " is:issue" if suffix == "issues" else "")
        endpoint = suffix if suffix in {"repositories", "code"} else "issues"
        data, response = client.json(f"{base}/search/{endpoint}", params={"q": query, "per_page": limit, "page": page}, headers=headers)
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise RetrievalError("invalid_response", "GitHub search returned an unexpected shape")
        items = [_item(x, suffix.rstrip("s"), 500) for x in data["items"]]
        next_cursor = _next(response, page)
        return result("github", "github_api", action, items=items, scope="accessible_to_credentials_or_public", has_more=bool(next_cursor), next_cursor=next_cursor,
                      status="partial" if data.get("incomplete_results") else "ok")
    owner, repo, kind, number = _target(target)
    root = f"{base}/repos/{owner}/{repo}"
    if action.startswith("read."):
        actual = "read.repository" if kind is None else "read.issue" if kind == "issues" else "read.pull_request"
        if action not in {actual, "read.auto"}:
            raise RetrievalError("invalid_target", f"URL refers to {actual}, not {action}")
        path = root if kind is None else f"{root}/{'issues' if kind == 'issues' else 'pulls'}/{number}"
        data, _ = client.json(path, headers=headers)
        return result("github", "github_api", actual, items=[_item(data, actual.split(".")[1])], scope="accessible_to_credentials_or_public", has_more=False)
    if action == "list.comments":
        if kind is None:
            raise RetrievalError("invalid_target", "Comments require an issue or pull request URL")
        page = page_from_cursor(cursor)
        data, response = client.json(f"{root}/issues/{number}/comments", params={"per_page": limit, "page": page}, headers=headers)
        if not isinstance(data, list):
            raise RetrievalError("invalid_response", "GitHub comments returned an unexpected shape")
        items = [_item(x, "comment") for x in data]
        for item in items:
            item["parent_id"] = target
        next_cursor = _next(response, page)
        return result("github", "github_api", action, relation="comments", items=items, scope="accessible_to_credentials_or_public", has_more=bool(next_cursor), next_cursor=next_cursor)
    raise RetrievalError("not_implemented", "GitHub action is not implemented")
