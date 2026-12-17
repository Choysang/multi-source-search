import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import retrieve
from mss import profiles
from mss.core import DEFAULT_CONFIG


class ProfileCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.profile = Path(self.temp.name) / "profile.json"
        self.env = dict(os.environ)
        self.env.pop("MSS_CONFIG", None)
        self.env.pop("MSS_PROFILE", None)
        self.env.pop("YOUTUBE_API_KEY", None)

    def cli(self, *args):
        command = [sys.executable, "-B", str(ROOT / "scripts" / "retrieve.py"), "--profile", str(self.profile), *args]
        process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=self.env, timeout=15)
        return process.returncode, json.loads(process.stdout)

    def setup_profile(self, network="china", scenarios="general", routing="auto", replace=False):
        selected = profiles.recommended_sources(network, scenarios.split(","))
        args = ["setup", "--network", network, "--scenarios", scenarios, "--routing", routing,
                "--sources", ",".join(selected) or "none"]
        if replace:
            args.append("--replace")
        return self.cli(*args)

    def test_first_use_has_no_network_activity_before_choice(self):
        code, status = self.cli("profile")
        self.assertEqual(code, 0)
        self.assertFalse(status["configured"])
        self.assertFalse(self.profile.exists())
        code, search = self.cli("search", "test", "--sources", "github", "--once")
        self.assertNotEqual(code, 0)
        self.assertEqual(search["status"], "setup_required")
        self.assertEqual(search["metrics"]["backend_calls"], 0)
        _, read = self.cli("read", "https://github.com/a/b", "--once")
        self.assertEqual(read["status"], "setup_required")
        self.assertEqual(read["metrics"]["backend_calls"], 0)

    def test_setup_is_explicit_and_existing_preferences_are_not_overwritten(self):
        code, created = self.setup_profile(scenarios="general,programming")
        self.assertEqual(code, 0)
        self.assertIn("csdn", created["automatic_candidates"])
        self.assertNotIn("github", created["automatic_candidates"])
        before = self.profile.read_bytes()
        code, _ = self.setup_profile("international")
        self.assertNotEqual(code, 0)
        self.assertEqual(before, self.profile.read_bytes())
        code, changed = self.setup_profile("international", "general", replace=True)
        self.assertEqual(code, 0)
        self.assertEqual(changed["profile"]["network"], "international")

    def test_china_network_guard_covers_once_overrides_url_templates_and_live_doctor(self):
        self.setup_profile()
        for command in (
            ("search", "test", "--sources", "youtube", "--once", "--route", "host_browser"),
            ("search", "test", "--sources", "duckduckgo_web", "--once", "--ddg-region", "cn-zh"),
            ("search", "test", "--sources", "web", "--once"),
            ("read", "https://github.com/a/b", "--source", "website", "--once"),
            ("expand", "https://github.com/a/b", "--source", "rss", "--relation", "feed", "--once"),
            ("read", "https://github.com/a/b", "--source", "xiaohongshu", "--once"),
            ("search", "test", "--sources", "juejin", "--once", "--route", "host_web_index"),
        ):
            with self.subTest(command=command):
                _, value = self.cli(*command)
                response = value.get("results", [value])[0]
                self.assertEqual(response["status"], "network_restricted")
                self.assertEqual(value["metrics"]["backend_calls"], 0)
        _, diagnosis = self.cli("doctor", "--source", "github", "--live", "--query", "test", "--once")
        self.assertEqual(diagnosis["sources"][0]["live_result"]["status"], "network_restricted")
        self.assertEqual(diagnosis["metrics"]["backend_calls"], 0)

    def test_china_general_and_specialized_candidates_remain_separate(self):
        self.setup_profile(scenarios="general,programming,finance")
        _, general = self.cli("catalog", "--scenario", "general", "--available-only", "--recommended-only")
        ids = {row["id"] for row in general["sources"]}
        self.assertIn("xiaohongshu", ids)
        self.assertNotIn("baidu_web", ids)
        self.assertNotIn("csdn", ids)
        self.assertNotIn("xueqiu", ids)
        self.assertNotIn("kuaishou", ids)
        self.assertNotIn("youtube", ids)
        _, technical = self.cli("catalog", "--scenario", "programming", "--available-only")
        self.assertIn("csdn", {row["id"] for row in technical["sources"]})
        self.assertNotIn("github", {row["id"] for row in technical["sources"]})
        _, search = self.cli("search", "test", "--scenario", "general", "--route", "host_browser")
        self.assertEqual(search["results"][0]["source"], "xiaohongshu")
        self.assertEqual(search["results"][0]["status"], "requires_host")

    def test_international_mode_keeps_discord_as_a_choice_and_yandex_for_one_time_use(self):
        self.setup_profile("international", "general,programming")
        _, catalog = self.cli("catalog", "--available-only")
        rows = {row["id"]: row for row in catalog["sources"]}
        self.assertIn("discord", rows)
        self.assertFalse(rows["discord"]["automatic_candidate"])
        self.assertNotIn("yandex_web", rows)
        _, lookup = self.cli("catalog", "--source", "yandex_web")
        self.assertFalse(lookup["sources"][0]["automatic_candidate"])
        _, result = self.cli("search", "test", "--sources", "yandex_web", "--once")
        self.assertEqual(result["results"][0]["status"], "requires_host")
        self.assertEqual(result["results"][0]["scope"], "indexed")

    def test_existing_web_index_choices_do_not_run_or_rewrite_the_profile(self):
        for version in (2, 3):
            with self.subTest(version=version):
                data = {"version": version, "network": "china", "routing": "auto",
                        "scenarios": ["general"], "sources": ["baidu_web"]}
                if version == 2:
                    data["authorized_sources"] = ["baidu_web"]
                self.profile.write_text(json.dumps(data), encoding="utf-8")
                saved = self.profile.read_bytes()
                _, profile = self.cli("profile")
                self.assertTrue(profile["configured"])
                self.assertEqual(profile["selected_sources"], [])
                _, implicit = self.cli("search", "test")
                self.assertEqual(implicit["results"], [])
                self.assertEqual(implicit["metrics"]["backend_calls"], 0)
                _, explicit = self.cli("search", "test", "--sources", "baidu_web", "--once")
                self.assertEqual(explicit["results"][0]["scope"], "indexed")
                self.assertEqual(self.profile.read_bytes(), saved)

    def test_manual_routing_and_unselected_scenario_do_not_guess_sources(self):
        self.setup_profile(routing="manual")
        _, search = self.cli("search", "test")
        self.assertEqual(search["status"], "source_selection_required")
        _, selected = self.cli("search", "test", "--sources", "baidu_web", "--once")
        self.assertEqual(selected["results"][0]["status"], "requires_host")
        self.setup_profile(routing="auto", replace=True)
        _, finance = self.cli("search", "test", "--scenario", "finance")
        self.assertEqual(finance["status"], "scenario_not_enabled")

    def test_invalid_profile_fields_fail_cleanly_without_network(self):
        self.profile.write_text(json.dumps({"version": 1, "network": [], "routing": "auto", "scenarios": ["general"]}), encoding="utf-8")
        code, result = self.cli("search", "test", "--sources", "github", "--once")
        self.assertNotEqual(code, 0)
        self.assertEqual(result["status"], "invalid_config")

    def test_profile_does_not_overwrite_existing_toml(self):
        config = Path(self.temp.name) / "settings.toml"
        original = 'enabled_sources = ["zhihu"]\n[sources.zhihu]\nroutes = ["host_browser"]\n'
        config.write_text(original, encoding="utf-8")
        command = [sys.executable, "-B", str(ROOT / "scripts" / "retrieve.py"), "--config", str(config),
                   "setup", "--network", "china", "--sources", "zhihu"]
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=self.env, timeout=15)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(config.read_text(encoding="utf-8"), original)
        profile = Path(str(config) + ".profile.json")
        self.assertTrue(profile.exists())
        from mss.core import load_config
        loaded, _ = load_config(str(config))
        self.assertEqual(loaded["enabled_sources"], ["zhihu"])

    def test_all_catalog_sources_have_scenarios(self):
        missing = [source["id"] for source in retrieve.all_sources() if not profiles.source_groups(source["id"])]
        self.assertEqual(missing, [])

    def test_automatic_candidates_have_an_implemented_or_host_search_action(self):
        for network in ("china", "international"):
            for scenario in profiles.SCENARIOS:
                for source in profiles.recommended_sources(network, [scenario]):
                    action = retrieve.DEFAULT_SEARCH.get(source, "search.content")
                    routes = retrieve.implemented_routes(source)
                    has_local = any(action in actions for actions in routes.values())
                    has_host = action in retrieve.HOST_BROWSER_ACTIONS.get(source, set()) or action in retrieve.HOST_APP_ACTIONS.get(source, set())
                    has_index = action == "search.content" and source in retrieve.HOST_INDEX_DOMAINS and network == "international"
                    with self.subTest(network=network, scenario=scenario, source=source):
                        self.assertTrue(has_local or has_host or has_index)

    def test_cn_generic_website_does_not_follow_cross_origin_redirects(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config["network_profile"] = "china"
        fake = unittest.mock.Mock()
        fake.request.return_value = (b"<p>text</p>", {"content-type": "text/html"})
        with patch("mss.adapters.generic._private_host", return_value=False):
            retrieve.invoke(fake, config, "website", "read.page", "https://www.zhihu.com/a", 1)
        self.assertTrue(fake.request.call_args.kwargs["same_origin"])

    def test_china_user_classified_site_works_but_known_global_platform_is_still_blocked(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config["network_profile"] = "china"
        config["sources"]["website"] = {"china_domains": ["example.cn", "github.com", "yandex.com", "duckduckgo.com"]}
        fake = unittest.mock.Mock()
        fake.request.return_value = (b"<p>text</p>", {"content-type": "text/html"})
        with patch("mss.adapters.generic._private_host", return_value=False):
            good = retrieve.invoke(fake, config, "website", "read.page", "https://news.example.cn/a", 1)
            self.assertEqual(good["status"], "ok")
            fake.reset_mock()
            self.assertEqual(retrieve.detect_source("https://duckduckgo.com/privacy"), "website")
            self.assertEqual(retrieve.detect_source("https://duckduckgo.com/?q=test"), "duckduckgo_web")
            for target in ("https://github.com/a/b", "https://yandex.com/search", "https://duckduckgo.com/?q=test",
                           "https://duckduckgo.com./?q=test", "https://duckduckgo.com/privacy"):
                out = retrieve.invoke(fake, config, "website", "read.page", target, 1)
                self.assertEqual(out["status"], "network_restricted")
            fake.request.assert_not_called()

    def test_china_custom_domain_configuration_rejects_urls_and_non_lists(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config["network_profile"] = "china"
        for value in ("example.cn", ["https://example.cn/path"]):
            config["sources"]["website"] = {"china_domains": value}
            out = retrieve.invoke(unittest.mock.Mock(), config, "website", "read.page", "https://example.cn/a", 1)
            self.assertEqual(out["status"], "invalid_config")


if __name__ == "__main__":
    unittest.main()
