"""SEC EDGAR recent filings for an explicitly identified filer."""

import re

from ..core import RetrievalError, env_value, result, source_config


def run(client, config, source, action, target, limit, cursor=None, **_):
    cfg = source_config(config, "sec_edgar")
    agent = env_value(cfg.get("user_agent_env", "SEC_EDGAR_USER_AGENT"))
    if not agent:
        raise RetrievalError("not_configured", "SEC EDGAR declared User-Agent is not configured",
                             "Set SEC_EDGAR_USER_AGENT to your application name and contact email")
    if "\r" in agent or "\n" in agent or "@" not in agent or len(agent) > 300:
        raise RetrievalError("invalid_config", "SEC EDGAR User-Agent must include application and contact without line breaks")
    if not re.fullmatch(r"\d{1,10}", target):
        raise RetrievalError("invalid_target", "Expected an SEC Central Index Key (CIK)")
    if cursor is not None and (not cursor.isdigit() or int(cursor) > 100000):
        raise RetrievalError("invalid_cursor", "Expected a numeric result offset")
    cik = target.zfill(10)
    offset = int(cursor) if cursor else 0
    data, _ = client.json(f"https://data.sec.gov/submissions/CIK{cik}.json",
                          headers={"User-Agent": agent}, max_bytes=8_000_000)
    filings = data.get("filings", {}) if isinstance(data, dict) else {}
    recent = filings.get("recent") if isinstance(filings, dict) else None
    required = ("accessionNumber", "filingDate", "form", "primaryDocument")
    if not isinstance(recent, dict) or not all(isinstance(recent.get(k), list) for k in required):
        raise RetrievalError("invalid_response", "SEC filings response has an unexpected shape")
    lengths = {len(recent[k]) for k in required}
    if len(lengths) != 1:
        raise RetrievalError("invalid_response", "SEC filings columns have inconsistent lengths")
    rows = []
    for i in range(offset, min(offset + limit, len(recent["accessionNumber"]))):
        accession = recent["accessionNumber"][i]
        document = recent["primaryDocument"][i]
        if not isinstance(accession, str) or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
            raise RetrievalError("invalid_response", "SEC filing accession number is invalid")
        url = (f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{document}"
               if isinstance(document, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", document) else None)
        rows.append({"id": accession, "url": url, "title": recent["form"][i], "text": None,
                     "author": data.get("name"), "published_at": recent["filingDate"][i],
                     "kind": "sec_filing", "parent_id": cik})
    nxt = offset + len(rows)
    local_more = nxt < len(recent["accessionNumber"])
    older = bool(filings.get("files"))
    return result(source, "sec_edgar_api", action, items=rows, scope="recent_filer_submissions",
                  has_more=True if local_more else None if older else False,
                  next_cursor=str(nxt) if local_more else None,
                  hint="Older filing history requires the additional SEC submissions files" if older and not local_more else None,
                  historical_files_available=older)
