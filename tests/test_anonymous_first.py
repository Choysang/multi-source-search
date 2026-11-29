import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import retrieve
from mss import profiles
from mss.core import DEFAULT_CONFIG, RetrievalError, load_config


class AnonymousFirstTests(unittest.TestCase):
    def config(self, source):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config.update(network_profile="international", enabled_sources=[source],
                      source_selection_complete=True, auth_policy="anonymous_first")
        return config

    def test_selected_login_source_first_hands_off_anonymously_without_an_auth_choice(self):
        out = retrieve.invoke(Mock(), self.config("xiaohongshu"), "xiaohongshu", "search.notes", "coffee", 2)
        self.assertEqual(out["status"], "requires_host")
        request = out["host_request"]
        self.assertEqual(request["initial_access"], "anonymous")
        self.assertEqual(request["access_mode"], "anonymous_first")
        self.assertTrue(request["allow_login"])
        self.assertEqual(request["authentication_trigger"], "explicit_login_or_key_requirement")
        self.assertEqual(out["items"], [])

    def test_optional_token_is_unused_when_public_search_succeeds(self):
        client = Mock()
        client.json.return_value = ({"items": []}, {})
        with patch.dict(os.environ, {"GITHUB_TOKEN": "existing-private-token"}):
            out = retrieve.invoke(client, self.config("github"), "github", "search.issues", "python", 2)
        self.assertEqual(out["status"], "ok")
        self.assertNotIn("Authorization", client.json.call_args.kwargs["headers"])
        self.assertEqual(out["access_phase"], "anonymous")

    def test_explicit_401_retries_once_with_existing_token(self):
        client = Mock()
        client.json.side_effect = [RetrievalError("authentication_required", "HTTP 401"), ({"items": []}, {})]
        with patch.dict(os.environ, {"GITHUB_TOKEN": "existing-private-token"}):
            out = retrieve.invoke(client, self.config("github"), "github", "search.issues", "python", 2)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(client.json.call_count, 2)
        first, second = client.json.call_args_list
        self.assertNotIn("Authorization", first.kwargs["headers"])
        self.assertIn("Authorization", second.kwargs["headers"])
        self.assertEqual(out["access_phase"], "authenticated")

    def test_403_timeout_and_captcha_do_not_trigger_credentials(self):
        for status in ("access_denied", "backend_error", "rate_limited", "captcha_required"):
            with self.subTest(status=status):
                client = Mock()
                client.json.side_effect = RetrievalError(status, "blocked")
                with patch("mss.adapters.github.env_value", side_effect=lambda name: None if name is None else (_ for _ in ()).throw(AssertionError("must not inspect credentials"))):
                    out = retrieve.invoke(client, self.config("github"), "github", "search.issues", "python", 2)
                self.assertEqual(out["status"], status)
                self.assertEqual(client.json.call_count, 1)

    def test_youtube_public_browser_precedes_key_route(self):
        with patch("retrieve.env_value", side_effect=AssertionError("do not inspect key before public access")):
            out = retrieve.invoke(Mock(), self.config("youtube"), "youtube", "search.videos", "python", 2)
        self.assertEqual(out["route"], "host_browser")
        self.assertEqual(out["host_request"]["initial_access"], "anonymous")

    def test_old_v2_sources_remain_but_authorization_checkbox_is_ignored(self):
        with tempfile.TemporaryDirectory() as temp:
            config_path = Path(temp) / "config.toml"
            config_path.write_text("", encoding="utf-8")
            profile_path = Path(temp) / "profile.json"
            profile_path.write_text(json.dumps({"version": 2, "network": "china", "routing": "auto",
                                              "scenarios": ["general"], "sources": ["xiaohongshu"],
                                              "authorized_sources": []}), encoding="utf-8")
            before = profile_path.read_bytes()
            config, _ = load_config(str(config_path), str(profile_path))
            self.assertEqual(config["auth_policy"], "anonymous_first")
            self.assertNotIn("authorized_sources", config)
            self.assertEqual(config["enabled_sources"], ["xiaohongshu"])
            self.assertEqual(profile_path.read_bytes(), before)

    def test_setup_saves_v3_without_auth_field(self):
        with tempfile.TemporaryDirectory() as temp:
            profile = Path(temp) / "profile.json"
            run = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/retrieve.py"), "--profile", str(profile),
                                  "setup", "--network", "china", "--scenarios", "programming", "--sources", "juejin"],
                                 capture_output=True, text=True, encoding="utf-8", timeout=15)
            self.assertEqual(run.returncode, 0, run.stdout)
            saved = json.loads(profile.read_text(encoding="utf-8"))
            self.assertEqual(saved["version"], 3)
            self.assertNotIn("authorized_sources", saved)

    def test_china_uses_reachability_classification_not_website_language(self):
        self.assertFalse(profiles.allowed_source("china", "v2ex"))
        self.assertTrue(profiles.allowed_source("china", "pubmed"))
        self.assertFalse(profiles.allowed_source("china", "youtube"))
        summary = profiles.network_summary("pubmed")
        self.assertFalse(summary["mainland_live_tested"])
        self.assertEqual(summary["basis"], "user_accepted_common_knowledge")


if __name__ == "__main__":
    unittest.main()
