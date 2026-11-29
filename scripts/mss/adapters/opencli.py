"""Bounded calls to explicitly selected, already-installed OpenCLI actions."""

import json
import re
import shutil
import subprocess
from urllib.parse import urlsplit

from ..core import RetrievalError, result

SUPPORTED = {
    "xiaohongshu": {"search.notes", "read.note", "list.comments", "list.replies"},
    "douyin": {"search.videos", "read.video"},
    "wechat_mp": {"search.public_article_index"},
    "weibo": {"search.posts", "read.post", "list.comments"},
    "zhihu": {"search.content", "search.questions", "search.articles", "search.answers", "read.question_answers", "list.comments"},
    "bilibili": {"search.videos", "search.users", "read.video", "list.comments", "list.replies", "read.transcript"},
    "tieba": {"search.threads", "read.thread", "list.posts"},
    "xueqiu": {"search.stocks"},
    "36kr": {"search.articles", "read.article"},
}


def run(client, config, source, action, target, limit, cursor=None, parent_id=None, **_):
    executable = shutil.which("opencli")
    if not executable:
        raise RetrievalError("not_configured", "OpenCLI is not installed or not on PATH", "Install and connect the selected OpenCLI backend, or choose an existing MCP/API route")
    paged = source == "wechat_mp" or (source == "tieba" and action == "list.posts") or (source == "bilibili" and action == "read.transcript")
    if cursor and not paged:
        raise RetrievalError("not_implemented", "This OpenCLI action does not expose a verified cursor")
    if source == "xiaohongshu" and action == "list.replies" and parent_id:
        raise RetrievalError("not_implemented", "OpenCLI cannot select replies by parent comment ID", "Use an enabled route that exposes comment IDs and parent relationships")
    if source == "xiaohongshu":
        command = {"search.notes": "search", "read.note": "note", "list.comments": "comments", "list.replies": "comments"}[action]
        args = [source, command, target]
        if action in {"search.notes", "list.comments", "list.replies"}:
            args += ["--limit", str(min(limit, 50))]
        if action == "list.replies":
            args += ["--with-replies"]
    elif source == "douyin":
        args = [source, "search" if action == "search.videos" else "detail", target]
        if action == "search.videos":
            args += ["--limit", str(min(limit, 30))]
    elif source == "wechat_mp":
        args = ["weixin", "search", target, "--limit", str(min(limit, 10))]
        if cursor:
            if not cursor.isdigit() or int(cursor) < 1:
                raise RetrievalError("invalid_cursor", "Expected a WeChat search page number")
            args += ["--page", cursor]
    elif source == "weibo":
        if action == "search.posts":
            args = ["weibo", "search", target, "--limit", str(min(limit, 50))]
        else:
            post = urlsplit(target).path.rstrip("/").split("/")[-1] if "://" in target else target
            if not re.fullmatch(r"[A-Za-z0-9]+", post) or (action == "list.comments" and not post.isdigit()):
                raise RetrievalError("invalid_target", "Weibo comments require a numeric post ID")
            args = ["weibo", "post" if action == "read.post" else "comments", post]
            if action == "list.comments":
                args += ["--limit", str(min(limit, 50))]
    elif source == "zhihu":
        if action.startswith("search."):
            kind = {"search.content": "all", "search.questions": "question", "search.articles": "article", "search.answers": "answer"}[action]
            args = ["zhihu", "search", target, "--type", kind, "--limit", str(limit)]
        elif action == "read.question_answers":
            match = re.search(r"/question/(\d+)", target)
            ident = match.group(1) if match else target
            if not ident.isdigit():
                raise RetrievalError("invalid_target", "Zhihu question reads require a question ID or URL")
            args = ["zhihu", "question", ident, "--limit", str(limit)]
        else:
            args = ["zhihu", "answer-comments", target, "--limit", str(limit), "--replies-limit", "0"]
    elif source == "bilibili":
        if action.startswith("search."):
            args = ["bilibili", "search", target, "--type", "user" if action == "search.users" else "video", "--limit", str(limit)]
        elif action == "read.video":
            args = ["bilibili", "video", target]
        elif action == "read.transcript":
            args = ["bilibili", "subtitle", target]
        else:
            match = re.search(r"BV[A-Za-z0-9]{10}", target)
            if not match:
                raise RetrievalError("invalid_target", "Bilibili comments require a BV video ID or URL")
            args = ["bilibili", "comments", match.group(), "--limit", str(min(limit, 50))]
            if action == "list.replies":
                if not parent_id or not parent_id.isdigit():
                    raise RetrievalError("invalid_target", "Bilibili replies require a numeric parent comment ID")
                args += ["--parent", parent_id]
    elif source == "tieba":
        if action == "search.threads":
            args = ["tieba", "search", target, "--limit", str(limit)]
        else:
            match = re.search(r"/p/(\d+)", target)
            ident = match.group(1) if match else target
            if not ident.isdigit():
                raise RetrievalError("invalid_target", "Tieba reads require a thread ID or URL")
            args = ["tieba", "read", ident, "--limit", str(1 if action == "read.thread" else limit)]
            if cursor:
                if not cursor.isdigit() or int(cursor) < 1:
                    raise RetrievalError("invalid_cursor", "Expected a Tieba page number")
                args += ["--page", cursor]
    elif source == "xueqiu":
        args = ["xueqiu", "search", target, "--limit", str(limit)]
    elif source == "36kr":
        args = ["36kr", "search" if action == "search.articles" else "article", target]
        if action == "search.articles":
            args += ["--limit", str(min(limit, 50))]
    else:
        raise RetrievalError("not_implemented", "OpenCLI source is not implemented")
    client.consume()
    try:
        process = subprocess.run([executable, *args, "-f", "json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RetrievalError("backend_error", f"OpenCLI could not complete ({type(exc).__name__})") from exc
    if process.returncode:
        # Stderr can contain URL tokens and page content; do not relay it.
        raise RetrievalError("backend_error", "OpenCLI action failed", "Check the OpenCLI connection, login state and action help for the installed version")
    if len(process.stdout.encode("utf-8")) > 2_000_000:
        raise RetrievalError("response_too_large", "OpenCLI response exceeded the byte limit")
    client.account(len(process.stdout.encode("utf-8")))
    try:
        data = json.loads(process.stdout)
    except json.JSONDecodeError as exc:
        raise RetrievalError("invalid_response", "OpenCLI did not return JSON") from exc
    if not isinstance(data, list):
        raise RetrievalError("invalid_response", "OpenCLI returned an unexpected JSON shape")
    if action in {"read.note", "read.video", "read.post", "read.article"} and data and all(isinstance(x, dict) and "field" in x for x in data):
        data = [{str(x.get("field")): x.get("value") for x in data}]
    offset = int(cursor) if action == "read.transcript" and cursor and cursor.isdigit() else 0
    if action == "read.transcript" and cursor and not cursor.isdigit():
        raise RetrievalError("invalid_cursor", "Expected a transcript offset")
    total_rows = len(data)
    if action == "read.transcript":
        data = data[offset:offset + limit]
    items = []
    for row in data:
        if not isinstance(row, dict):
            raise RetrievalError("invalid_response", "OpenCLI result row was not an object")
        raw_id = row.get("id") or row.get("aweme_id") or row.get("rpid") or row.get("symbol") or (row.get("mid") if action == "search.users" else None)
        item_kind = ("transcript_segment" if action == "read.transcript" else "reply" if row.get("is_reply") or action == "list.replies" else
                     "comment" if action == "list.comments" else "post" if action == "list.posts" else "note" if source == "xiaohongshu" else
                     "user" if action == "search.users" else "video" if source in {"douyin", "bilibili"} else "stock" if source == "xueqiu" else
                     "answer" if action == "read.question_answers" else
                     (row.get("type") or "content") if source == "zhihu" else "article" if source in {"wechat_mp", "36kr"} else "post")
        items.append({"id": str(raw_id) if raw_id is not None else None,
                      "url": row.get("url") or row.get("share_url") or (target if not action.startswith("search.") else None),
                      "title": row.get("title") or (row.get("name") if source == "xueqiu" else None), "text": row.get("text") or row.get("content") or row.get("body") or row.get("desc") or row.get("summary") or row.get("description"),
                      "author": row.get("author"), "published_at": row.get("published_at") or row.get("publish_time") or row.get("created_at") or row.get("created") or row.get("time") or row.get("date"),
                      "kind": item_kind, "parent_id": row.get("parent_id") or (parent_id if action == "list.replies" else None),
                      "reply_to": row.get("reply_to"), "is_reply": row.get("is_reply"),
                      "start_seconds": row.get("from") if action == "read.transcript" else None,
                      "end_seconds": row.get("to") if action == "read.transcript" else None,
                      "language": row.get("language") if action == "read.transcript" else None,
                      "track_type": row.get("track_type") if action == "read.transcript" else None})
    overflow = action != "read.transcript" and (action.startswith("search.") or action.startswith("list.")) and len(items) > limit
    if overflow:
        items = items[:limit]
    more = offset + len(items) < total_rows if action == "read.transcript" else True if overflow else None
    return result(source, "opencli", action, items=items, relation="transcript" if action == "read.transcript" else action.split(".")[1] if action.startswith("list.") else None,
                  scope="indexed" if source == "wechat_mp" else "up_to_800_characters" if source == "36kr" and action == "read.article" else "visible_threads_unfiltered" if source == "xiaohongshu" and action == "list.replies" else "visible_content", has_more=more,
                  next_cursor=str(offset + len(items)) if action == "read.transcript" and more else None,
                  hint="Result was capped locally; this backend does not expose a verified continuation cursor" if overflow else None,
                  provider="sogou_weixin" if source == "wechat_mp" else None)
