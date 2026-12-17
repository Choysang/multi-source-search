"""Source choices and dated network classification; no silent network probing."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

SCENARIOS = {"general", "programming", "finance", "business", "academic", "public_affairs"}
WEB_INDEX_SOURCES = frozenset({"baidu_web", "yandex_web", "duckduckgo_web"})
CHINA_SOURCES = {
    "baidu_web", "xiaohongshu", "douyin", "weibo", "zhihu", "bilibili", "kuaishou",
    "toutiao", "wechat_mp", "wechat_channels", "tieba", "csdn", "juejin",
    "douban", "xueqiu", "guba", "eastmoney", "36kr", "cnblogs", "segmentfault", "oschina",
    "stack_exchange", "crossref", "openalex", "arxiv", "pubmed", "world_bank",
}
GROUPS = {
    "general": {*WEB_INDEX_SOURCES, "xiaohongshu", "douyin", "weibo", "zhihu", "bilibili",
                "kuaishou", "toutiao", "wechat_mp", "wechat_channels", "tieba", "douban", "reddit",
                "youtube", "x", "bluesky", "mastodon", "medium", "substack", "mediawiki", "discord"},
    "programming": {"csdn", "juejin", "v2ex", "cnblogs", "segmentfault", "oschina", "github",
                    "hacker_news", "stack_exchange", "hugging_face", "discourse", "discord", "reddit"},
    "finance": {"xueqiu", "guba", "eastmoney", "sec_edgar", "fred", "world_bank", "reddit"},
    "business": {"36kr"},
    "academic": {"crossref", "openalex", "arxiv", "pubmed", "hugging_face", "mediawiki"},
    "public_affairs": {"weibo", "x", "bluesky", "mastodon", "world_bank", "congress_gov", "federal_register"},
}

# Search is incomplete, needs a particular configured instance/credential, or
# has not been tested with a real account. Keep explicit selection available.
MANUAL_ONLY = {"kuaishou", "wechat_mp", "v2ex", "cnblogs", "oschina", "eastmoney",
               "fred", "sec_edgar", "discord", "world_bank", "congress_gov", "substack", "mastodon", "discourse"}
DOMESTIC_HOSTS = {
    "baidu.com", "xiaohongshu.com", "xhslink.com", "douyin.com", "iesdouyin.com", "weibo.com", "weibo.cn",
    "zhihu.com", "bilibili.com", "b23.tv", "kuaishou.com", "toutiao.com", "weixin.qq.com", "sogou.com",
    "csdn.net", "juejin.cn", "v2ex.com", "douban.com", "xueqiu.com", "eastmoney.com", "36kr.com",
    "cnblogs.com", "segmentfault.com", "oschina.net", "stackexchange.com", "stackoverflow.com",
    "crossref.org", "openalex.org", "arxiv.org", "ncbi.nlm.nih.gov", "worldbank.org",
}


def profile_path(config_path=None, override=None):
    location = override or os.environ.get("MSS_PROFILE")
    if location:
        return Path(location).expanduser()
    config_location = config_path or os.environ.get("MSS_CONFIG")
    if config_location:
        path = Path(config_location).expanduser()
        return path.with_name(path.name + ".profile.json")
    return Path.home() / ".config" / "multi-source-search" / "profile.json"


def validate_profile(data):
    if not isinstance(data, dict) or type(data.get("version")) is not int or data.get("version") not in {1, 2, 3}:
        raise ValueError("Profile must be a version 1, 2 or 3 object")
    fields = {"version", "network", "routing", "scenarios"}
    if data["version"] == 2:
        fields |= {"sources", "authorized_sources"}
    elif data["version"] == 3:
        fields.add("sources")
    if set(data) != fields:
        raise ValueError("Profile contains missing or unknown fields")
    if (not isinstance(data["network"], str) or data["network"] not in {"china", "international"} or
            not isinstance(data["routing"], str) or data["routing"] not in {"auto", "manual"}):
        raise ValueError("Invalid network or routing choice")
    scenarios = data["scenarios"]
    if (not isinstance(scenarios, list) or not scenarios or
            not all(isinstance(s, str) and s in SCENARIOS for s in scenarios) or len(set(scenarios)) != len(scenarios)):
        raise ValueError("Choose one or more distinct supported scenarios")
    if data["version"] in {2, 3}:
        pool = set().union(*(GROUPS[s] for s in scenarios))
        for field in (["sources", "authorized_sources"] if data["version"] == 2 else ["sources"]):
            values = data[field]
            if (not isinstance(values, list) or not all(isinstance(s, str) for s in values)
                    or len(set(values)) != len(values)):
                raise ValueError(f"{field} must be a list of distinct source IDs")
        if any(s not in pool or (data["version"] == 3 and not allowed_source(data["network"], s)) for s in data["sources"]):
            raise ValueError("Selected sources must belong to the selected network and scenarios")
        if data["version"] == 2 and not set(data["authorized_sources"]) <= set(data["sources"]):
            raise ValueError("Authenticated access is allowed only for selected sources")
    return data


SEARCH_AUTH = {
    "xiaohongshu": "login", "douyin": "login", "weibo": "login", "zhihu": "login",
    "x": "login", "bluesky": "login", "wechat_channels": "login",
    "mastodon": "user_token_and_instance_support", "fred": "api_key", "discord": "authorized_bot",
}
AUTH_ONLY_ROUTES = {"reddit_oauth", "data_api", "fred_api", "congress_api", "discord_official_api", "sec_edgar_api", "opencli"}


def authorization_allowed(config, source):
    if config.get("auth_policy") == "anonymous_first":
        return config.get("_access_phase") == "authenticated"
    # Internal callers without profile-derived access settings keep their contract.
    return "authorized_sources" not in config or source in config["authorized_sources"]


def access_summary(config, source):
    if config.get("auth_policy") == "anonymous_first":
        return {"access_mode": "anonymous_first", "initial_access": "anonymous",
                "authentication": "only_when_required", "session_state": "not_checked",
                "search_requirement_observed": SEARCH_AUTH.get(source, "public_or_action_specific")}
    allowed = authorization_allowed(config, source)
    requirement = SEARCH_AUTH.get(source, "public_or_action_specific")
    return {"access_mode": "authorized" if allowed else "public_only",
            "allow_login": allowed, "search_requirement": requirement,
            "search_auth_enabled": source not in SEARCH_AUTH or allowed,
            "session_state": "not_checked"}


def load_profile(config_path=None, override=None):
    path = profile_path(config_path, override)
    if not path.exists():
        return None, path
    with path.open(encoding="utf-8") as handle:
        return validate_profile(json.load(handle)), path


def save_profile(data, config_path=None, override=None, replace=False):
    validate_profile(data)
    if WEB_INDEX_SOURCES.intersection(data.get("sources", [])):
        raise ValueError("Web indexes are configured separately from supplemental platform choices")
    path = profile_path(config_path, override)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if not replace:
        # Exclusive creation prevents accidental overwrites and races.
        with path.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
    else:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            handle.write(payload)
            temp = handle.name
        try:
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    return path


def source_groups(source):
    return sorted(group for group, sources in GROUPS.items() if source in sources)


def allowed_source(network, source):
    return network == "international" or (network == "china" and source in CHINA_SOURCES)


def network_summary(source):
    if source == "duckduckgo_web":
        return {"china_status": "uncertain_or_variable", "china_allowed": False,
                "basis": "host_browser_timeout", "reviewed_on": "2026-12-18",
                "mainland_live_tested": False,
                "note": "浏览器访问超时，未验证大陆直连。kl=cn-zh 仅设置结果地区。"}
    if source in CHINA_SOURCES:
        status, note = "usually_reachable", "通常可在中国网络直连；未做大陆现场实测"
    elif source in {"v2ex", "github", "hacker_news", "discourse", "yandex_web", "sec_edgar", "fred", "congress_gov", "federal_register"}:
        status, note = "uncertain_or_variable", "可达性不确定或受网络/实例影响，中国模式默认剔除"
    else:
        status, note = "usually_restricted", "通常需要外网条件，中国模式剔除"
    return {"china_status": status, "china_allowed": source in CHINA_SOURCES,
            "basis": "user_accepted_common_knowledge", "reviewed_on": "2026-11-16",
            "mainland_live_tested": False, "note": note}


def recommended_sources(network, scenarios):
    # Preserve deliberate order; do not treat it as a ranking or access guarantee.
    order = ["xiaohongshu", "douyin", "zhihu", "weibo", "bilibili", "toutiao", "douban",
             "tieba", "wechat_channels", "reddit", "youtube", "x", "bluesky", "medium", "substack", "mastodon",
             "csdn", "juejin", "v2ex", "cnblogs", "segmentfault", "github", "stack_exchange", "hacker_news",
             "hugging_face", "discourse", "xueqiu", "guba", "eastmoney", "world_bank", "36kr", "crossref",
             "openalex", "arxiv", "pubmed", "mediawiki", "congress_gov", "federal_register"]
    pool = set().union(*(GROUPS[s] for s in scenarios))
    return [s for s in order if s in pool and s not in MANUAL_ONLY and allowed_source(network, s)]


def domestic_target(target, extra_hosts=()):
    if not isinstance(extra_hosts, (list, tuple)) or not all(isinstance(name, str) for name in extra_hosts):
        raise ValueError("china_domains must be a list of domain names")
    normalized = []
    for name in extra_hosts:
        name = name.lower().rstrip(".")
        if len(name) > 253 or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+", name):
            raise ValueError("china_domains must contain valid domain names")
        normalized.append(name)
    try:
        parts = urlsplit(target)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
            return False
        host = parts.hostname.lower().rstrip(".")
    except (ValueError, AttributeError):
        return False
    return any(host == name or host.endswith("." + name) for name in DOMESTIC_HOSTS | set(normalized))
