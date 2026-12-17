#!/usr/bin/env python3
"""Discover, diagnose, and call selected read-only multi-source routes."""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import os
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")

from mss.core import (Client, ROOT, RetrievalError, enabled, env_value, fail, load_config, now,
                      public_access_config, result, source_config, source_routes, web_provider)
from mss import profiles
from mss.adapters import communities, generic, github, indicators, media, opencli

INDEX = ROOT / "sources" / "index.json"
SEARCH_PREVIEW_CHARS = 240
DEFAULT_SEARCH = {"github": "search.repositories", "reddit": "search.submissions", "youtube": "search.videos",
                  **dict.fromkeys(profiles.WEB_INDEX_SOURCES, "search.web_index"),
                  "xiaohongshu": "search.notes", "douyin": "search.videos", "wechat_mp": "search.public_article_index",
                  "weibo": "search.posts", "hacker_news": "search.stories", "stack_exchange": "search.questions",
                  "discourse": "search.topics", "mediawiki": "search.pages", "web": "search.web_index",
                  "zhihu": "search.content", "bilibili": "search.videos", "tieba": "search.threads",
                  "xueqiu": "search.stocks", "36kr": "search.articles",
                  "crossref": "search.works", "openalex": "search.works", "arxiv": "search.works", "pubmed": "search.works",
                  "hugging_face": "search.models", "federal_register": "search.documents", "mastodon": "search.statuses", "fred": "search.series",
                  "douban": "search.books", "csdn": "search.blogs", "discord": "search.guild_messages",
                  "wechat_channels": "search.videos", "kuaishou": "search.content", "x": "search.posts",
                  "medium": "search.articles", "segmentfault": "search.site", "bluesky": "search.posts",
                  "juejin": "search.articles", "guba": "search.threads"}
DEFAULT_READ = {"github": "read.auto", "reddit": "read.submission", "youtube": "read.video", "xiaohongshu": "read.note",
                "douyin": "read.video", "wechat_mp": "read.article", "hacker_news": "read.item",
                "stack_exchange": "read.question", "discourse": "read.topic", "mediawiki": "read.page", "website": "read.page",
                "weibo": "read.post", "zhihu": "read.question_answers", "bilibili": "read.video",
                "tieba": "read.thread", "36kr": "read.article", "crossref": "read.work", "openalex": "read.work",
                "arxiv": "read.work", "pubmed": "read.work", "hugging_face": "read.model", "federal_register": "read.document",
                "v2ex": "read.topic", "mastodon": "read.status", "congress_gov": "read.bill", "fred": "read.series",
                "sec_edgar": "read.filer_submissions", "bluesky": "read.post",
                "csdn": "read.article", "juejin": "read.article", "cnblogs": "read.article",
                "segmentfault": "read.article", "oschina": "read.article", "medium": "read.article",
                "toutiao": "read.article", "substack": "read.article", "eastmoney": "read.quote", "douban": "read.subject",
                "discord": "read.message", "wechat_channels": "read.video", "kuaishou": "read.content",
                "guba": "read.thread", "x": "read.post", "xueqiu": "read.post"}
SUPPORTED = {
    "github": {"github_api": github.SUPPORTED | {"read.auto"}},
    "youtube": {"data_api": media.YOUTUBE_ACTIONS, "transcript_api": {"read.transcript"}},
    "reddit": {"reddit_oauth": media.REDDIT_ACTIONS},
    "xiaohongshu": {"opencli": opencli.SUPPORTED["xiaohongshu"]},
    "douyin": {"opencli": opencli.SUPPORTED["douyin"]},
    "wechat_mp": {"opencli": opencli.SUPPORTED["wechat_mp"], "public_html": {"read.article"}},
    "weibo": {"opencli": opencli.SUPPORTED["weibo"]},
    "zhihu": {"opencli": opencli.SUPPORTED["zhihu"]},
    "bilibili": {"opencli": opencli.SUPPORTED["bilibili"]},
    "tieba": {"opencli": opencli.SUPPORTED["tieba"]},
    "xueqiu": {"opencli": opencli.SUPPORTED["xueqiu"]},
    "36kr": {"opencli": opencli.SUPPORTED["36kr"]},
    "hacker_news": {"algolia_hn_search": {"search.stories"}, "hacker_news_official_api": {"read.item", "list.comments"}},
    "stack_exchange": {"stack_exchange_api": communities.SUPPORTED["stack_exchange"]},
    "discourse": {"discourse_api": communities.SUPPORTED["discourse"]},
    "mediawiki": {"mediawiki_action_api": {"search.pages", "read.page"}},
    "world_bank": {"world_bank_indicators_api_v2": indicators.SUPPORTED},
    "website": {"public_html": {"read.page"}}, "rss": {"rss": {"list.feed"}},
    "web": {"searxng": {"search.web_index"}},
    "csdn": {"public_html": {"read.article"}}, "juejin": {"public_html": {"read.article"}},
    "cnblogs": {"public_html": {"read.article"}}, "segmentfault": {"public_html": {"read.article"}},
    "oschina": {"public_html": {"read.article"}}, "medium": {"public_html": {"read.article"}, "rss": {"list.feed"}},
    "substack": {"public_html": {"read.article"}, "rss": {"list.feed"}},
}

# A host browser route describes a handoff; the Python process cannot see or
# operate the host browser and must never report that route as connected.
HOST_BROWSER_ACTIONS = {
    "baidu_web": {"search.web_index"}, "yandex_web": {"search.web_index"},
    "duckduckgo_web": {"search.web_index", "search.news", "search.images"},
    "xiaohongshu": {"search.notes", "read.note", "list.comments", "list.replies"},
    "douyin": {"search.videos", "read.video", "list.comments", "list.replies"},
    "wechat_mp": {"search.public_article_index", "read.article", "list.comments", "list.replies"},
    "weibo": {"search.posts", "read.post", "list.comments", "list.replies"},
    "reddit": {"search.submissions", "read.submission", "list.comments", "list.replies"},
    "youtube": {"search.videos", "read.video", "list.comments", "list.replies", "read.transcript"},
    "toutiao": {"search.content", "read.article", "list.comments", "list.replies"},
    "douban": {"search.books", "read.subject", "list.short_reviews", "search.groups", "search.group_topics", "read.group_topic", "list.comments", "list.replies"},
    "bilibili": {"search.videos", "read.video", "list.comments", "list.replies"},
    "36kr": {"search.articles", "read.article"},
    "zhihu": {"search.content", "read.question_answers", "list.comments", "list.replies"},
    "tieba": {"search.threads", "read.thread", "list.posts", "list.replies"},
    "kuaishou": {"search.content", "read.content", "list.comments", "list.replies"},
    "guba": {"search.threads", "list.topics", "read.thread", "list.comments", "list.replies"},
    "x": {"search.posts", "read.post", "list.comments", "list.replies"},
    "bluesky": {"search.posts", "read.post", "list.comments", "list.replies"},
    "xueqiu": {"search.stocks", "search.content", "read.post", "list.comments", "list.replies"},
    "csdn": {"read.article"}, "juejin": {"search.articles", "read.article", "list.comments", "list.replies"}, "cnblogs": {"read.article", "list.comments", "list.replies"},
    "segmentfault": {"search.site", "search.qa", "search.articles", "read.article", "read.question", "list.answers", "list.comments", "list.replies"}, "oschina": {"list.news", "read.article"},
    "medium": {"search.articles", "read.article", "list.comments", "list.replies"},
    "substack": {"search.publication_articles", "read.article", "list.comments"},
}

# Desktop-app handoffs are distinct from both local adapters and browser routes.
HOST_APP_ACTIONS = {
    "wechat_channels": {"search.videos", "read.video", "list.comments", "list.replies"},
}

# Index discovery is explicitly a web-search fallback, not native site search.
HOST_INDEX_DOMAINS = {
    "kuaishou": "kuaishou.com", "toutiao": "toutiao.com", "csdn": "csdn.net", "juejin": "juejin.cn",
    "v2ex": "v2ex.com", "douban": "douban.com", "eastmoney": "eastmoney.com", "cnblogs": "cnblogs.com",
    "segmentfault": "segmentfault.com", "oschina": "oschina.net", "x": "x.com", "medium": "medium.com",
    "substack": "substack.com", "bluesky": "bsky.app", "guba": "guba.eastmoney.com", "xueqiu": "xueqiu.com",
}


# DuckDuckGo's kl codes are not ordinary language-country tags (cn-zh, not zh-cn).
# https://duckduckgo.com/duckduckgo-help-pages/settings/params
DDG_REGIONS = frozenset("""
    xa-ar xa-en ar-es au-en at-de be-fr be-nl br-pt bg-bg ca-en ca-fr ct-ca cl-es cn-zh
    co-es hr-hr cz-cs dk-da ee-et fi-fi fr-fr de-de gr-el hk-tzh hu-hu in-en id-id id-en
    ie-en il-he it-it jp-jp kr-kr lv-lv lt-lt xl-es my-ms my-en mx-es nl-nl nz-en no-no
    pe-es ph-en ph-tl pl-pl pt-pt ro-ro ru-ru sg-en sk-sk sl-sl za-en es-es se-sv ch-de
    ch-fr ch-it tw-tzh th-th tr-tr ua-uk uk-en us-en ue-es ve-es vn-vi wt-wt
""".split())


def _duckduckgo_search(query, action, region, cursor, domain=None):
    if not query.strip():
        raise RetrievalError("invalid_request", "Search query must not be empty")
    if cursor is not None:
        raise RetrievalError("invalid_cursor", "DuckDuckGo browser search does not accept API cursors")
    # These shortcuts can send the query straight to another site instead of showing the index.
    if query.lstrip().startswith("\\") or re.search(r"(?<!\S)!", query):
        raise RetrievalError("invalid_request", "Use a DuckDuckGo index query without bangs or direct navigation")
    params = {"q": f"site:{domain} {query}" if domain else query}
    if region:
        params["kl"] = region
    tab = {"search.news": "news", "search.images": "images"}.get(action, "web")
    if tab != "web":
        # The browser must still check the selected tab before reporting results.
        params.update(ia=tab, iax=tab)
    return {"provider": "duckduckgo_web", "transport": "host_browser",
            "search_url": "https://duckduckgo.com/?" + urlencode(params), "search_tab": tab}


def _weibo_browser_post(target):
    try:
        parsed = urlsplit(target)
        return (parsed.scheme == "https" and parsed.netloc.lower() in {"weibo.com", "www.weibo.com"}
                and re.fullmatch(r"/\d+/[A-Za-z0-9]+/?", parsed.path) is not None)
    except ValueError:
        return False


def _cnblogs_browser_article(target):
    try:
        parsed = urlsplit(target)
        return (parsed.scheme == "https" and parsed.netloc.lower() in {"cnblogs.com", "www.cnblogs.com"}
                and re.fullmatch(r"/[A-Za-z0-9_.-]+/p/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?/?", parsed.path) is not None
                and all(part not in {".", ".."} for part in parsed.path.split("/")))
    except ValueError:
        return False


def _xueqiu_browser_post(target):
    try:
        parsed = urlsplit(target)
        return (parsed.scheme == "https" and parsed.netloc.lower() in {"xueqiu.com", "www.xueqiu.com"}
                and re.fullmatch(r"/\d+/\d+/?", parsed.path) is not None)
    except ValueError:
        return False


def _substack_publication_url(target):
    if not isinstance(target, str):
        return False
    try:
        parsed = urlsplit(target)
        return (parsed.scheme == "https"
                and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.substack\.com", parsed.netloc.lower()) is not None
                and parsed.path in {"", "/"} and not parsed.query and not parsed.fragment)
    except ValueError:
        return False


def _juejin_browser_article(target):
    if re.fullmatch(r"\d{16,20}", target):
        return True
    try:
        parsed = urlsplit(target)
        return (parsed.scheme == "https" and parsed.netloc.lower() == "juejin.cn"
                and re.fullmatch(r"/post/\d{16,20}/?", parsed.path) is not None)
    except ValueError:
        return False


def _bluesky_browser_post(target):
    try:
        parsed = urlsplit(target)
        return (parsed.scheme == "https" and parsed.netloc.lower() == "bsky.app"
                and re.fullmatch(r"/profile/[A-Za-z0-9:._%-]+/post/[A-Za-z0-9._~:-]{1,512}/?", parsed.path) is not None)
    except ValueError:
        return False


def _toutiao_browser_article(target):
    try:
        parsed = urlsplit(target)
        return (parsed.scheme == "https" and parsed.netloc.lower() in {"toutiao.com", "www.toutiao.com"}
                and re.fullmatch(r"/article/\d+/?", parsed.path) is not None)
    except ValueError:
        return False


def json_file(path):
    return json.loads(path.read_text(encoding="utf-8"))


def all_sources():
    return json_file(INDEX)


def details(source):
    if source not in {s["id"] for s in all_sources()}:
        return None
    return json_file(ROOT / "sources" / f"{source}.json")


def runtime_routes(source):
    """Load optional, explicitly installed per-source adapters from its description."""
    data = details(source) or {}
    entries = data.get("runtime_routes", [])
    if not isinstance(entries, list):
        raise RetrievalError("invalid_config", "runtime_routes must be a list")
    valid = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise RetrievalError("invalid_config", "Each runtime route must be an object")
        route, module, actions = entry.get("id"), entry.get("module"), entry.get("actions")
        if not isinstance(route, str) or not re.fullmatch(r"[a-z0-9_]+", route) or not isinstance(module, str) or not re.fullmatch(r"[a-z0-9_]+", module) or not isinstance(actions, list) or not all(isinstance(a, str) for a in actions):
            raise RetrievalError("invalid_config", "Invalid source runtime route definition")
        if route in valid or route in SUPPORTED.get(source, {}):
            raise RetrievalError("invalid_config", "Duplicate source runtime route")
        valid[route] = {"module": module, "actions": set(actions)}
    return valid


def implemented_routes(source):
    routes = dict(SUPPORTED.get(source, {}))
    routes.update({key: value["actions"] for key, value in runtime_routes(source).items()})
    return routes


def _url_identity(url):
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    host = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or "/"
    if host in {"douyin.com", "www.douyin.com", "jingxuan.douyin.com"}:
        video_path = r"/m/video/([0-9]+)" if host == "jingxuan.douyin.com" else r"/video/([0-9]+)"
        match = re.fullmatch(video_path, path)
        if match:
            return f"https://www.douyin.com/video/{match[1]}"
    clean_query = [(key, val) for key, val in parse_qsl(parsed.query, keep_blank_values=True)
                   if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid"}]
    return urlunsplit((parsed.scheme.lower(), host, path, urlencode(clean_query), ""))


def deduplicate(source, items, seen=None):
    known = seen if seen is not None else set()
    output, removed = [], 0
    for item in items:
        keys = []
        if item.get("id") is not None:
            keys.append(("id", source, str(item["id"])))
        if item.get("url") and item.get("kind") not in {"comment", "reply", "transcript_segment", "indicator_observation"}:
            identity = _url_identity(item["url"])
            if identity:
                keys.append(("url", identity))
        if keys and any(key in known for key in keys):
            removed += 1
        else:
            output.append(item)
            known.update(keys)
    return output, removed


def detect_source(target, *, network_check=False):
    parsed = urlsplit(target)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host == "duckduckgo.com" or host.endswith(".duckduckgo.com"):
        # Keep ordinary pages such as the help center readable via the website adapter.
        if network_check or not parsed.path.strip("/") or "q" in dict(parse_qsl(parsed.query)):
            return "duckduckgo_web"
        return "website"
    if host == "weixin.qq.com" and parsed.path.startswith("/sph/"):
        return "wechat_channels"
    matches = {
        "github": ("github.com",), "youtube": ("youtube.com", "youtu.be"),
        "reddit": ("reddit.com",), "xiaohongshu": ("xiaohongshu.com", "xhslink.com", "rednote.com"),
        "douyin": ("douyin.com",), "wechat_mp": ("mp.weixin.qq.com",),
        "kuaishou": ("kuaishou.com",), "guba": ("guba.eastmoney.com",), "x": ("x.com", "twitter.com"),
        "weibo": ("weibo.com", "weibo.cn"), "hacker_news": ("news.ycombinator.com",),
        "zhihu": ("zhihu.com",), "bilibili": ("bilibili.com", "b23.tv"), "tieba": ("tieba.baidu.com",),
        "xueqiu": ("xueqiu.com",), "36kr": ("36kr.com",),
        "crossref": ("doi.org", "dx.doi.org"), "openalex": ("openalex.org",),
        "arxiv": ("arxiv.org",), "pubmed": ("pubmed.ncbi.nlm.nih.gov",),
        "hugging_face": ("huggingface.co",), "federal_register": ("federalregister.gov",), "v2ex": ("v2ex.com",),
        "mastodon": ("mastodon.social",),
        "congress_gov": ("api.congress.gov",),
        "fred": ("fred.stlouisfed.org",),
        "bluesky": ("bsky.app",),
        "csdn": ("csdn.net",), "juejin": ("juejin.cn",), "cnblogs": ("cnblogs.com",),
        "segmentfault": ("segmentfault.com",), "oschina": ("oschina.net",), "medium": ("medium.com",),
        "toutiao": ("toutiao.com",), "douban": ("douban.com",),
        "substack": ("substack.com",), "discord": ("discord.com", "discordapp.com"),
        "stack_exchange": ("stackoverflow.com", "stackexchange.com"), "mediawiki": ("wikipedia.org",),
        "yandex_web": ("yandex.com", "yandex.ru"), "sec_edgar": ("sec.gov",), "world_bank": ("worldbank.org",),
    }
    for source, hosts in matches.items():
        if any(host == x or host.endswith("." + x) for x in hosts):
            return source
    return "website" if host else None


def delegated_action(source, route, action):
    source_data = details(source)
    if not source_data:
        return None
    entry = next((r for r in source_data.get("routes", []) if r.get("id") == route), None)
    if not entry:
        return None
    aliases = {"read.auto": {"read.issues", "read.pull_requests", "read.files"},
               "list.comments": {"list.comments", "list.article_comments", "list.comment_threads"},
               "list.replies": {"list.replies", "list.article_replies"},
               "read.article": {"read.article", "read.public_article"}}
    expected = aliases.get(action, {action})
    matched = expected.intersection(entry.get("verified_actions", []))
    return {"documented_action": sorted(matched)[0], "transport": entry.get("transport"),
            "credentials": entry.get("credentials"), "evidence_urls": entry.get("evidence_urls", [])} if matched else None


def configured(config, source, route):
    cfg = source_config(config, source)
    if route in {"github_api", "algolia_hn_search", "hacker_news_official_api", "stack_exchange_api", "public_html", "rss", "mediawiki_action_api", "world_bank_indicators_api_v2", "crossref_api", "openalex_api", "arxiv_api", "pubmed_eutils", "huggingface_public_api", "federal_register_api", "v2ex_public_api", "bluesky_public_api", "eastmoney_site_api", "guba_public_html", "juejin_public_site_api", "csdn_public_site_api"}:
        return True
    if route == "opencli":
        return None if shutil.which("opencli") else False
    if route == "data_api":
        return bool(env_value(cfg.get("api_key_env", "YOUTUBE_API_KEY")))
    if route == "transcript_api":
        return importlib.util.find_spec("youtube_transcript_api") is not None
    if route == "reddit_oauth":
        return all(bool(env_value(cfg.get(key, default))) for key, default in
                   [("client_id_env", "REDDIT_CLIENT_ID"), ("client_secret_env", "REDDIT_CLIENT_SECRET"), ("user_agent_env", "REDDIT_USER_AGENT")])
    if route == "discourse_api":
        return bool(cfg.get("base_url"))
    if route == "mastodon_api":
        return True
    if route == "congress_api":
        return bool(env_value(cfg.get("api_key_env", "CONGRESS_API_KEY")))
    if route == "discord_official_api":
        ids = (str(cfg.get("guild_id") or ""), str(cfg.get("channel_id") or ""))
        return bool(all(re.fullmatch(r"[1-9]\d{0,19}", value) for value in ids)
                    and env_value(cfg.get("token_env", "DISCORD_BOT_TOKEN")))
    if route == "fred_api":
        return bool(env_value(cfg.get("api_key_env", "FRED_API_KEY")))
    if route == "sec_edgar_api":
        return bool(env_value(cfg.get("user_agent_env", "SEC_EDGAR_USER_AGENT")))
    if route == "searxng":
        return bool(config.get("providers", {}).get("searxng", {}).get("base_url"))
    return None


def catalog(config, args):
    rows = []
    network = getattr(args, "network", None) or config.get("network_profile")
    if not network and not args.source:
        return {"status": "setup_required", "sources": [], "count": 0,
                "error": "Choose a network and category before viewing source choices",
                "network_choices": ["china", "international"], "scenario_choices": sorted(profiles.SCENARIOS)}
    selected_scenarios = [args.scenario] if getattr(args, "scenario", None) else config.get("scenarios", ["general"])
    for item in all_sources():
        sid = item["id"]
        if (args.source and sid != args.source) or (not args.source and sid in profiles.WEB_INDEX_SOURCES):
            continue
        if args.region and item["region"].lower() != args.region.lower():
            continue
        if args.domain and args.domain not in item["domains"]:
            continue
        if not args.source and not set(selected_scenarios).intersection(profiles.source_groups(sid)):
            continue
        allowed = profiles.allowed_source(network, sid)
        recommended = sid not in profiles.MANUAL_ONLY and sid not in profiles.WEB_INDEX_SOURCES
        if sid == "duckduckgo_web":
            recommended = allowed and enabled(config, sid) and config.get("routing_mode") != "manual"
        if not allowed and not args.source:
            continue
        if getattr(args, "recommended_only", False) and not recommended:
            continue
        if args.enabled_only and (not enabled(config, sid) or not allowed):
            continue
        implemented = implemented_routes(sid)
        actions = item["documented_actions"] + [a for values in implemented.values() for a in values]
        actions += list(HOST_BROWSER_ACTIONS.get(sid, set()))
        actions += list(HOST_APP_ACTIONS.get(sid, set()))
        if sid in HOST_INDEX_DOMAINS:
            actions.append("search.content")
        if args.action and not any(a.startswith(args.action) for a in actions):
            continue
        host_routes = {}
        if sid in HOST_BROWSER_ACTIONS:
            host_routes["host_browser"] = sorted(HOST_BROWSER_ACTIONS[sid])
        if sid in HOST_APP_ACTIONS:
            host_routes["host_app"] = sorted(HOST_APP_ACTIONS[sid])
        if sid in HOST_INDEX_DOMAINS:
            host_routes["host_web_index"] = ["search.content"]
        rows.append({**item, "enabled": enabled(config, sid) and allowed,
                     "network_allowed": allowed, "scenarios": profiles.source_groups(sid),
                     "network_evidence": profiles.network_summary(sid),
                     "automatic_candidate": recommended, "access": profiles.access_summary(config, sid),
                     "implemented_routes": {k: sorted(v) for k, v in implemented.items()},
                     "host_routes": host_routes})
    if args.source:
        if not rows:
            raise RetrievalError("not_found", "Source is not in the supplied catalog")
        rows[0]["details"] = details(args.source)
    return {"status": "ok", "count": len(rows), "sources": rows}


def doctor(config, args, client):
    source_ids = [args.source] if args.source else list(config.get("enabled_sources", []))
    rows = []
    for sid in source_ids:
        detail = details(sid)
        if detail is None and sid not in SUPPORTED:
            rows.append({"source": sid, "status": "not_found"})
            continue
        implemented = implemented_routes(sid)
        route_names = list(implemented)
        if sid in HOST_BROWSER_ACTIONS:
            route_names.append("host_browser")
        if sid in HOST_APP_ACTIONS:
            route_names.append("host_app")
        if sid in HOST_INDEX_DOMAINS:
            route_names.append("host_web_index")
        for entry in (detail or {}).get("routes", []):
            if entry["id"] not in route_names:
                route_names.append(entry["id"])
        access_config = public_access_config(config, sid)
        routes = []
        for route in route_names:
            permitted = profiles.authorization_allowed(config, sid) or route not in profiles.AUTH_ONLY_ROUTES
            routes.append({"route": route, "configured": configured(access_config, sid, route) if permitted else False,
                           "supported_actions": sorted(implemented.get(route, [])),
                           "host_actions": sorted(HOST_BROWSER_ACTIONS.get(sid, [])) if route == "host_browser" else sorted(HOST_APP_ACTIONS.get(sid, [])) if route == "host_app" else ["search.content"] if route == "host_web_index" else [],
                           "live_check": client.checks.get(f"{sid}:{route}", {"status": "not_checked"})})
        rows.append({"source": sid, "registered": detail is not None, "enabled": enabled(config, sid),
                     "access": profiles.access_summary(config, sid), "routes": routes})
    if args.live:
        if not args.source or not args.query:
            raise RetrievalError("invalid_request", "A live check requires --source and --query, to avoid sweeping all sources")
        action = DEFAULT_SEARCH.get(args.source)
        if not action:
            raise RetrievalError("not_implemented", "No search check is implemented for this source")
        before = client.calls
        checked = invoke(client, config, args.source, action, args.query, 1, once=args.once)
        if checked.get("route") and client.calls > before:
            client.checks[f"{args.source}:{checked['route']}"] = {"status": checked["status"], "checked_at": now(), "action": action}
            client._save()
        rows[0]["live_result"] = {k: checked.get(k) for k in ("route", "action", "status", "error", "setup_hint")}
    return {"status": "ok", "sources": rows}


def invoke(client, config, source, action, target, limit, **kwargs):
    """Try public access before credentials; never treat transport failures as login evidence."""
    if config.get("auth_policy") != "anonymous_first":
        return _invoke_route(client, config, source, action, target, limit, **kwargs)
    public = dict(config, _access_phase="anonymous")
    output = _invoke_route(client, public, source, action, target, limit, **kwargs)
    output["access_phase"] = "anonymous"
    if output.get("status") == "requires_host":
        request = output.get("host_request", {})
        if request.get("transport") in {"host_browser", "host_app"}:
            request.update(access_mode="anonymous_first", initial_access="anonymous", allow_login=True,
                           authentication_trigger="explicit_login_or_key_requirement",
                           reuse_session="only_after_authentication_required",
                           skip_on=["captcha", "security_block", "access_denied", "timeout", "rate_limited"])
            output["setup_hint"] = ("Try the selected action anonymously first. Only if the actual action explicitly requires login or a key, "
                                    "reuse an existing authorized session; otherwise guide the user through the official login. "
                                    "Do not ask for a separate authentication preference. Skip CAPTCHAs, security blocks and network failures. "
                                    "This handoff is not retrieved content.")
        return output
    attempts = output.get("attempts", [])
    deferred = {"authentication_not_enabled", "deferred_authentication"}
    meaningful = [a for a in attempts if a.get("status") not in deferred]
    needs_auth = output.get("status") == "authentication_required"
    # An exact credential-only route has no public equivalent in the local adapter.
    if output.get("status") in deferred and not meaningful:
        routes = implemented_routes(source)
        needs_auth = any(action in routes.get(a.get("route"), set()) or
                         (a.get("route") == "host_app" and action in HOST_APP_ACTIONS.get(source, set())) or
                         delegated_action(source, a.get("route"), action)
                         for a in attempts)
    if not needs_auth:
        if meaningful and output.get("status") in deferred:
            last = meaningful[-1]
            return {**output, "status": last["status"], "route": last["route"],
                    "error": last.get("error"), "setup_hint": last.get("setup_hint")}
        return output
    authenticated = dict(config, _access_phase="authenticated")
    retried = _invoke_route(client, authenticated, source, action, target, limit, **kwargs)
    retried["access_phase"] = "authenticated"
    retried["anonymous_attempt"] = {"status": output["status"], "route": output.get("route"),
                                     "reason": "explicit_authentication_requirement" if meaningful else "credential_only_route"}
    if retried.get("status") == "requires_host":
        retried.setdefault("host_request", {}).update(access_mode="authentication_required", initial_access="authenticated",
                                                      allow_login=True, authentication_trigger="credential_only_route")
    return retried


def _invoke_route(client, config, source, action, target, limit, *, once=False, cursor=None, parent_id=None, route_override=None, skip_routes=None,
                  country=None, start_year=None, end_year=None, ddg_region=None):
    if source not in SUPPORTED and details(source) is None:
        return fail(source, None, action, RetrievalError("not_found", "Unknown source"))
    network = config.get("network_profile")
    if network not in {"china", "international"}:
        return fail(source, None, action, RetrievalError("setup_required", "Select a network mode before retrieval", "Run profile, then setup with the user's explicit choice"))
    if config.get("source_selection_complete") is False:
        return fail(source, None, action, RetrievalError("source_selection_required", "Choose supplemental sources before retrieval",
                    "Run setup with explicit --sources; existing preferences are not migrated automatically"))
    if network == "china":
        if source == "web":
            return fail(source, None, action, RetrievalError("network_restricted", "A generic web provider has no known China-network classification", "Use baidu_web or change the network mode"))
        if source in {"website", "rss"}:
            detected = detect_source(target, network_check=True)
            if detected not in {None, "website"} and not profiles.allowed_source(network, detected):
                return fail(source, None, action, RetrievalError("network_restricted", "Target is a known international source"))
            try:
                domestic = profiles.domestic_target(target, source_config(config, source).get("china_domains", []))
            except ValueError as exc:
                return fail(source, None, action, RetrievalError("invalid_config", str(exc)))
            if not domestic:
                return fail(source, None, action, RetrievalError("network_restricted", "This URL is outside the known China-source domains", "Have the user classify a China domain in china_domains, or select international mode"))
        elif not profiles.allowed_source(network, source):
            return fail(source, None, action, RetrievalError("network_restricted", "Source is outside the selected China network mode", "Select international mode before using this source"))
        if source not in {"website", "rss"} and not action.startswith("search.") and urlsplit(target).scheme in {"http", "https"} and not profiles.domestic_target(target):
            return fail(source, None, action, RetrievalError("network_restricted", "URL is outside the known China-source domains"))
    # The generic web/template routes are explicitly selected by an agent or user.
    if source not in {"website", "rss", "web"} and not enabled(config, source, once):
        return fail(source, None, action, RetrievalError("disabled", "Source is disabled in the user configuration"))
    if source in {"website", "rss"} and config.get("source_selection_complete") is True:
        actual = detect_source(target)
        if actual and actual not in {"website", "rss"} and not enabled(config, actual, once):
            return fail(source, None, action, RetrievalError("disabled", "Target platform is not selected in the user configuration"))
    auth_allowed = profiles.authorization_allowed(config, source)
    if config.get("auth_policy") != "anonymous_first" and not auth_allowed and ((action.startswith("search.") and source in profiles.SEARCH_AUTH)
                             or (source == "github" and action == "search.code")):
        return fail(source, None, action, RetrievalError("authentication_not_enabled", "Authenticated access was not selected for this search",
                    "Skip this action unless the user chooses authenticated access for this source"))
    config = public_access_config(config, source)
    available = implemented_routes(source)
    custom = runtime_routes(source)
    defaults = [route for route, actions in available.items() if action in actions]
    if action in HOST_BROWSER_ACTIONS.get(source, set()):
        defaults.append("host_browser")
    # OpenCLI accepts numeric comment targets and no Weibo cursor; desktop
    # post URLs can use base62 identifiers. Preserve configured overrides.
    if (source == "weibo" and action in HOST_BROWSER_ACTIONS["weibo"]
            and (cursor is not None or (action == "list.comments" and _weibo_browser_post(target)
                                        and not urlsplit(target).path.rstrip("/").rsplit("/", 1)[-1].isdigit()))):
        defaults.remove("host_browser")
        defaults.insert(0, "host_browser")
    if action in HOST_APP_ACTIONS.get(source, set()):
        defaults.append("host_app")
    if (action == "search.content" and source in HOST_INDEX_DOMAINS
            and config.get("web_provider") in ("host_web", "duckduckgo_web")):
        defaults.append("host_web_index")
    routes = source_routes(config, source, action, defaults)
    if route_override:
        routes = [route_override]
    routes = [route for route in routes if route not in (skip_routes or [])]
    attempts = []
    for route in routes:
        if not auth_allowed and (route in profiles.AUTH_ONLY_ROUTES or route == "host_app"):
            attempts.append({"route": route,
                             "status": "deferred_authentication" if config.get("auth_policy") == "anonymous_first" else "authentication_not_enabled",
                             "error": "Credential route is deferred until the public action requires authentication"})
            continue
        if route == "host_web_index" and network == "china":
            attempts.append({"route": route, "status": "network_restricted", "error": "Host web provider is not classified for China mode"})
            continue
        if route == "host_web_index" and action == "search.content" and source in HOST_INDEX_DOMAINS:
            domain = HOST_INDEX_DOMAINS[source]
            request = {"query": target, "domain": domain, "limit": limit, "cursor": cursor,
                       "action": action, "transport": "host_web_index", "network_profile": network}
            if (web_provider(config) == "duckduckgo_web" and config.get("routing_mode") != "manual"
                    and "host_browser" not in (skip_routes or [])):
                try:
                    request.update(_duckduckgo_search(target, action, ddg_region, cursor, domain))
                except RetrievalError as exc:
                    return fail(source, route, action, exc)
            return result(source, route, action, status="requires_host", scope="indexed",
                          error="Indexed discovery must be performed by an available host web-search tool",
                          hint="Search only the named domain and label the results as index coverage, not native platform search",
                          host_request=request, attempts=attempts)
        if route == "host_browser" and action in HOST_BROWSER_ACTIONS.get(source, set()):
            if source in profiles.WEB_INDEX_SOURCES:
                request = {"target": target, "query": target, "limit": limit, "cursor": cursor,
                           "action": action, "transport": "host_browser", "provider": source,
                           "network_profile": network}
                if source == "duckduckgo_web":
                    try:
                        request.update(_duckduckgo_search(target, action, ddg_region, cursor))
                    except RetrievalError as exc:
                        return fail(source, route, action, exc)
                return result(source, route, action, status="requires_host", scope="indexed",
                              error="Web-index search must be performed in the host browser",
                              hint="Use the named engine, mark advertisements, and open a result separately to read it",
                              host_request=request, attempts=attempts)
            publication_url = None
            if source == "guba" and action in {"read.thread", "list.comments", "list.replies"}:
                try:
                    board, ident = importlib.import_module("mss.adapters.guba")._thread_target(target)
                except RetrievalError as exc:
                    return fail(source, route, action, exc)
                target = f"https://guba.eastmoney.com/news,{board},{ident}.html"
            if source == "oschina" and action == "list.news" and target != "project":
                return fail(source, route, action, RetrievalError("invalid_target", "OSChina news list currently supports only the project category"))
            if source == "juejin" and action in {"list.comments", "list.replies"}:
                if not _juejin_browser_article(target):
                    return fail(source, route, action, RetrievalError("invalid_target", "Juejin browser discussion requires an article ID or HTTPS article URL"))
                if action == "list.replies" and not re.fullmatch(r"\d{1,20}", str(parent_id or "")):
                    return fail(source, route, action, RetrievalError("invalid_request", "Juejin replies require a parent comment ID"))
                if cursor is not None:
                    if attempts:
                        continue
                    return fail(source, route, action, RetrievalError("invalid_cursor", "Juejin browser handoff does not accept API reply cursors"))
            if source == "bluesky":
                if action in {"read.post", "list.comments", "list.replies"} and not _bluesky_browser_post(target):
                    if attempts:
                        continue
                    return fail(source, route, action, RetrievalError("invalid_target", "Bluesky browser discussion requires an HTTPS post URL"))
                if cursor is not None:
                    if attempts:
                        continue
                    return fail(source, route, action, RetrievalError("invalid_cursor", "Bluesky browser handoff does not accept API snapshot cursors"))
            if source == "toutiao" and action == "list.replies":
                if not _toutiao_browser_article(target):
                    return fail(source, route, action, RetrievalError("invalid_target", "Toutiao replies require an HTTPS article URL"))
                if cursor is not None:
                    return fail(source, route, action, RetrievalError("invalid_cursor", "Toutiao browser reply cursors are not supported"))
            if source == "substack" and action == "search.publication_articles":
                publication_url = source_config(config, source).get("publication_url")
                if publication_url is None or publication_url == "":
                    return fail(source, route, action, RetrievalError("not_configured", "Substack publication search requires sources.substack.publication_url"))
                if not _substack_publication_url(publication_url):
                    return fail(source, route, action, RetrievalError("invalid_config", "Substack publication_url must be an HTTPS publication root on substack.com"))
            if source == "weibo" and action in {"read.post", "list.comments", "list.replies"} and not _weibo_browser_post(target):
                return fail(source, route, action, RetrievalError("invalid_target", "Weibo browser discussion requires an HTTPS desktop post URL"))
            if source == "cnblogs" and action in {"list.comments", "list.replies"} and not _cnblogs_browser_article(target):
                return fail(source, route, action, RetrievalError("invalid_target", "Cnblogs comments require an HTTPS blog article URL"))
            if source == "xueqiu" and action in {"read.post", "list.comments", "list.replies"} and not _xueqiu_browser_post(target):
                return fail(source, route, action, RetrievalError("invalid_target", "Xueqiu discussion requires an HTTPS numeric user/post URL"))
            if source == "douban" and action in {"list.comments", "list.replies"}:
                parsed = urlsplit(target)
                if (parsed.scheme != "https" or parsed.netloc.lower() not in {"douban.com", "www.douban.com"}
                        or parsed.username or parsed.password or not re.fullmatch(r"/group/topic/\d+/?", parsed.path)):
                    return fail(source, route, action, RetrievalError("invalid_target", "Douban comments and replies require a group topic URL"))
            if source == "medium" and action in {"list.comments", "list.replies"}:
                parsed = urlsplit(target)
                host = (parsed.hostname or "").lower()
                if (parsed.scheme != "https" or parsed.netloc.lower() != host
                        or not (host == "medium.com" or host.endswith(".medium.com"))):
                    return fail(source, route, action, RetrievalError("invalid_target", "Medium comments and replies require an HTTPS medium.com URL"))
            if source == "substack" and action == "list.comments":
                parsed = urlsplit(target)
                host = (parsed.hostname or "").lower()
                if (parsed.scheme != "https" or parsed.netloc.lower() != host
                        or not host.endswith(".substack.com")
                        or not re.fullmatch(r"/p/[^/]+(?:/comments)?/?", parsed.path)):
                    return fail(source, route, action, RetrievalError("invalid_target", "Substack comments require an HTTPS publication article or comments URL"))
            if source == "segmentfault" and action in {"read.question", "list.answers"}:
                parsed = urlsplit(target)
                if (parsed.scheme != "https" or parsed.netloc.lower() not in {"segmentfault.com", "www.segmentfault.com"}
                        or not re.fullmatch(r"/q/\d+(?:/a-\d+)?/?", parsed.path)):
                    return fail(source, route, action, RetrievalError("invalid_target", "SegmentFault questions and answers require a question URL"))
            host_request = {"target": target, "limit": limit, "cursor": cursor, "parent_id": parent_id,
                            "action": action, "transport": "host_browser", "network_profile": network,
                            "access_mode": "authorized" if auth_allowed else "public_only", "allow_login": auth_allowed}
            if (source, action) in {("juejin", "search.articles"), ("guba", "search.threads")}:
                if not target.strip():
                    return fail(source, route, action, RetrievalError("invalid_request", "Search query must not be empty"))
                if cursor is not None:
                    return fail(source, route, action, RetrievalError("invalid_cursor", "Native browser search does not accept API cursors"))
                search_base, query_key = ("https://juejin.cn/search", "query") if source == "juejin" else ("https://so.eastmoney.com/tiezi/s", "keyword")
                host_request.update(query=target, search_url=search_base + "?" + urlencode({query_key: target}),
                                    expected_scope="native_platform_search")
            if publication_url is not None:
                host_request["publication_url"] = publication_url
            return result(source, route, action, status="requires_host",
                          error="Browser access must be performed by an available host browser",
                          hint=("Use an available browser and read only visible content; reuse an existing authorized session first, and request login only if this action requires it. "
                                if auth_allowed else "Read public content only; do not initiate login or use authenticated access. If public access is blocked, skip this action and report the reason. ")
                               + "Preserve the actual scope and login status; browser handoff is not retrieved content.",
                          host_request=host_request, attempts=attempts)
        if route == "host_app" and action in HOST_APP_ACTIONS.get(source, set()):
            return result(source, route, action, status="requires_host",
                          error="Desktop app access must be performed by an available host app tool",
                          hint="Use the existing authorized WeChat desktop session; read only visible content and preserve unknown parent IDs",
                          host_request={"target": target, "limit": limit, "cursor": cursor, "parent_id": parent_id,
                                            "action": action, "transport": "host_app", "app": "WeChat", "network_profile": network,
                                            "access_mode": "authorized", "allow_login": True}, attempts=attempts)
        if action not in available.get(route, set()):
            delegated = delegated_action(source, route, action)
            if delegated:
                if not auth_allowed:
                    attempts.append({"route": route,
                                     "status": "deferred_authentication" if config.get("auth_policy") == "anonymous_first" else "authentication_not_enabled",
                                     "error": "Connected session is deferred until the public action requires authentication"})
                    continue
                return result(source, route, action, status="requires_host", error="This route must be called through the host's connected tool",
                              hint="Discover the selected tool's current schema, call only the requested read-only action, and normalize its actual response",
                              host_request={"target": target, "limit": limit, "cursor": cursor, "parent_id": parent_id,
                                            "network_profile": network, **delegated}, attempts=attempts)
            # Routes for other objects are not failures and must not hide a
            # meaningful error from a route that actually supports this action.
            continue
        try:
            kwargs = {"cursor": cursor, "parent_id": parent_id, "country": country, "start_year": start_year, "end_year": end_year}
            if route == "github_api":
                output = github.run(client, config, action, target, limit, **kwargs)
            elif route == "data_api":
                output = media.youtube(client, config, action, target, limit, **kwargs)
            elif route == "transcript_api":
                output = media.transcript(client, config, action, target, limit, **kwargs)
            elif route == "reddit_oauth":
                output = media.reddit(client, config, action, target, limit, **kwargs)
            elif route == "opencli":
                output = opencli.run(client, config, source, action, target, limit, **kwargs)
            elif route in {"algolia_hn_search", "hacker_news_official_api"}:
                output = communities.hn(client, config, action, target, limit, **kwargs)
            elif route == "stack_exchange_api":
                output = communities.stack(client, config, action, target, limit, **kwargs)
            elif route == "discourse_api":
                output = communities.discourse(client, config, action, target, limit, **kwargs)
            elif route == "mediawiki_action_api":
                output = generic.mediawiki(client, config, action, target, limit, **kwargs)
            elif route == "public_html":
                output = generic.read_html(client, config, source, action, target, limit, **kwargs)
            elif route == "rss":
                output = generic.rss(client, config, source, action, target, limit, **kwargs)
            elif route == "searxng":
                output = generic.searxng(client, config, action, target, limit, **kwargs)
            elif route == "world_bank_indicators_api_v2":
                output = indicators.world_bank(client, config, action, target, limit, **kwargs)
            elif route in custom:
                try:
                    module = importlib.import_module(f"mss.adapters.{custom[route]['module']}")
                    output = module.run(client, config, source, action, target, limit, **kwargs)
                except (ImportError, AttributeError) as exc:
                    raise RetrievalError("not_implemented", "Configured source adapter is missing or invalid") from exc
            else:
                raise RetrievalError("not_implemented", "Route is not implemented")
            if not isinstance(output, dict) or not isinstance(output.get("items"), list) or "status" not in output:
                raise RetrievalError("invalid_response", "Adapter did not return the required result contract")
            output["items"], removed = deduplicate(source, output["items"])
            output["retrieved_count"] = len(output["items"])
            output["duplicates_removed"] = removed
            output["attempts"] = attempts
            return output
        except RetrievalError as exc:
            attempts.append({"route": route, "status": exc.status, "error": exc.message, "setup_hint": exc.hint})
            if exc.status in {"budget_exhausted", "invalid_target", "invalid_cursor", "invalid_config", "invalid_request", "security_block"}:
                break
        except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
            attempts.append({"route": route, "status": "invalid_response", "error": f"Adapter could not interpret the response ({type(exc).__name__})", "setup_hint": "Check the installed backend version and its current response schema"})
    if attempts:
        last = attempts[-1]
        return result(source, last["route"], action, status=last["status"], error=last.get("error"), hint=last.get("setup_hint"), attempts=attempts)
    return fail(source, None, action, RetrievalError("not_implemented", "No configured route supports this exact action", "Check catalog details or configure an applicable connected host tool"))


def search(config, args, client):
    if config.get("network_profile") not in {"china", "international"}:
        return {"status": "setup_required", "results": [], "error": "Select a network mode before retrieval"}
    if config.get("source_selection_complete") is False:
        return {"status": "source_selection_required", "results": [], "error": "Choose supplemental sources before retrieval"}
    scenario = getattr(args, "scenario", None) or (args.domain if args.domain in profiles.SCENARIOS else None)
    if not args.sources and config.get("routing_mode") == "manual":
        return {"status": "source_selection_required", "results": [], "error": "Choose sources for this request"}
    if not args.sources and scenario and scenario not in config.get("scenarios", ["general"]):
        return {"status": "scenario_not_enabled", "results": [], "error": f"Scenario {scenario} is not selected in the profile"}
    # An unscoped web search uses one index. Never fan it out to saved platforms too.
    use_default_index = (not args.sources and not scenario and not args.domain
                         and (not args.kind or f"search.{args.kind}" in HOST_BROWSER_ACTIONS["duckduckgo_web"])
                         and args.route in (None, "host_browser") and web_provider(config) == "duckduckgo_web")
    if args.sources:
        chosen = list(dict.fromkeys(s.strip() for s in args.sources.split(",")))
    elif use_default_index:
        chosen = ["duckduckgo_web"]
    else:
        chosen = list(config.get("enabled_sources", []))
        allowed_regions = {str(region).lower() for region in config.get("regions", ["CN", "Global"])}
        region_by_source = {item["id"]: item["region"].lower() for item in all_sources()}
        chosen = [sid for sid in chosen if region_by_source.get(sid) in allowed_regions and enabled(config, sid)]
        scenarios = {scenario} if scenario else set(config.get("scenarios", ["general"]))
        chosen = [sid for sid in chosen if profiles.allowed_source(config["network_profile"], sid)
                  and scenarios.intersection(profiles.source_groups(sid))
                  and (config.get("source_selection_complete") is True or sid not in profiles.MANUAL_ONLY)]
    ddg_region = getattr(args, "ddg_region", None)
    if ddg_region is not None:
        if "duckduckgo_web" not in chosen:
            raise RetrievalError("invalid_request", "--ddg-region requires DuckDuckGo search")
        if ddg_region not in DDG_REGIONS:
            raise RetrievalError("invalid_request", "Expected a DuckDuckGo region code such as cn-zh")
    if args.domain:
        domain_path = ROOT / "domains" / f"{args.domain}.json"
        if not domain_path.is_file() or "/" in args.domain or "\\" in args.domain:
            raise RetrievalError("invalid_request", "Unknown domain")
        recommended = json_file(domain_path)["sources"]
        if not args.sources:
            chosen = [sid for sid in recommended if sid in chosen]
    # Explicit source lists are honored within the same per-wave budget.
    maximum = int(config.get("limits", {}).get("max_sources_per_wave", 3))
    if maximum < 1:
        raise RetrievalError("invalid_config", "max_sources_per_wave must be positive")
    if args.sources and len(chosen) > maximum:
        raise RetrievalError("budget_exceeded", f"Requested {len(chosen)} sources; the per-wave maximum is {maximum}")
    chosen = chosen[:maximum]
    if not chosen:
        return {"status": "not_configured", "results": [], "error": "No enabled sources match this request"}
    client.next_wave(int(config.get("limits", {}).get("max_waves", 2)))
    outputs = []
    for sid in chosen:
        sid = sid.strip()
        action = f"search.{args.kind}" if args.kind else DEFAULT_SEARCH.get(sid, "search.content")
        outputs.append(invoke(client, config, sid, action, args.query, args.limit, once=args.once, cursor=args.cursor,
                              route_override=args.route, skip_routes=args.skip_route, ddg_region=ddg_region))
    seen = set()
    for output in outputs:
        output["items"], removed = deduplicate(output["source"], output.get("items", []), seen)
        output["retrieved_count"] = len(output["items"])
        output["duplicates_removed"] = output.get("duplicates_removed", 0) + removed
        if getattr(args, "brief", False):
            compact_search_result(output)
    states = {row["status"] for row in outputs}
    overall = "ok" if states == {"ok"} else "partial" if "ok" in states or "partial" in states else "requires_host" if "requires_host" in states else "unavailable"
    return {"status": overall, "results": outputs}


def compact_search_result(output):
    previews = []
    for item in output["items"]:
        text = item.get("text")
        if isinstance(text, str) and len(text) > SEARCH_PREVIEW_CHARS:
            item = {**item, "text": text[:SEARCH_PREVIEW_CHARS], "text_truncated": True}
        previews.append(item)
    output["items"] = previews
    if "host_request" in output:
        output["host_request"]["preview_chars"] = SEARCH_PREVIEW_CHARS


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", help="Path to TOML configuration")
    p.add_argument("--profile", help="Path to the separate network preference JSON")
    p.add_argument("--run-state", help="Optional shared, sequential run-state JSON for call budget")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("profile", help="Inspect first-use choices and current profile without network calls")
    configure = sub.add_parser("configure", help="Open a loopback source-selection page; no credentials are collected")
    configure.add_argument("--port", type=int, default=0)
    setup = sub.add_parser("setup", help="Save explicit network, scenario, and routing choices")
    setup.add_argument("--network", required=True, choices=["china", "international"])
    setup.add_argument("--scenarios", default="general", help="Comma-separated scenarios")
    setup.add_argument("--routing", default="auto", choices=["auto", "manual"])
    setup.add_argument("--sources", help="Explicitly chosen source IDs, or none to select no sources")
    setup.add_argument("--replace", action="store_true", help="Replace an existing profile after the user changes preferences")
    cat = sub.add_parser("catalog")
    cat.add_argument("--source")
    cat.add_argument("--region")
    cat.add_argument("--domain")
    cat.add_argument("--action")
    cat.add_argument("--scenario", choices=sorted(profiles.SCENARIOS))
    cat.add_argument("--network", choices=["china", "international"], help="Read-only preview for the chosen network")
    cat.add_argument("--available-only", action="store_true")
    cat.add_argument("--recommended-only", action="store_true")
    cat.add_argument("--enabled-only", action="store_true")
    diag = sub.add_parser("doctor")
    diag.add_argument("--source")
    diag.add_argument("--live", action="store_true")
    diag.add_argument("--query")
    diag.add_argument("--once", action="store_true")
    search_parser = sub.add_parser("search")
    search_parser.add_argument("query")
    search_parser.add_argument("--sources", help="Comma-separated source IDs. Unscoped international auto search defaults to DuckDuckGo")
    search_parser.add_argument("--domain")
    search_parser.add_argument("--scenario", choices=sorted(profiles.SCENARIOS))
    search_parser.add_argument("--kind", help="Exact search object, e.g. issues or videos")
    search_parser.add_argument("--ddg-region", help="Optional DuckDuckGo result region (kl), e.g. cn-zh")
    search_parser.add_argument("--limit", type=int)
    search_parser.add_argument("--brief", action="store_true", help="Preview search text; default to at most three results per source")
    search_parser.add_argument("--cursor")
    search_parser.add_argument("--once", action="store_true")
    search_parser.add_argument("--route", help="Explicitly requested one-time route")
    search_parser.add_argument("--skip-route", action="append", default=[])
    query_parser = sub.add_parser("query", help="Query structured data, rather than search posts")
    query_parser.add_argument("indicator", help="Exact indicator code")
    query_parser.add_argument("--source", required=True, choices=["world_bank"])
    query_parser.add_argument("--country", required=True)
    query_parser.add_argument("--start-year", type=int)
    query_parser.add_argument("--end-year", type=int)
    query_parser.add_argument("--limit", type=int)
    query_parser.add_argument("--cursor")
    query_parser.add_argument("--once", action="store_true")
    query_parser.add_argument("--route")
    query_parser.add_argument("--skip-route", action="append", default=[])
    for name in ("read", "expand"):
        sp = sub.add_parser(name)
        sp.add_argument("target")
        sp.add_argument("--source")
        sp.add_argument("--limit", type=int)
        sp.add_argument("--cursor")
        sp.add_argument("--once", action="store_true")
        sp.add_argument("--route", help="Explicitly requested one-time route")
        sp.add_argument("--skip-route", action="append", default=[])
        if name == "expand":
            sp.add_argument("--relation", required=True, choices=["comments", "replies", "transcript", "answers", "posts", "feed", "discussions", "topics", "bills", "observations", "announcements", "newsflash", "news", "hot", "recommended", "short_reviews", "countries"])
            sp.add_argument("--parent-id")
    record = sub.add_parser("record-host")
    record.add_argument("--calls", type=int, default=1)
    record.add_argument("--bytes", type=int, default=0)
    return p


def main():
    args = parser().parse_args()
    try:
        if args.command == "configure":
            from mss.configuration_ui import serve
            serve(args.config, args.profile, args.port)
            return 0
        if args.command == "setup":
            if args.sources is None:
                print(json.dumps({"status": "source_selection_required", "error": "Choose sources explicitly; selecting a category does not enable its sources",
                                  "setup_hint": "Preview catalog --network <network> --scenario <scenario>; then use --sources <IDs|none>"}))
                return 2
            data = {"version": 3, "network": args.network, "routing": args.routing,
                    "scenarios": [s.strip() for s in args.scenarios.split(",")],
                    "sources": [] if args.sources == "none" else [s.strip() for s in args.sources.split(",")]}
            try:
                path = profiles.save_profile(data, args.config, args.profile, args.replace)
            except ValueError as exc:
                raise RetrievalError("invalid_config", str(exc)) from exc
            print(json.dumps({"status": "ok", "profile": data, "profile_path": str(path),
                              "selected_sources": data["sources"],
                              "auth_policy": "anonymous_first",
                              "access": {s: profiles.access_summary({"auth_policy": "anonymous_first"}, s) for s in data["sources"]},
                              "automatic_candidates": [s for s in data["sources"] if s not in profiles.MANUAL_ONLY]}, ensure_ascii=False))
            return 0
        config, config_path = load_config(args.config, args.profile)
        maximum = int(config.get("limits", {}).get("max_backend_calls", 12))
        if not 1 <= maximum <= 10000:
            raise RetrievalError("invalid_config", "max_backend_calls must be between 1 and 10000")
        client = Client(maximum=maximum, state_path=args.run_state)
        if hasattr(args, "limit") and args.limit is None:
            key = "results_per_source" if args.command in {"search", "query"} else "comments_per_item" if args.command == "expand" else "read_items"
            args.limit = int(config.get("limits", {}).get(key, 5))
            if args.command == "search" and args.brief:
                args.limit = min(args.limit, 3)
        if hasattr(args, "limit") and not 1 <= args.limit <= 100:
            raise RetrievalError("invalid_request", "Limit must be between 1 and 100")
        if args.command == "profile":
            output = {"status": "ok", "configured": config.get("network_profile") is not None and config.get("source_selection_complete") is True,
                      "network": config.get("network_profile"), "routing": config.get("routing_mode"),
                      "default_web_provider": web_provider(config) if config.get("routing_mode") != "manual" else None,
                      "scenarios": config.get("scenarios"), "profile_path": config.get("profile_path"),
                      "selected_sources": config.get("enabled_sources", []), "auth_policy": "anonymous_first",
                      "source_selection_required": config.get("source_selection_complete") is not True,
                      "network_choices": ["china", "international"], "scenario_choices": sorted(profiles.SCENARIOS),
                      "automatic_candidates": [s for s in config.get("enabled_sources", []) if s not in profiles.MANUAL_ONLY]}
        elif args.command == "catalog":
            output = catalog(config, args)
        elif args.command == "doctor":
            output = doctor(config, args, client)
        elif args.command == "search":
            output = search(config, args, client)
        elif args.command == "query":
            output = invoke(client, config, args.source, "query.indicator_series", args.indicator, args.limit, once=args.once,
                            cursor=args.cursor, country=args.country, start_year=args.start_year, end_year=args.end_year,
                            route_override=args.route, skip_routes=args.skip_route)
        elif args.command == "record-host":
            if not args.run_state or args.calls < 0 or args.bytes < 0:
                raise RetrievalError("invalid_request", "record-host requires --run-state and non-negative counts")
            client.consume(args.calls)
            client.account(args.bytes)
            output = {"status": "ok"}
        else:
            source = args.source or detect_source(args.target)
            if not source:
                raise RetrievalError("invalid_target", "Provide --source when the target is not a recognizable URL")
            if args.command == "read":
                if source == "hugging_face" and re.search(r"/discussions/\d+/?$", urlsplit(args.target).path):
                    action = "read.discussion"
                elif source == "hugging_face" and re.fullmatch(r"/?datasets/[^/]+/[^/]+/?", urlsplit(args.target).path):
                    action = "read.dataset"
                elif source == "hugging_face" and re.fullmatch(r"/?spaces/[^/]+/[^/]+/?", urlsplit(args.target).path):
                    action = "read.space"
                elif source == "congress_gov" and re.fullmatch(r"[A-Za-z]\d{6}", urlsplit(args.target).path.rstrip("/").rsplit("/", 1)[-1]):
                    action = "read.member"
                elif source == "douban" and re.fullmatch(r"/group/topic/\d+/?", urlsplit(args.target).path):
                    action = "read.group_topic"
                elif source == "segmentfault" and re.fullmatch(r"/q/\d+(?:/a-\d+)?/?", urlsplit(args.target).path):
                    action = "read.question"
                else:
                    action = DEFAULT_READ.get(source, "read.content")
            elif args.relation == "transcript":
                action = "read.transcript"
            elif args.relation == "feed":
                action = "list.feed"
            else:
                action = f"list.{args.relation}"
            output = invoke(client, config, source, action, args.target, args.limit, once=args.once, cursor=args.cursor,
                            parent_id=getattr(args, "parent_id", None), route_override=args.route, skip_routes=args.skip_route)
        output["metrics"] = {"backend_calls": client.calls, "search_waves": client.waves, "response_bytes": client.bytes,
                             "token_usage": None, "cost": None, "config_path": config_path}
        print(json.dumps(output, ensure_ascii=False, separators=(",", ":")))
        if output.get("status") == "requires_host":
            return 3
        if output.get("status") not in {"ok", "partial"}:
            return 1
    except FileExistsError:
        print(json.dumps({"status": "profile_exists", "error": "Profile already exists",
                          "setup_hint": "Use --replace only when the user has requested new preferences"}, ensure_ascii=False))
        return 2
    except (RetrievalError, ValueError, OSError, json.JSONDecodeError) as exc:
        status = exc.status if isinstance(exc, RetrievalError) else "invalid_config"
        message = exc.message if isinstance(exc, RetrievalError) else f"{type(exc).__name__}: could not load configuration or run state"
        print(json.dumps({"status": status, "error": message, "setup_hint": getattr(exc, "hint", None)}, ensure_ascii=False))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
