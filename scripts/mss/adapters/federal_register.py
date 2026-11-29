"""Public Federal Register document search and bounded document reading."""

import re
from urllib.parse import quote, urlsplit

from ..core import RetrievalError, result
from .generic import TextExtractor


def _number(target):
    parsed = urlsplit(target)
    if parsed.hostname:
        if parsed.hostname.lower() not in {"federalregister.gov", "www.federalregister.gov"}:
            raise RetrievalError("invalid_target", "Expected a Federal Register URL")
        match = re.search(r"/(\d{4}-\d{4,7})(?:/|\.|$)", parsed.path)
        number = match.group(1) if match else ""
    else:
        number = target
    if not re.fullmatch(r"\d{4}-\d{4,7}", number):
        raise RetrievalError("invalid_target", "Expected a Federal Register document number")
    return number


def _item(row):
    return {"id": row.get("document_number"), "url": row.get("html_url"), "title": row.get("title"),
            "text": row.get("abstract"), "author": ", ".join(x.get("name", "") for x in row.get("agencies", [])) or None,
            "published_at": row.get("publication_date"), "kind": "official_document", "parent_id": None,
            "document_type": row.get("type"), "pdf_url": row.get("pdf_url")}


def run(client, config, source, action, target, limit, cursor=None, **_):
    api = "https://www.federalregister.gov/api/v1/documents"
    if action == "search.documents":
        if cursor is not None and (not cursor.isdigit() or int(cursor) > 10000):
            raise RetrievalError("invalid_cursor", "Expected a numeric result offset")
        offset = int(cursor) if cursor else 0
        page_size = 20
        page = offset // page_size + 1
        data, _ = client.json(api + ".json", params={"conditions[term]": target, "per_page": page_size, "page": page})
        rows = data.get("results") if isinstance(data, dict) else None
        count = data.get("count") if isinstance(data, dict) else None
        if not isinstance(rows, list) or not isinstance(count, int):
            raise RetrievalError("invalid_response", "Document search returned an unexpected shape")
        items = [_item(x) for x in rows[offset % page_size:offset % page_size + limit]]
        nxt = offset + len(items)
        more = nxt < count if items else False
        return result(source, "federal_register_api", action, items=items, scope="official_document_metadata_and_abstract",
                      has_more=more, next_cursor=str(nxt) if more else None,
                      hint="The reported match count may be capped by the provider" if count >= 10000 else None)
    number = _number(target)
    data, _ = client.json(f"{api}/{quote(number)}.json")
    if not isinstance(data, dict) or data.get("document_number") != number:
        raise RetrievalError("invalid_response", "Document details have an unexpected shape")
    item = _item(data)
    body_url = data.get("body_html_url")
    if not body_url:
        return result(source, "federal_register_api", action, items=[item], scope="official_document_metadata_and_abstract",
                      has_more=None, hint="The API did not supply a body HTML URL")
    parsed = urlsplit(body_url)
    if parsed.scheme != "https" or parsed.hostname != "www.federalregister.gov" or not parsed.path.startswith("/documents/full_text/html/"):
        raise RetrievalError("invalid_response", "Unexpected document body URL")
    raw, _ = client.request(body_url)
    parser = TextExtractor()
    parser.feed(raw.decode("utf-8", errors="replace"))
    body = "\n".join(parser.text)
    if not body:
        raise RetrievalError("unreadable", "The official document body did not contain extractable text")
    item["text"] = body[:20000]
    item["body_url"] = body_url
    truncated = len(body) > 20000
    item["text_truncated"] = truncated
    return result(source, "federal_register_api", action, items=[item], scope="official_document_text_excerpt" if truncated else "official_document_text",
                  has_more=truncated, hint="Open the official body URL for the remainder" if truncated else None)
