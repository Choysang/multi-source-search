import json
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from mss.configuration_ui import make_server


class ConfigurationUiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.profile = Path(self.temp.name) / "profile.json"
        config = Path(self.temp.name) / "config.toml"
        config.write_text("", encoding="utf-8")
        self.server = make_server(str(config), str(self.profile))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        _, page = self.get("/")
        self.token = re.search(r'name="mss-token" content="([A-Za-z0-9_-]+)"', page).group(1)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def get(self, path, headers=None):
        with urlopen(Request(self.base + path, headers=headers or {}), timeout=3) as response:
            return response.status, response.read().decode("utf-8")

    def post(self, payload, headers=None):
        chosen = {"Content-Type": "application/json", "X-MSS-Token": self.token}
        if headers:
            chosen.update(headers)
        req = Request(self.base + "/api/save", data=json.dumps(payload).encode(), headers=chosen)
        try:
            with urlopen(req, timeout=3) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def choices(self, **overrides):
        return {"network": "china", "routing": "auto", "scenarios": ["general", "programming"],
                "sources": ["juejin"], "revision": None, **overrides}

    def test_page_does_not_create_profile_or_read_credentials(self):
        _, raw = self.get("/api/state")
        state = json.loads(raw)
        self.assertFalse(self.profile.exists())
        self.assertIsNone(state["network"])
        self.assertEqual(state["selected_sources"], [])
        self.assertEqual(state["auth_policy"], "anonymous_first")
        groups = {g["id"]: g for g in state["groups"]}
        self.assertTrue(groups["general"]["expanded"])
        self.assertFalse(groups["programming"]["expanded"])
        self.assertFalse(groups["finance"]["expanded"])
        ids = [source["id"] for group in state["groups"] for source in group["sources"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertNotIn("baidu_web", ids)
        self.assertNotIn("yandex_web", ids)
        self.assertNotIn("duckduckgo_web", ids)
        self.assertNotIn("authorized_sources", raw)

    def test_save_and_readback_preserve_only_chosen_sources(self):
        code, result = self.post(self.choices())
        self.assertEqual(code, 200)
        saved = json.loads(self.profile.read_text(encoding="utf-8"))
        self.assertEqual(saved["sources"], ["juejin"])
        self.assertEqual(saved["version"], 3)
        self.assertNotIn("authorized_sources", saved)
        _, raw = self.get("/api/state")
        self.assertEqual(json.loads(raw)["selected_sources"], ["juejin"])
        self.assertEqual(result["revision"], json.loads(raw)["revision"])

    def test_empty_selection_can_be_saved(self):
        self.assertEqual(self.post(self.choices(sources=[]))[0], 200)
        self.assertEqual(json.loads(self.profile.read_text())["sources"], [])

    def test_cross_origin_and_missing_token_cannot_save(self):
        self.assertEqual(self.post(self.choices(), {"Origin": "https://untrusted.example"})[0], 403)
        self.assertEqual(self.post(self.choices(), {"X-MSS-Token": ""})[0], 403)
        self.assertFalse(self.profile.exists())

    def test_credentials_unknown_fields_and_network_mismatches_are_rejected(self):
        for payload in (self.choices(password="do-not-save"), self.choices(authorized_sources=["juejin"]),
                        self.choices(sources=["github"]), self.choices(sources=["guba"]),
                        self.choices(sources=["baidu_web"]),
                        self.choices(network="international", sources=["duckduckgo_web"]),
                        self.choices(network="international", sources=["yandex_web"])):
            with self.subTest(keys=list(payload)):
                self.assertEqual(self.post(payload)[0], 400)
        self.assertFalse(self.profile.exists())

    def test_concurrent_external_changes_are_not_overwritten(self):
        code, saved = self.post(self.choices())
        self.assertEqual(code, 200)
        original = self.profile.read_bytes()
        self.assertEqual(self.post(self.choices(sources=[]))[0], 409)
        self.assertEqual(self.profile.read_bytes(), original)
        next_payload = self.choices(sources=[], revision=saved["revision"])
        self.assertEqual(self.post(next_payload)[0], 200)

    def test_no_cors_or_file_serving_and_host_header_is_checked(self):
        with self.assertRaises(HTTPError) as caught:
            self.get("/api/state", {"Host": "untrusted.example"})
        self.assertEqual(caught.exception.code, 403)
        with self.assertRaises(HTTPError) as caught:
            self.get("/../scripts/retrieve.py")
        self.assertEqual(caught.exception.code, 404)
        with urlopen(self.base + "/", timeout=3) as response:
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
            self.assertIsNone(response.headers.get("Access-Control-Allow-Origin"))


if __name__ == "__main__":
    unittest.main()
