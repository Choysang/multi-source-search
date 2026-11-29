"""Read-only scholarly discovery and metadata/abstract retrieval."""

import re
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote, urlsplit

from ..core import RetrievalError, env_value, result, source_config
from .communities import clean


def _offset(value):
    if value is None:
        return 0
    if not value.isdigit() or int(value) > 100000:
        raise RetrievalError("invalid_cursor", "Expected a numeric result offset")
    return int(value)


def _doi(value):
    parsed = urlsplit(value)
    doi = unquote(parsed.path.lstrip("/")) if parsed.hostname in {"doi.org", "dx.doi.org"} else value
    if not re.fullmatch(r"10\.\d{4,9}/[^\s]{1,300}", doi, re.IGNORECASE):
        raise RetrievalError("invalid_target", "Expected a DOI or doi.org URL")
    return doi


def _paper(ident, url, title, text, date, source, **extra):
    body = clean(text) if text else None
    return {"id": ident, "url": url, "title": title, "text": body,
            "author": None, "published_at": date, "kind": "scholarly_work", "parent_id": None,
            "metadata_source": source, **extra}


def crossref(client, action, target, limit, cursor):
    if action == "search.works":
        offset = _offset(cursor)
        data, _ = client.json("https://api.crossref.org/works", params={"query": target, "rows": limit, "offset": offset})
        message = data.get("message", {}) if isinstance(data, dict) else {}
        rows = message.get("items")
        if not isinstance(rows, list):
            raise RetrievalError("invalid_response", "Crossref search returned an unexpected shape")
    else:
        doi = _doi(target)
        data, _ = client.json(f"https://api.crossref.org/works/{quote(doi, safe='/')}" )
        row = data.get("message") if isinstance(data, dict) else None
        if not isinstance(row, dict):
            raise RetrievalError("invalid_response", "Crossref work returned an unexpected shape")
        rows, offset, message = [row], 0, {}
    items = []
    for row in rows:
        ident = row.get("DOI")
        titles = row.get("title") or []
        date_parts = ((row.get("published") or row.get("issued") or {}).get("date-parts") or [[]])[0]
        date = "-".join(str(x).zfill(2) for x in date_parts) if date_parts else None
        abstract = row.get("abstract") if action == "read.work" else None
        paper = _paper(ident, f"https://doi.org/{ident}" if ident else row.get("URL"), titles[0] if titles else None,
                       abstract, date, "crossref", doi=ident, publisher=row.get("publisher"))
        paper["author"] = ", ".join(" ".join(filter(None, [a.get("given"), a.get("family")])) for a in row.get("author", [])[:10]) or None
        items.append(paper)
    total = message.get("total-results")
    more = (offset + len(items) < total) if isinstance(total, int) and items else False if action == "read.work" else None
    return result("crossref", "crossref_api", action, items=items, scope="bibliographic_metadata",
                  has_more=more, next_cursor=str(offset + len(items)) if more else None)


def openalex(client, config, action, target, limit, cursor):
    key = env_value(source_config(config, "openalex").get("api_key_env", "OPENALEX_API_KEY"))
    params = {"api_key": key} if key else {}
    if action == "search.works":
        if cursor is not None and (not cursor.isdigit() or not 1 <= int(cursor) <= 1000):
            raise RetrievalError("invalid_cursor", "Expected a positive page")
        page = int(cursor) if cursor else 1
        params.update({"search": target, "per-page": limit, "page": page})
        data, _ = client.json("https://api.openalex.org/works", params=params)
        rows = data.get("results") if isinstance(data, dict) else None
        metadata = data.get("meta", {}) if isinstance(data, dict) else {}
        if not isinstance(rows, list):
            raise RetrievalError("invalid_response", "OpenAlex search returned an unexpected shape")
    else:
        parsed = urlsplit(target)
        candidate = parsed.path.strip("/") if parsed.hostname in {"openalex.org", "api.openalex.org"} else target
        if re.fullmatch(r"W\d+", candidate, re.IGNORECASE):
            ident = candidate.upper()
        else:
            ident = quote(f"https://doi.org/{_doi(target)}", safe=":/")
        data, _ = client.json(f"https://api.openalex.org/works/{ident}", params=params)
        if not isinstance(data, dict) or not data.get("id"):
            raise RetrievalError("invalid_response", "OpenAlex work returned an unexpected shape")
        rows, page, metadata = [data], 1, {}
    items = []
    for row in rows:
        abstract = None
        inv = row.get("abstract_inverted_index") if action == "read.work" else None
        if isinstance(inv, dict):
            words = [(position, word) for word, positions in inv.items() if isinstance(positions, list)
                     for position in positions if isinstance(position, int) and 0 <= position < 10000]
            abstract = " ".join(word for _, word in sorted(words)) if words else None
        authors = [a.get("author", {}).get("display_name") for a in row.get("authorships", [])[:10]]
        paper = _paper(row.get("id"), row.get("doi") or row.get("id"), row.get("display_name") or row.get("title"),
                       abstract, row.get("publication_date"), "openalex", doi=row.get("doi"),
                       openalex_url=row.get("id"), open_access=row.get("open_access"))
        paper["author"] = ", ".join(a for a in authors if a) or None
        items.append(paper)
    total = metadata.get("count")
    more = page * limit < total if isinstance(total, int) and items else False if action == "read.work" else None
    return result("openalex", "openalex_api", action, items=items, scope="bibliographic_metadata",
                  has_more=more, next_cursor=str(page + 1) if more else None)


def arxiv(client, action, target, limit, cursor):
    offset = _offset(cursor)
    if action == "search.works":
        params = {"search_query": f"all:{target}", "start": offset, "max_results": limit}
    else:
        parsed = urlsplit(target)
        ident = parsed.path.removeprefix("/abs/").removeprefix("/pdf/").removesuffix(".pdf") if parsed.hostname in {"arxiv.org", "www.arxiv.org"} else target
        if not re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z-]+/\d{7})(?:v\d+)?", ident, re.IGNORECASE):
            raise RetrievalError("invalid_target", "Expected an arXiv ID or arxiv.org paper URL")
        params = {"id_list": ident, "start": 0, "max_results": 1}
    raw, _ = client.request("https://export.arxiv.org/api/query", params=params)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise RetrievalError("invalid_response", "arXiv returned invalid Atom XML") from exc
    atom = "{http://www.w3.org/2005/Atom}"
    entries = root.findall(f"{atom}entry")
    items = []
    for entry in entries:
        url = (entry.findtext(f"{atom}id") or "").replace("http://arxiv.org/", "https://arxiv.org/")
        if not url.startswith("https://arxiv.org/abs/"):
            raise RetrievalError("invalid_response", "arXiv returned an error or unexpected entry")
        ident = url.removeprefix("https://arxiv.org/abs/")
        text = " ".join((entry.findtext(f"{atom}summary") or "").split())
        if action == "search.works":
            text = text[:500]
        paper = _paper(ident, url or None, " ".join((entry.findtext(f"{atom}title") or "").split()),
                       text, entry.findtext(f"{atom}published"), "arxiv")
        paper["author"] = ", ".join(x.findtext(f"{atom}name") or "" for x in entry.findall(f"{atom}author")[:10]) or None
        items.append(paper)
    total_text = root.findtext("{http://a9.com/-/spec/opensearch/1.1/}totalResults")
    total = int(total_text) if total_text and total_text.isdigit() else None
    more = (offset + len(items) < total) if action == "search.works" and total is not None and items else False if action == "read.work" else None
    return result("arxiv", "arxiv_api", action, items=items, scope="preprint_metadata_and_abstract",
                  has_more=more, next_cursor=str(offset + len(items)) if more else None)


def pubmed(client, action, target, limit, cursor):
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    if action == "search.works":
        offset = _offset(cursor)
        data, _ = client.json(f"{base}/esearch.fcgi", params={"db": "pubmed", "term": target, "retmode": "json", "retmax": limit, "retstart": offset})
        search = data.get("esearchresult", {}) if isinstance(data, dict) else {}
        ids = search.get("idlist")
        if not isinstance(ids, list):
            raise RetrievalError("invalid_response", "PubMed search returned an unexpected shape")
        if ids:
            summary, _ = client.json(f"{base}/esummary.fcgi", params={"db": "pubmed", "id": ",".join(ids), "retmode": "json"})
            records = summary.get("result", {}) if isinstance(summary, dict) else {}
            if not isinstance(records, dict):
                raise RetrievalError("invalid_response", "PubMed summary returned an unexpected shape")
        else:
            records = {}
        items = []
        for ident in ids:
            row = records.get(ident)
            if not isinstance(row, dict):
                raise RetrievalError("invalid_response", "PubMed omitted a requested summary")
            paper = _paper(ident, f"https://pubmed.ncbi.nlm.nih.gov/{ident}/", row.get("title"), None,
                           row.get("pubdate"), "pubmed", journal=row.get("fulljournalname"))
            paper["author"] = ", ".join(a.get("name", "") for a in row.get("authors", [])[:10]) or None
            items.append(paper)
        count = search.get("count")
        total = int(count) if isinstance(count, str) and count.isdigit() else None
        more = offset + len(items) < total if total is not None and items else None
        return result("pubmed", "pubmed_eutils", action, items=items, scope="bibliographic_metadata",
                      has_more=more, next_cursor=str(offset + len(items)) if more else None)
    parsed = urlsplit(target)
    ident = parsed.path.strip("/").split("/")[0] if parsed.hostname == "pubmed.ncbi.nlm.nih.gov" else target
    if not ident.isdigit():
        raise RetrievalError("invalid_target", "Expected a PubMed ID or pubmed.ncbi.nlm.nih.gov URL")
    raw, _ = client.request(f"{base}/efetch.fcgi", params={"db": "pubmed", "id": ident, "retmode": "xml"})
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise RetrievalError("invalid_response", "PubMed returned invalid XML") from exc
    article = root.find(".//PubmedArticle")
    if article is None:
        raise RetrievalError("not_found", "PubMed article is unavailable")
    title_element = article.find(".//ArticleTitle")
    title = "".join(title_element.itertext()) if title_element is not None else None
    sections = []
    for node in article.findall(".//Abstract/AbstractText"):
        body = "".join(node.itertext()).strip()
        if body:
            sections.append((f"{node.get('Label')}: " if node.get("Label") else "") + body)
    paper = _paper(ident, f"https://pubmed.ncbi.nlm.nih.gov/{ident}/", title, "\n".join(sections) or None,
                   None, "pubmed")
    return result("pubmed", "pubmed_eutils", action, items=[paper], scope="abstract" if sections else "metadata_without_abstract", has_more=False)


def run(client, config, source, action, target, limit, cursor=None, **_):
    if source == "crossref":
        return crossref(client, action, target, limit, cursor)
    if source == "openalex":
        return openalex(client, config, action, target, limit, cursor)
    if source == "arxiv":
        return arxiv(client, action, target, limit, cursor)
    if source == "pubmed":
        return pubmed(client, action, target, limit, cursor)
    raise RetrievalError("not_implemented", "Unknown scholarly source")
