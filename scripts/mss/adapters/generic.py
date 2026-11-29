"""Simple explicit website, RSS, MediaWiki and SearXNG routes."""

from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit
import xml.etree.ElementTree as ET

from ..core import RetrievalError, _private_host, result, source_config

ARTICLE_HOSTS = {
    "csdn": ("csdn.net",), "juejin": ("juejin.cn",), "cnblogs": ("cnblogs.com",),
    "segmentfault": ("segmentfault.com",), "oschina": ("oschina.net",), "medium": ("medium.com",),
    "substack": ("substack.com",),
}


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ignore = 0
        self.in_title = False
        self.title = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "nav", "footer", "header", "noscript", "svg"}:
            self.ignore += 1
        if tag == "title":
            self.in_title = True

    def handle_endtag(self, tag):
        if tag in {"script", "style", "nav", "footer", "header", "noscript", "svg"} and self.ignore:
            self.ignore -= 1
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        elif not self.ignore and data.strip():
            self.text.append(data.strip())


def read_html(client, config, source, action, target, limit, cursor=None, **_):
    if cursor:
        raise RetrievalError("not_implemented", "HTML text continuation is not implemented")
    host = (urlsplit(target).hostname or "").lower()
    hosts = ARTICLE_HOSTS.get(source)
    if hosts and not any(host == x or host.endswith("." + x) for x in hosts):
        raise RetrievalError("invalid_target", "The article URL does not belong to the selected source")
    if _private_host(host) and not source_config(config, source).get("allow_private_target", False):
        raise RetrievalError("blocked_target", "Private or local web targets require explicit configuration")
    raw, headers = client.request(target, same_origin=bool(hosts) or config.get("network_profile") == "china")
    content_type = headers.get("content-type", "")
    if "pdf" in content_type or raw.startswith(b"%PDF"):
        raise RetrievalError("not_implemented", "PDF text extraction requires an available PDF reader")
    if content_type and not any(x in content_type for x in ("html", "text/plain", "application/xhtml")):
        raise RetrievalError("invalid_response", "The target is not an HTML or text page")
    parser = TextExtractor()
    parser.feed(raw.decode("utf-8", errors="replace"))
    title = " ".join(parser.title).strip() or None
    if (host == "mp.weixin.qq.com" and title in {None, "环境异常"}
            and parser.text[:3] == ["环境异常", "当前环境异常，完成验证后即可继续访问。", "去验证"]):
        raise RetrievalError("security_block", "WeChat returned a verification page", "Record the access block and skip this action")
    text = "\n".join(parser.text)
    if not text:
        raise RetrievalError("unreadable", "Page has no extractable text; it may require JavaScript or login")
    item = {"id": None, "url": target, "title": title,
            "text": text[:20000], "author": None, "published_at": None, "kind": "page", "parent_id": None,
            "text_truncated": len(text) > 20000}
    return result(source, "public_html", action, items=[item], scope="public_page", has_more=len(text) > 20000,
                  next_cursor=None, hint="Use the original page or a suitable reader for the remainder" if len(text) > 20000 else None)


def rss(client, config, source, action, target, limit, cursor=None, **_):
    if cursor is not None and (not cursor.isdigit() or int(cursor) > 100000):
        raise RetrievalError("invalid_cursor", "Expected a numeric feed snapshot offset")
    offset = int(cursor) if cursor else 0
    parsed = urlsplit(target)
    host = (parsed.hostname or "").lower()
    if source in {"medium", "substack"}:
        suffix = "medium.com" if source == "medium" else "substack.com"
        if (parsed.scheme != "https" or parsed.username or parsed.password or parsed.query or parsed.fragment
                or not (host == suffix or host.endswith("." + suffix))):
            raise RetrievalError("invalid_target", "Expected an HTTPS feed or publication URL on the selected service")
        path = parsed.path.rstrip("/")
        if source == "substack":
            if host == suffix or path not in {"", "/feed"}:
                raise RetrievalError("invalid_target", "Expected a Substack publication root or feed URL")
            path = "/feed"
        elif host == "medium.com":
            if not path or path == "/feed":
                raise RetrievalError("invalid_target", "Expected a Medium profile, publication, topic or feed URL")
            if not path.startswith("/feed/"):
                path = "/feed" + path
        else:
            if path not in {"", "/feed"}:
                raise RetrievalError("invalid_target", "Expected a Medium profile root or feed URL")
            path = "/feed"
        target = f"https://{host}{path}"
    if _private_host(host) and not source_config(config, source).get("allow_private_target", False):
        raise RetrievalError("blocked_target", "Private or local feed targets require explicit configuration")
    raw, _ = client.request(target, max_bytes=1_500_000,
                            same_origin=source in {"medium", "substack"} or config.get("network_profile") == "china")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise RetrievalError("invalid_response", "Feed did not return valid XML") from exc
    entries = root.findall("./channel/item") or root.findall("{http://www.w3.org/2005/Atom}entry")
    atom = "{http://www.w3.org/2005/Atom}"
    items = []
    for row in entries[offset:offset + limit]:
        link = row.findtext("link")
        if not link:
            node = row.find(f"{atom}link")
            link = node.get("href") if node is not None else None
        items.append({"id": row.findtext("guid") or row.findtext(f"{atom}id"), "url": urljoin(target, link) if link else None,
                      "title": row.findtext("title") or row.findtext(f"{atom}title"),
                      "text": (row.findtext("description") or row.findtext(f"{atom}summary") or "")[:2000],
                      "author": row.findtext("author"), "published_at": row.findtext("pubDate") or row.findtext(f"{atom}published"),
                      "kind": "feed_item", "parent_id": None})
    nxt = offset + len(items)
    more = nxt < len(entries)
    return result(source, "rss", action, items=items, scope="feed_snapshot", relation="feed",
                  has_more=more, next_cursor=str(nxt) if more else None,
                  hint="Feed entries are a snapshot and may not include paid full text or older posts")


def searxng(client, config, action, target, limit, cursor=None, **_):
    cfg = config.get("providers", {}).get("searxng", {})
    base = str(cfg.get("base_url", "")).rstrip("/")
    if not base:
        raise RetrievalError("not_configured", "SearXNG instance URL is missing", "Set providers.searxng.base_url and enable JSON output on the instance")
    params = {"q": target, "format": "json", "pageno": int(cursor) if cursor and cursor.isdigit() else 1}
    data, _ = client.json(f"{base}/search", params=params)
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise RetrievalError("invalid_response", "SearXNG JSON results are unavailable")
    items = [{"id": None, "url": x.get("url"), "title": x.get("title"), "text": (x.get("content") or "")[:1500],
              "author": None, "published_at": x.get("publishedDate"), "kind": "web_page", "parent_id": None}
             for x in data["results"][:limit]]
    return result("web", "searxng", action, items=items, scope="indexed", has_more=None, provider="searxng")


def mediawiki(client, config, action, target, limit, cursor=None, **_):
    cfg = source_config(config, "mediawiki")
    base = str(cfg.get("base_url", "https://en.wikipedia.org")).rstrip("/")
    api = cfg.get("api_path", "/w/api.php")
    if not isinstance(api, str) or not api.startswith("/") or api.startswith("//"):
        raise RetrievalError("invalid_config", "MediaWiki api_path must be a relative absolute path")
    if action == "search.pages":
        params = {"action": "query", "list": "search", "srsearch": target, "srlimit": min(limit, 50), "format": "json", "sroffset": cursor}
        data, _ = client.json(base + api, params=params)
        rows = data.get("query", {}).get("search", [])
        items = [{"id": str(x.get("pageid")), "url": f"{base}/wiki/{quote((x.get('title') or '').replace(' ', '_'), safe='/:')}", "title": x.get("title"),
                  "text": x.get("snippet"), "author": None, "published_at": x.get("timestamp"), "kind": "page", "parent_id": None} for x in rows]
        more = data.get("continue", {}).get("sroffset")
        return result("mediawiki", "mediawiki_action_api", action, items=items, scope="instance_search", has_more=more is not None, next_cursor=str(more) if more is not None else None)
    parsed = urlsplit(target)
    if parsed.hostname != urlsplit(base).hostname or not parsed.path.startswith("/wiki/"):
        raise RetrievalError("invalid_target", "Expected a /wiki/ page on the configured MediaWiki instance")
    from urllib.parse import unquote
    title = unquote(parsed.path[len("/wiki/"):]).replace("_", " ")
    data, _ = client.json(base + api, params={"action": "query", "prop": "extracts", "explaintext": 1, "titles": title, "format": "json"})
    pages = data.get("query", {}).get("pages", {})
    if not pages:
        raise RetrievalError("invalid_response", "MediaWiki returned no page")
    row = next(iter(pages.values()))
    if "missing" in row:
        raise RetrievalError("not_found", "MediaWiki page was not found")
    text = row.get("extract", "")
    return result("mediawiki", "mediawiki_action_api", action, items=[{"id": str(row.get("pageid")), "url": target,
                  "title": row.get("title"), "text": text[:20000], "author": None, "published_at": None,
                  "kind": "page", "parent_id": None}], scope="instance_visible", has_more=len(text) > 20000)
