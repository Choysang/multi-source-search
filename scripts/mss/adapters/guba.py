"""Read first-page Guba forum snapshots and public thread HTML."""

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from ..core import RetrievalError, result

ORIGIN = "https://guba.eastmoney.com"
BOARD_PATTERN = r"(?:\d{6}|bk\d{4,6}|is\d{6}|bkhk\d{4,6})"
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "text/html"}
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []

    def inside(self, cls):
        return any(cls in attrs.get("class", "").split() for _, attrs in self.stack)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag not in VOID_TAGS:
            self.stack.append((tag, attrs))
        self.start(tag, attrs)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        self.end(tag)
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def start(self, tag, attrs):
        pass

    def end(self, tag):
        pass


class ListParser(Parser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.saw_list = False

    def start(self, tag, attrs):
        classes = attrs.get("class", "").split()
        if tag == "tbody" and "listbody" in classes:
            self.saw_list = True
        if tag == "tr" and "listitem" in classes and self.inside("listbody"):
            self.row = {"title": [], "author": [], "comments": [], "href": None, "id": None}
        if self.row is not None and tag == "a" and self.inside("title"):
            self.row["href"] = attrs.get("href")
            self.row["id"] = attrs.get("data-postid")

    def handle_data(self, data):
        if self.row is None:
            return
        for cls, field in (("title", "title"), ("author", "author"), ("reply", "comments")):
            if self.inside(cls):
                self.row[field].append(data)
                break

    def end(self, tag):
        if tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None


class ThreadParser(Parser):
    def __init__(self):
        super().__init__()
        self.title = []
        self.author = []
        self.time = []
        self.body = []
        self.saw_content = False

    def start(self, tag, attrs):
        if "xeditor_content" in attrs.get("class", "").split() and self.inside("newstext"):
            self.saw_content = True
        if tag in {"p", "br", "li"} and self.inside("xeditor_content"):
            self.body.append("\n")

    def handle_data(self, data):
        if self.stack and self.stack[-1][0] in {"script", "style"}:
            return
        if self.stack and self.stack[-1][0] == "title":
            self.title.append(data)
        elif self.inside("newsauthor") and self.inside("name"):
            self.author.append(data)
        elif self.inside("newsauthor") and self.inside("time"):
            self.time.append(data)
        elif self.inside("newstext") and self.inside("xeditor_content"):
            self.body.append(data)


def _html(client, url):
    raw, _ = client.request(url, headers=HEADERS, same_origin=True)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RetrievalError("invalid_response", "Guba did not return UTF-8 HTML") from exc


def _thread_target(target):
    parsed = urlsplit(target)
    match = re.fullmatch(r"/news,(" + BOARD_PATTERN + r"),(\d+)\.html", parsed.path)
    if (parsed.scheme not in {"http", "https"} or parsed.hostname != "guba.eastmoney.com" or
            parsed.username or parsed.password or parsed.netloc != "guba.eastmoney.com" or not match):
        raise RetrievalError("invalid_target", "Expected an on-site Guba stock or supported topic-board URL")
    return match.group(1), match.group(2)


def run(client, config, source, action, target, limit, cursor=None, **_):
    if action == "list.topics":
        if not re.fullmatch(r"\d{6}", target):
            raise RetrievalError("invalid_target", "Use an exact six-digit stock code for the Guba forum snapshot")
        if cursor is not None and (not cursor.isdigit() or len(cursor) > 5):
            raise RetrievalError("invalid_cursor", "Expected an offset within the first-page snapshot")
        offset = int(cursor or 0)
        parser = ListParser()
        parser.feed(_html(client, f"{ORIGIN}/list,{target}.html"))
        if not parser.saw_list or not parser.rows:
            raise RetrievalError("invalid_response", "Guba did not return a recognizable forum list")
        items = []
        for row in parser.rows:
            url = urljoin(ORIGIN, row["href"] or "")
            try:
                code, ident = _thread_target(url)
            except RetrievalError:
                continue  # The same page may include external finance articles.
            if code != target or row["id"] != ident:
                continue
            comments = "".join(row["comments"]).strip()
            items.append({"id": ident, "url": url, "title": "".join(row["title"]).strip() or None,
                          "text": None, "author": "".join(row["author"]).strip() or None,
                          "published_at": None, "kind": "thread", "parent_id": target,
                          "comment_count": int(comments) if comments.isdigit() else None})
        if not items:
            raise RetrievalError("invalid_response", "The forum page contained no recognizable on-site discussions")
        if offset > len(items):
            raise RetrievalError("invalid_cursor", "Snapshot offset is beyond the current first page")
        end = min(offset + limit, len(items))
        return result(source, "guba_public_html", action, items=items[offset:end], scope="stock_forum_first_page_snapshot",
                      has_more=True if end < len(items) else None, next_cursor=str(end) if end < len(items) else None,
                      hint="The first page can change between requests; this is neither keyword search nor complete history")
    if action != "read.thread":
        raise RetrievalError("not_implemented", "Unknown Guba action")
    if cursor is not None:
        raise RetrievalError("invalid_cursor", "Thread reading does not support a cursor")
    code, ident = _thread_target(target)
    url = f"{ORIGIN}/news,{code},{ident}.html"
    parser = ThreadParser()
    parser.feed(_html(client, url))
    if not parser.saw_content:
        raise RetrievalError("invalid_response", "Guba did not return a recognizable thread body")
    body = "".join(parser.body).strip()
    truncated = len(body) > 20000
    item = {"id": ident, "url": url, "title": "".join(parser.title).strip() or None, "text": body[:20000] or None,
            "author": "".join(parser.author).strip() or None, "published_at": None,
            "published_at_raw": "".join(parser.time).strip() or None, "kind": "thread", "parent_id": code,
            "text_truncated": truncated}
    return result(source, "guba_public_html", action, items=[item], status="ok" if body else "partial",
                  scope="public_thread_html", has_more=truncated,
                  hint="Original time has no explicit timezone; images and dynamically loaded comments are not included."
                       + (" Use the original page for text beyond the output limit." if truncated else ""))
