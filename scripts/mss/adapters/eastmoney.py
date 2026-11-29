"""Read-only Eastmoney site snapshots; these are not an official open API."""

import re

from ..core import RetrievalError, result
from .communities import clean

HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def run(client, config, source, action, target, limit, cursor=None, **_):
    if action == "read.quote":
        if cursor:
            raise RetrievalError("invalid_cursor", "Quote snapshots do not support a cursor")
        match = re.fullmatch(r"(?i)(sh|sz)(\d{6})", target)
        if not match:
            raise RetrievalError("invalid_target", "Expected an A-share symbol prefixed SH or SZ")
        market = "1" if match.group(1).lower() == "sh" else "0"
        code = match.group(2)
        data, _ = client.json("https://push2.eastmoney.com/api/qt/ulist.np/get", headers=HEADERS,
                              params={"secids": f"{market}.{code}", "fltt": 2,
                                      "fields": "f12,f13,f14,f2,f3,f4,f5,f6,f15,f16,f17,f18",
                                      "ut": "bd1d9ddb04089700cf9c27f6f7426281"})
        payload = data.get("data") if isinstance(data, dict) else None
        rows = payload.get("diff") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise RetrievalError("invalid_response", "Eastmoney quote returned an unexpected shape")
        if not rows:
            raise RetrievalError("not_found", "No quote was returned for the requested symbol")
        item = rows[0]
        if str(item.get("f12")) != code or str(item.get("f13")) != market:
            raise RetrievalError("invalid_response", "The returned quote does not match the requested symbol and market")
        quote = {"id": f"{market}.{code}", "url": None, "title": item.get("f14"), "text": None,
                 "author": None, "published_at": None, "kind": "quote", "parent_id": None,
                 "symbol": item.get("f12"), "market": "SH" if market == "1" else "SZ_or_BJ",
                 "price": _number(item.get("f2")), "change_percent": _number(item.get("f3")),
                 "change": _number(item.get("f4")), "volume_lots": _number(item.get("f5")),
                 "turnover": _number(item.get("f6")), "high": _number(item.get("f15")),
                 "low": _number(item.get("f16")), "open": _number(item.get("f17")),
                 "previous_close": _number(item.get("f18"))}
        return result(source, "eastmoney_site_api", action, items=[quote], scope="public_quote_snapshot", has_more=False,
                      hint="The provider did not supply a quote timestamp; this is not guaranteed real-time")
    if action == "list.announcements":
        markets = target.split(",")
        if not markets or any(x not in {"SHA", "SZA", "BJA"} for x in markets):
            raise RetrievalError("invalid_target", "Use exchange codes SHA,SZA,BJA")
        if cursor is not None and (not cursor.isdigit() or not 1 <= int(cursor) <= 10000):
            raise RetrievalError("invalid_cursor", "Expected a positive announcement page")
        page = int(cursor) if cursor else 1
        data, _ = client.json("https://np-anotice-stock.eastmoney.com/api/security/ann", headers=HEADERS,
                              params={"page_size": limit, "page_index": page, "ann_type": target,
                                      "client_source": "web", "f_node": 0, "s_node": 0})
        payload = data.get("data") if isinstance(data, dict) else None
        rows = payload.get("list") if isinstance(payload, dict) else None
        total = payload.get("total_hits") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise RetrievalError("invalid_response", "Eastmoney announcements returned an unexpected shape")
        if payload.get("page_index") != page or payload.get("page_size") != limit or len(rows) > limit:
            raise RetrievalError("invalid_response", "Eastmoney returned an unexpected announcement page")
        items = []
        for row in rows:
            codes = row.get("codes") or []
            code = codes[0].get("stock_code") if codes and isinstance(codes[0], dict) else None
            art = row.get("art_code")
            url = (f"https://data.eastmoney.com/notices/detail/{code}/{art}.html"
                   if isinstance(code, str) and code.isdigit() and isinstance(art, str) and re.fullmatch(r"[A-Za-z0-9]+", art) else None)
            items.append({"id": art, "url": url, "title": row.get("title") or row.get("title_ch"), "text": None,
                          "author": codes[0].get("short_name") if codes and isinstance(codes[0], dict) else None,
                          "published_at": row.get("notice_date") or row.get("display_time"), "kind": "announcement",
                          "parent_id": code})
        more = page * limit < total if isinstance(total, int) and items else None
        return result(source, "eastmoney_site_api", action, items=items, scope="exchange_announcement_list",
                      has_more=more, next_cursor=str(page + 1) if more else None,
                      hint="Keep the same page size when continuing; original exchange disclosures remain authoritative")
    if target not in {"101", "102", "104", "105", "106", "107"}:
        raise RetrievalError("invalid_target", "Expected an Eastmoney newsflash channel code")
    if cursor and (len(cursor) > 100 or not cursor.isdigit()):
        raise RetrievalError("invalid_cursor", "Expected the provider's numeric newsflash cursor")
    data, _ = client.json("https://np-listapi.eastmoney.com/comm/web/getFastNewsList", headers=HEADERS,
                          params={"client": "web", "biz": "web_724", "fastColumn": target,
                                  "sortEnd": cursor or "", "pageSize": limit, "req_trace": "1"})
    payload = data.get("data") if isinstance(data, dict) else None
    rows = payload.get("fastNewsList") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise RetrievalError("invalid_response", "Eastmoney newsflash returned an unexpected shape")
    items = [{"id": x.get("code"), "url": None, "title": x.get("title"), "text": clean(x.get("summary") or ""),
              "author": None, "published_at": x.get("showTime"), "kind": "newsflash", "parent_id": None,
              "stocks": x.get("stockList")} for x in rows]
    nxt = payload.get("sortEnd") if items else None
    return result(source, "eastmoney_site_api", action, items=items, scope="newsflash_feed",
                  has_more=None, next_cursor=str(nxt) if nxt else None,
                  hint="Provider cursor and coverage are not documented as a complete history")
