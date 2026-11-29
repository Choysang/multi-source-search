import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import retrieve
from mss.core import DEFAULT_CONFIG


class SourceChoiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.profile = Path(self.temp.name) / "profile.json"
        self.config = Path(self.temp.name) / "config.toml"
        self.config.write_text("", encoding="utf-8")

    def cli(self, *args):
        run = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(ROOT / "scripts/retrieve.py"),
             "--config", str(self.config), "--profile", str(self.profile), *args],
            capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        return run.returncode, json.loads(run.stdout)

    def setup_sources(self, sources="juejin,guba", scenarios="programming,finance"):
        args = ["setup", "--network", "china", "--scenarios", scenarios, "--sources", sources]
        return self.cli(*args)

    def test_setup_does_not_enable_a_category_without_explicit_source_choices(self):
        code, out = self.cli("setup", "--network", "china", "--scenarios", "programming")
        self.assertNotEqual(code, 0)
        self.assertEqual(out["status"], "source_selection_required")
        self.assertFalse(self.profile.exists())

    def test_only_selected_sources_are_enabled_and_empty_choice_is_supported(self):
        self.assertEqual(self.setup_sources()[0], 0)
        _, out = self.cli("profile")
        self.assertEqual(out["selected_sources"], ["juejin", "guba"])
        self.assertNotIn("authorized_sources", out)
        self.assertEqual(out["auth_policy"], "anonymous_first")
        _, result = self.cli("search", "python", "--sources", "csdn")
        self.assertEqual(result["results"][0]["status"], "disabled")
        self.assertEqual(result["metrics"]["backend_calls"], 0)
        self.assertEqual(self.cli("setup", "--network", "china", "--sources", "none", "--replace")[0], 0)
        _, result = self.cli("search", "test")
        self.assertEqual(result["results"], [])
        self.assertEqual(result["metrics"]["backend_calls"], 0)

    def test_default_catalog_hides_unselected_specialized_categories(self):
        self.assertEqual(self.setup_sources("xiaohongshu", "general")[0], 0)
        _, catalog = self.cli("catalog")
        ids = {x["id"] for x in catalog["sources"]}
        self.assertIn("xiaohongshu", ids)
        self.assertNotIn("baidu_web", ids)
        self.assertNotIn("juejin", ids)
        self.assertNotIn("guba", ids)
        _, preview = self.cli("catalog", "--network", "china", "--scenario", "finance")
        self.assertIn("guba", {x["id"] for x in preview["sources"]})
        self.assertNotIn("juejin", {x["id"] for x in preview["sources"]})

    def test_source_choices_cannot_escape_network_or_category(self):
        for sources, scenarios in (
            ("github", "programming"),
            ("guba", "general"),
            ("unknown", "general"),
            ("baidu_web", "general"),
        ):
            with self.subTest(sources=sources, scenarios=scenarios):
                code, _ = self.setup_sources(sources, scenarios)
                self.assertNotEqual(code, 0)
                self.assertFalse(self.profile.exists())

    def test_selected_source_search_and_reads_start_anonymously(self):
        self.setup_sources("xiaohongshu", "general")
        _, search = self.cli("search", "headphones", "--sources", "xiaohongshu", "--once", "--route", "host_browser")
        self.assertEqual(search["results"][0]["status"], "requires_host")
        self.assertEqual(search["metrics"]["backend_calls"], 0)
        code, read = self.cli("read", "https://www.xiaohongshu.com/explore/123", "--route", "host_browser")
        self.assertEqual(code, 3)
        self.assertEqual(read["host_request"]["access_mode"], "anonymous_first")
        self.assertEqual(read["host_request"]["initial_access"], "anonymous")

    def test_selected_source_allows_session_reuse_only_after_actual_requirement(self):
        self.setup_sources("xiaohongshu", "general")
        code, out = self.cli("search", "headphones", "--sources", "xiaohongshu", "--route", "host_browser")
        self.assertEqual(code, 3)
        request = out["results"][0]["host_request"]
        self.assertEqual(request["access_mode"], "anonymous_first")
        self.assertEqual(request["reuse_session"], "only_after_authentication_required")
        self.assertTrue(request["allow_login"])
        self.assertEqual(out["results"][0]["items"], [])

    def test_native_keyword_handoffs_preserve_queries_and_first_party_scope(self):
        self.setup_sources()
        query = "C++ & python"
        for sid, action, host, key in (
            ("juejin", "search.articles", "juejin.cn", "query"),
            ("guba", "search.threads", "so.eastmoney.com", "keyword"),
        ):
            with self.subTest(source=sid):
                code, out = self.cli("search", query, "--sources", sid, "--brief")
                self.assertEqual(code, 3)
                row = out["results"][0]
                self.assertEqual(row["action"], action)
                req = row["host_request"]
                url = urlsplit(req["search_url"])
                self.assertEqual(url.scheme, "https")
                self.assertEqual(url.hostname, host)
                self.assertEqual(parse_qs(url.query)[key], [query])
                self.assertEqual(req["expected_scope"], "native_platform_search")
                self.assertEqual(req["initial_access"], "anonymous")
                self.assertEqual(req["limit"], 3)
                self.assertEqual(req["preview_chars"], 240)
                self.assertEqual(row["items"], [])

    def test_brief_search_respects_explicit_limit(self):
        self.setup_sources()
        _, out = self.cli("search", "python", "--sources", "juejin", "--brief", "--limit", "7")
        self.assertEqual(out["results"][0]["host_request"]["limit"], 7)

    def test_legacy_profile_requires_source_selection_without_silently_migrating(self):
        data = {"version": 1, "network": "international", "routing": "auto", "scenarios": ["general"]}
        self.profile.write_text(json.dumps(data), encoding="utf-8")
        before = self.profile.read_bytes()
        _, out = self.cli("search", "test", "--sources", "youtube", "--once", "--route", "host_browser")
        self.assertEqual(out["status"], "source_selection_required")
        self.assertEqual(out["metrics"]["backend_calls"], 0)
        self.assertEqual(self.profile.read_bytes(), before)

    def test_public_mode_does_not_attach_existing_api_credentials(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config.update(network_profile="international", enabled_sources=["github"],
                      auth_policy="anonymous_first", source_selection_complete=True)
        client = Mock()
        client.json.return_value = ({"items": []}, {})
        with patch.dict(os.environ, {"GITHUB_TOKEN": "private-test-token"}):
            out = retrieve.invoke(client, config, "github", "search.issues", "repo:python/cpython asyncio", 2)
        self.assertEqual(out["status"], "ok")
        headers = client.json.call_args.kwargs["headers"]
        self.assertNotIn("Authorization", headers)
        self.assertNotIn("private-test-token", str(out))

    def test_unselected_source_does_not_inspect_credentials(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config.update(network_profile="international", enabled_sources=[],
                      auth_policy="anonymous_first", source_selection_complete=True)
        client = Mock()
        with patch("retrieve.env_value", side_effect=AssertionError("credential inspection is not authorized")):
            out = retrieve.invoke(client, config, "fred", "search.series", "gdp", 1)
        self.assertEqual(out["status"], "disabled")
        client.json.assert_not_called()

    def test_once_selected_key_only_source_reports_missing_key_without_an_extra_preference(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config.update(network_profile="international", enabled_sources=[],
                      auth_policy="anonymous_first", source_selection_complete=True)
        client = Mock()
        with patch("mss.adapters.fred.env_value", return_value=None) as key:
            out = retrieve.invoke(client, config, "fred", "search.series", "gdp", 1, once=True)
        self.assertEqual(out["status"], "not_configured")
        self.assertEqual(out["anonymous_attempt"]["reason"], "credential_only_route")
        key.assert_called_once()
        client.json.assert_not_called()

    def test_generic_website_route_does_not_bypass_platform_selection(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config.update(network_profile="china", enabled_sources=["juejin"],
                      auth_policy="anonymous_first", source_selection_complete=True)
        client = Mock()
        out = retrieve.invoke(client, config, "website", "read.page",
                              "https://www.xueqiu.com/8445395748/416697117", 1)
        self.assertEqual(out["status"], "disabled")
        client.request.assert_not_called()

    def test_public_read_skips_browser_session_cli_and_returns_public_host_policy(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config.update(network_profile="china", enabled_sources=["xiaohongshu"],
                      auth_policy="anonymous_first", source_selection_complete=True)
        client = Mock()
        with patch("retrieve.opencli.run", side_effect=AssertionError("Do not use a connected session in public mode")):
            out = retrieve.invoke(client, config, "xiaohongshu", "read.note",
                                  "https://www.xiaohongshu.com/explore/123", 1)
        self.assertEqual(out["status"], "requires_host")
        self.assertEqual(out["host_request"]["initial_access"], "anonymous")
        self.assertEqual(out["host_request"]["reuse_session"], "only_after_authentication_required")

    def test_guba_topic_board_urls_are_validated_and_read_over_https(self):
        from mss.adapters import guba
        self.assertEqual(guba._thread_target("http://guba.eastmoney.com/news,bk0800,1779571733.html"),
                         ("bk0800", "1779571733"))
        client = Mock()
        client.request.return_value = (b'<div class="newstext"><div class="xeditor_content">Body</div></div>', {})
        out = guba.run(client, {}, "guba", "read.thread",
                       "http://guba.eastmoney.com/news,bk0800,1779571733.html", 1)
        self.assertEqual(client.request.call_args.args[0],
                         "https://guba.eastmoney.com/news,bk0800,1779571733.html")
        self.assertEqual(out["items"][0]["text"], "Body")
        config = copy.deepcopy(DEFAULT_CONFIG)
        config.update(network_profile="china", enabled_sources=["guba"],
                      auth_policy="anonymous_first", source_selection_complete=True)
        delegated = retrieve.invoke(Mock(), config, "guba", "list.comments",
                                    "http://guba.eastmoney.com/news,bk0800,1779571733.html", 2)
        self.assertEqual(delegated["host_request"]["target"], out["items"][0]["url"])
        for url in ("https://guba.eastmoney.com.evil.org/news,bk0800,1779571733.html",
                    "https://user@guba.eastmoney.com/news,bk0800,1779571733.html",
                    "https://guba.eastmoney.com/news,unverifiedboard,1779571733.html"):
            with self.subTest(url=url):
                with self.assertRaises(retrieve.RetrievalError):
                    guba._thread_target(url)


if __name__ == "__main__":
    unittest.main()
