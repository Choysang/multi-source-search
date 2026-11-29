"""Read messages only from the Discord guild and channel explicitly configured by the user."""

import re
from urllib.parse import urlsplit

from ..core import RetrievalError, env_value, result, source_config

ROUTE = "discord_official_api"
API = "https://discord.com/api/v10"


def _snowflake(value, label):
    value = str(value or "")
    if not value:
        raise RetrievalError("not_configured", f"Configure the Discord {label}")
    if not re.fullmatch(r"[1-9]\d{0,19}", value):
        raise RetrievalError("invalid_config", f"Configure a numeric Discord {label}")
    return value


def _target(value, guild, channel, *, message):
    parsed = urlsplit(value)
    if parsed.hostname:
        parts = parsed.path.strip("/").split("/")
        expected = 4 if message else 3
        if (parsed.scheme != "https" or parsed.hostname.lower() not in {"discord.com", "discordapp.com"}
                or len(parts) != expected or parts[:3] != ["channels", guild, channel]):
            raise RetrievalError("invalid_target", "Discord URL must match the configured guild and channel")
        ident = parts[3] if message else parts[2]
    else:
        ident = value
    if not re.fullmatch(r"[1-9]\d{0,19}", ident):
        raise RetrievalError("invalid_target", "Expected a numeric Discord message or channel ID")
    if not message and ident != channel:
        raise RetrievalError("invalid_target", "Channel must match the configured channel")
    return ident


def _item(row, guild, channel):
    if not isinstance(row, dict) or not re.fullmatch(r"[1-9]\d{0,19}", str(row.get("id") or "")):
        raise RetrievalError("invalid_response", "Discord returned a message without a valid ID")
    if str(row.get("channel_id") or "") != channel:
        raise RetrievalError("invalid_response", "Discord returned a message outside the configured channel")
    author = row.get("author") or {}
    reference = row.get("message_reference") or {}
    if not isinstance(author, dict) or not isinstance(reference, dict):
        raise RetrievalError("invalid_response", "Discord message metadata has an unexpected shape")
    content = row.get("content")
    if content is not None and not isinstance(content, str):
        raise RetrievalError("invalid_response", "Discord message content has an unexpected shape")
    referenced = reference.get("message_id")
    if referenced is None:
        reference_state = None
    elif "referenced_message" not in row:
        reference_state = "not_loaded"
    elif row["referenced_message"] is None:
        reference_state = "deleted"
    else:
        reference_state = "present"
    return {"id": str(row["id"]), "url": f"https://discord.com/channels/{guild}/{channel}/{row['id']}",
            "title": None, "text": content or None, "author": author.get("global_name") or author.get("username"),
            "published_at": row.get("timestamp"), "kind": "message", "parent_id": str(referenced) if referenced else None,
            "content_status": "present" if content else "empty_or_unavailable", "reference_state": reference_state}


def _search(client, guild, channel, headers, action, target, limit, cursor, parent_id):
    if cursor is not None and (not re.fullmatch(r"\d{1,4}", cursor) or int(cursor) > 9975):
        raise RetrievalError("invalid_cursor", "Discord search offset must be between 0 and 9975")
    offset = int(cursor or "0")
    size = min(limit, 25)
    params = {"channel_id": channel, "limit": size, "offset": offset}
    if action == "search.guild_messages":
        if not target or len(target) > 1024:
            raise RetrievalError("invalid_request", "Discord search content must be 1 to 1024 characters")
        params["content"] = target
    else:
        params["replied_to_message_id"] = _target(parent_id or target, guild, channel, message=True)
    data, _ = client.json(f"{API}/guilds/{guild}/messages/search", params=params, headers=headers)
    if isinstance(data, dict) and data.get("code") == 110000:
        return result("discord", ROUTE, action, status="index_pending", scope="configured_channel",
                      error="Discord has not finished indexing this community",
                      hint="Retry after the provider's delay", retry_after=data.get("retry_after"))
    groups = data.get("messages") if isinstance(data, dict) else None
    total = data.get("total_results") if isinstance(data, dict) else None
    if (not isinstance(groups, list) or not isinstance(total, int) or isinstance(total, bool) or total < 0
            or any(not isinstance(group, list) or len(group) != 1 for group in groups)):
        raise RetrievalError("invalid_response", "Discord search returned an unexpected shape")
    items = [_item(group[0], guild, channel) for group in groups]
    if len(items) > size:
        raise RetrievalError("invalid_response", "Discord returned more results than requested")
    next_offset = offset + size
    next_cursor = str(next_offset) if next_offset <= 9975 and total > next_offset else None
    partial = bool(data.get("doing_deep_historical_index")) or any(x["text"] is None for x in items)
    return result("discord", ROUTE, action, status="partial" if partial else "ok", items=items,
                  relation="replies" if action == "list.replies" else None, scope="configured_channel",
                  has_more=None, next_cursor=next_cursor, total_results_estimate=total,
                  hint="Result totals and message content can be incomplete; Discord may return fewer than the requested page size")


def run(client, config, source, action, target, limit, cursor=None, parent_id=None, **_):
    cfg = source_config(config, source)
    guild = _snowflake(cfg.get("guild_id"), "guild_id")
    channel = _snowflake(cfg.get("channel_id"), "channel_id")
    token = env_value(cfg.get("token_env", "DISCORD_BOT_TOKEN"))
    if not token:
        raise RetrievalError("not_configured", "Discord bot token is not configured",
                             "Use an authorized bot and store its token in the configured environment variable")
    headers = {"Authorization": f"Bot {token}"}
    if action in {"search.guild_messages", "list.replies"}:
        return _search(client, guild, channel, headers, action, target, limit, cursor, parent_id)
    if action == "read.message":
        if cursor is not None:
            raise RetrievalError("invalid_cursor", "Reading one Discord message does not accept a cursor")
        ident = _target(target, guild, channel, message=True)
        row, _ = client.json(f"{API}/channels/{channel}/messages/{ident}", headers=headers)
        item = _item(row, guild, channel)
        if item["id"] != ident:
            raise RetrievalError("invalid_response", "Discord returned a different message")
        return result(source, ROUTE, action, status="ok" if item["text"] else "partial", items=[item],
                      scope="configured_channel", has_more=False,
                      hint="Empty content may indicate an attachment-only message or restricted MESSAGE_CONTENT access")
    _target(target, guild, channel, message=False)
    if cursor is not None and not re.fullmatch(r"[1-9]\d{0,19}", cursor):
        raise RetrievalError("invalid_cursor", "Discord history cursor must be a message ID")
    rows, _ = client.json(f"{API}/channels/{channel}/messages", params={"limit": limit, "before": cursor}, headers=headers)
    if not isinstance(rows, list) or len(rows) > limit:
        raise RetrievalError("invalid_response", "Discord channel history returned an unexpected shape")
    items = [_item(row, guild, channel) for row in rows]
    partial = not items or any(x["text"] is None for x in items)
    return result(source, ROUTE, action, status="partial" if partial else "ok", items=items, relation="posts",
                  scope="configured_channel", has_more=None,
                  next_cursor=items[-1]["id"] if len(items) == limit else None,
                  hint="An empty history may also indicate missing READ_MESSAGE_HISTORY; content may be restricted")
