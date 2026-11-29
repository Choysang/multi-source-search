"""Loopback-only source selection. No credentials are accepted or displayed."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import profiles
from .core import ROOT, load_config

GROUP_NAMES = {"general": "通用搜索", "programming": "编程与技术", "finance": "金融与投资",
               "business": "商业与创业", "academic": "学术研究", "public_affairs": "公共事务"}


def revision(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def state(config_path=None, profile_override=None):
    config, _ = load_config(config_path, profile_override)
    rows = json.loads((ROOT / "sources/index.json").read_text(encoding="utf-8"))
    observations_path = ROOT / "assets/access-observations.json"
    observations = json.loads(observations_path.read_text(encoding="utf-8")) if observations_path.exists() else {}
    groups = [{"id": sid, "name": name, "expanded": sid == "general", "sources": []}
              for sid, name in GROUP_NAMES.items()]
    for row in rows:
        if row["id"] in profiles.WEB_INDEX_SOURCES:
            continue
        available_groups = profiles.source_groups(row["id"])
        owner = next(g for g in GROUP_NAMES if g in available_groups)
        group = next(g for g in groups if g["id"] == owner)
        group["sources"].append({"id": row["id"], "name": row["name"],
                                 "tags": row["tags"], "groups": available_groups,
                                 "network": profiles.network_summary(row["id"]),
                                 "observation": observations.get(row["id"], {})})
    return {"network": config.get("network_profile"), "routing": config.get("routing_mode", "auto"),
            "selected_sources": config.get("enabled_sources", []), "groups": groups,
            "auth_policy": "anonymous_first", "revision": revision(Path(config["profile_path"]))}


def make_server(config_path=None, profile_override=None, port=0):
    if type(port) is not int or not 0 <= port <= 65535:
        raise ValueError("Invalid port")
    token = secrets.token_urlsafe(32)
    target = profiles.profile_path(config_path, profile_override)
    write_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def allowed_host(self):
            return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}",
                                                 f"localhost:{self.server.server_port}"}

        def send(self, status, payload, content_type="application/json; charset=utf-8"):
            data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if not self.allowed_host():
                return self.send(403, {"error": "不允许此访问来源"})
            path = urlsplit(self.path).path
            if path in {"/", "/setup.css", "/setup.js"}:
                name = {"/": "setup.html", "/setup.css": "setup.css", "/setup.js": "setup.js"}[path]
                mime = {"/": "text/html", "/setup.css": "text/css", "/setup.js": "text/javascript"}[path]
                body = (ROOT / "assets" / name).read_bytes().replace(b"__MSS_CSRF_TOKEN__", token.encode("ascii"))
                return self.send(200, body, mime + "; charset=utf-8")
            if path == "/api/state":
                try:
                    return self.send(200, state(config_path, profile_override))
                except (OSError, ValueError) as exc:
                    return self.send(400, {"error": "配置读取失败，请在命令行检查现有配置"})
            return self.send(404, {"error": "未找到页面"})

        def do_POST(self):
            if not self.allowed_host():
                return self.send(403, {"error": "不允许此访问来源"})
            origin = self.headers.get("Origin")
            if origin and origin not in {f"http://127.0.0.1:{self.server.server_port}",
                                         f"http://localhost:{self.server.server_port}"}:
                return self.send(403, {"error": "不允许跨站保存"})
            supplied_token = self.headers.get("X-MSS-Token", "")
            if not supplied_token.isascii() or not hmac.compare_digest(supplied_token, token):
                return self.send(403, {"error": "页面已失效，请刷新后保存"})
            if urlsplit(self.path).path != "/api/save":
                return self.send(404, {"error": "未找到保存入口"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 32768 or self.headers.get_content_type() != "application/json":
                    raise ValueError("请提交有效的来源选择")
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(data, dict) or set(data) != {"network", "routing", "scenarios", "sources", "revision"}:
                    raise ValueError("只接受网络模式、分类和来源选择")
                profile = {"version": 3, **{k: data[k] for k in ("network", "routing", "scenarios", "sources")}}
                with write_lock:
                    if data["revision"] != revision(target):
                        return self.send(409, {"error": "配置已在其他位置改变，请重新载入后选择"})
                    profiles.save_profile(profile, config_path, profile_override, replace=target.exists())
                    saved_revision = revision(target)
                return self.send(200, {"saved": True, "revision": saved_revision, "selected_count": len(profile["sources"])})
            except (ValueError, UnicodeError):
                return self.send(400, {"error": "选择无效：来源须符合当前网络模式和分类"})
            except OSError:
                return self.send(500, {"error": "保存失败，选择已保留；请检查文件权限后重试"})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(config_path=None, profile_override=None, port=0):
    with make_server(config_path, profile_override, port) as server:
        print(json.dumps({"status": "ready", "url": f"http://127.0.0.1:{server.server_port}/",
                          "scope": "loopback_only", "auth_policy": "anonymous_first"}), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
