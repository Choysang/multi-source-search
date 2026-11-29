import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import retrieve
from mss.core import Client, DEFAULT_CONFIG, RetrievalError, result
from mss.adapters import communities, github, media, opencli


class FakeClient:
    def __init__(self, replies, maximum=12):
        self.replies = list(replies)
        self.maximum = maximum
        self.calls = 0
        self.bytes = 0
        self.requests = []

    def json(self, url, **kwargs):
        self.consume()
        self.requests.append((url, kwargs))
        answer = self.replies.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def consume(self, count=1):
        if self.calls + count > self.maximum:
            raise RetrievalError("budget_exhausted", "Backend call budget exhausted")
        self.calls += count

    def account(self, received):
        self.bytes += received


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.config = copy.deepcopy(DEFAULT_CONFIG)
        self.config["network_profile"] = "international"
        self.user_env = patch("mss.core._windows_user_env", return_value=None)
        self.user_env.start()
        self.addCleanup(self.user_env.stop)

    def test_catalog_preserves_sources_and_evidence_without_claiming_live(self):
        rows = retrieve.all_sources()
        self.assertGreaterEqual(len(rows), 43)
        self.assertTrue({"crossref", "openalex", "arxiv", "pubmed"}.issubset({row["id"] for row in rows}))
        source = retrieve.details("xiaohongshu")
        self.assertFalse(source["routes"][0]["live_tested"])
        self.assertIn("list.comments", source["routes"][0]["verified_actions"])
        self.assertTrue(source["routes"][0]["evidence_urls"])

    def test_implemented_routes_do_not_claim_design_only(self):
        for row in retrieve.all_sources():
            if retrieve.implemented_routes(row["id"]):
                with self.subTest(source=row["id"]):
                    self.assertNotEqual(retrieve.details(row["id"]).get("integration_status"), "design_only_not_installed")

    def test_disabled_source_never_called_and_explicit_once_does_not_change_config(self):
        client = FakeClient([])
        before = copy.deepcopy(self.config)
        output = retrieve.invoke(client, self.config, "youtube", "search.videos", "test", 3)
        self.assertEqual(output["status"], "disabled")
        self.assertEqual(client.calls, 0)
        with patch.dict(os.environ, {"YOUTUBE_API_KEY": ""}):
            output = retrieve.invoke(client, self.config, "youtube", "search.videos", "test", 3, once=True)
        self.assertEqual(output["status"], "requires_host")
        self.assertEqual(output["attempts"][0]["status"], "not_configured")
        self.assertEqual(self.config, before)

    def test_github_search_is_short_and_paginated(self):
        response = {"items": [{"id": 1, "html_url": "https://github.com/a/b/issues/1", "title": "issue", "body": "x" * 2000}], "incomplete_results": False}
        client = FakeClient([(response, {"link": '<https://api.github.com/?page=2>; rel="next"'})])
        output = github.run(client, self.config, "search.issues", "hello", 1)
        self.assertEqual(len(output["items"][0]["text"]), 500)
        self.assertEqual(output["next_cursor"], "2")
        self.assertEqual(output["status"], "ok")
        self.assertIn("is:issue", client.requests[0][1]["params"]["q"])

    def test_sanitized_live_github_fixture_maps_original_link(self):
        fixture = json.loads((ROOT / "tests" / "fixtures" / "github_issue_search.json").read_text(encoding="utf-8"))
        out = github.run(FakeClient([(fixture, {})]), self.config, "search.issues", "asyncio", 1)
        self.assertEqual(out["items"][0]["url"], "https://github.com/python/cpython/issues/161502")
        self.assertEqual(out["items"][0]["id"], "6246768398")

    def test_search_preview_preserves_result_identity_pagination_and_original_text(self):
        long_text = "原始讨论内容。" * 200
        item = {"id": "1", "url": "https://github.com/example/project/issues/1", "title": "Issue", "text": long_text}
        response = result("github", "rest", "search.issues", items=[item], scope="native",
                          has_more=True, next_cursor="2")
        args = retrieve.parser().parse_args(["search", "test", "--sources", "github", "--brief", "--limit", "1"])
        with patch("retrieve.invoke", return_value=copy.deepcopy(response)):
            preview = retrieve.search(self.config, args, Client())["results"][0]
        self.assertEqual(preview["items"], [{**item, "text": long_text[:240], "text_truncated": True}])
        self.assertTrue(preview["has_more"])
        self.assertEqual(preview["next_cursor"], "2")
        self.assertEqual(preview["scope"], "native")
        args.brief = False
        with patch("retrieve.invoke", return_value=copy.deepcopy(response)):
            full = retrieve.search(self.config, args, Client())["results"][0]
        self.assertEqual(full["items"][0]["text"], long_text)

    def test_malformed_backend_response_is_reported_as_failure(self):
        client = FakeClient([({"items": "unexpected"}, {})])
        out = retrieve.invoke(client, self.config, "github", "search.issues", "topic", 1)
        self.assertEqual(out["status"], "invalid_response")

    def test_direct_issue_read_has_no_search_or_comments_call(self):
        item = {"id": 9, "html_url": "https://github.com/a/b/issues/4", "title": "test", "body": "body"}
        client = FakeClient([(item, {})])
        output = retrieve.invoke(client, self.config, "github", "read.auto", item["html_url"], 2)
        self.assertEqual(output["action"], "read.issue")
        self.assertEqual(client.calls, 1)
        self.assertNotIn("search", client.requests[0][0])
        self.assertNotIn("comments", client.requests[0][0])

    def test_github_comments_preserve_parent_and_next_page(self):
        client = FakeClient([([{"id": 4, "body": "answer", "html_url": "https://github.com/a/b/issues/4#issuecomment-4"}], {"link": '<x>; rel="next"'})])
        target = "https://github.com/a/b/issues/4"
        output = github.run(client, self.config, "list.comments", target, 1)
        self.assertEqual(output["items"][0]["parent_id"], target)
        self.assertEqual(output["next_cursor"], "2")

    def test_douyin_comments_require_host_and_are_not_reported_empty(self):
        out = retrieve.invoke(FakeClient([]), self.config, "douyin", "list.comments", "https://www.douyin.com/video/123", 5, once=True)
        self.assertEqual(out["status"], "requires_host")
        self.assertEqual(out["route"], "host_browser")
        self.assertEqual(out["items"], [])

    def test_host_route_is_delegated_and_skip_allows_next_configured_route(self):
        self.config["sources"]["xiaohongshu"] = {"routes": ["xiaohongshu_mcp", "opencli"]}
        client = FakeClient([])
        first = retrieve.invoke(client, self.config, "xiaohongshu", "list.comments", "https://www.xiaohongshu.com/explore/1", 5, once=True)
        self.assertEqual(first["status"], "requires_host")
        self.assertEqual(first["host_request"]["documented_action"], "list.comments")
        with patch("mss.adapters.opencli.shutil.which", return_value=None):
            second = retrieve.invoke(client, self.config, "xiaohongshu", "list.comments", "x", 5, once=True, skip_routes=["xiaohongshu_mcp"])
        self.assertEqual(second["status"], "not_configured")
        self.assertEqual(second["route"], "opencli")

    def test_opencli_note_maps_content_and_preserves_url(self):
        rows = [{"field": "title", "value": "note"}, {"field": "author", "value": "author"}, {"field": "content", "value": "body"}]
        proc = subprocess.CompletedProcess([], 0, stdout=json.dumps(rows), stderr="")
        target = "https://www.xiaohongshu.com/explore/123?xsec_token=example"
        with patch("mss.adapters.opencli.shutil.which", return_value="opencli"), patch("mss.adapters.opencli.subprocess.run", return_value=proc) as call:
            out = opencli.run(FakeClient([]), self.config, "xiaohongshu", "read.note", target, 1)
        self.assertEqual(out["items"][0]["text"], "body")
        self.assertEqual(out["items"][0]["kind"], "note")
        self.assertEqual(out["items"][0]["url"], target)
        self.assertIn(target, call.call_args.args[0])

    def test_xiaohongshu_cannot_claim_parent_filtered_replies(self):
        with patch("mss.adapters.opencli.shutil.which", return_value="opencli"):
            with self.assertRaises(RetrievalError) as caught:
                opencli.run(FakeClient([]), self.config, "xiaohongshu", "list.replies", "url", 5, parent_id="parent")
        self.assertEqual(caught.exception.status, "not_implemented")

    def test_wechat_sogou_route_is_indexed(self):
        proc = subprocess.CompletedProcess([], 0, stdout=json.dumps([{"title": "article", "url": "https://weixin.sogou.com/x"}]), stderr="")
        with patch("mss.adapters.opencli.shutil.which", return_value="opencli"), patch("mss.adapters.opencli.subprocess.run", return_value=proc):
            out = opencli.run(FakeClient([]), self.config, "wechat_mp", "search.public_article_index", "topic", 5)
        self.assertEqual(out["scope"], "indexed")
        self.assertEqual(out["provider"], "sogou_weixin")
        self.assertIsNone(out["has_more"])

    def test_stock_search_keeps_stock_entity_type(self):
        proc = subprocess.CompletedProcess([], 0, stdout=json.dumps([{"symbol": "SH600519", "name": "stock", "url": "https://xueqiu.com/S/SH600519"}]), stderr="")
        with patch("mss.adapters.opencli.shutil.which", return_value="opencli"), patch("mss.adapters.opencli.subprocess.run", return_value=proc):
            out = opencli.run(FakeClient([]), self.config, "xueqiu", "search.stocks", "stock", 5)
        self.assertEqual(out["items"][0]["kind"], "stock")
        self.assertEqual(out["items"][0]["id"], "SH600519")

    def test_zhihu_comments_do_not_read_replies_by_default(self):
        proc = subprocess.CompletedProcess([], 0, stdout=json.dumps([{"id": "1", "content": "comment", "parent_id": None}]), stderr="")
        with patch("mss.adapters.opencli.shutil.which", return_value="opencli"), patch("mss.adapters.opencli.subprocess.run", return_value=proc) as command:
            out = opencli.run(FakeClient([]), self.config, "zhihu", "list.comments", "https://www.zhihu.com/question/1/answer/2", 5)
        self.assertEqual(out["items"][0]["text"], "comment")
        argv = command.call_args.args[0]
        self.assertEqual(argv[2], "answer-comments")
        self.assertEqual(argv[argv.index("--replies-limit") + 1], "0")

    def test_bilibili_replies_use_parent_comment_id(self):
        proc = subprocess.CompletedProcess([], 0, stdout=json.dumps([{"rpid": "8", "text": "reply"}]), stderr="")
        with patch("mss.adapters.opencli.shutil.which", return_value="opencli"), patch("mss.adapters.opencli.subprocess.run", return_value=proc) as command:
            out = opencli.run(FakeClient([]), self.config, "bilibili", "list.replies", "https://www.bilibili.com/video/BV1WtAGzYEBm", 5, parent_id="123")
        self.assertEqual(out["items"][0]["parent_id"], "123")
        argv = command.call_args.args[0]
        self.assertEqual(argv[argv.index("--parent") + 1], "123")

    def test_36kr_article_does_not_claim_full_body(self):
        rows = [{"field": "title", "value": "article"}, {"field": "body", "value": "short extract"}]
        proc = subprocess.CompletedProcess([], 0, stdout=json.dumps(rows), stderr="")
        with patch("mss.adapters.opencli.shutil.which", return_value="opencli"), patch("mss.adapters.opencli.subprocess.run", return_value=proc):
            out = opencli.run(FakeClient([]), self.config, "36kr", "read.article", "https://36kr.com/p/123", 5)
        self.assertEqual(out["scope"], "up_to_800_characters")
        self.assertEqual(out["items"][0]["text"], "short extract")

    def test_tieba_read_does_not_expand_all_floors(self):
        proc = subprocess.CompletedProcess([], 0, stdout=json.dumps([{"floor": 1, "content": "body"}]), stderr="")
        with patch("mss.adapters.opencli.shutil.which", return_value="opencli"), patch("mss.adapters.opencli.subprocess.run", return_value=proc) as command:
            opencli.run(FakeClient([]), self.config, "tieba", "read.thread", "https://tieba.baidu.com/p/123", 20)
        argv = command.call_args.args[0]
        self.assertEqual(argv[argv.index("--limit") + 1], "1")

    def test_youtube_data_key_not_in_result_and_replies_have_parent(self):
        row = {"id": "reply1", "snippet": {"parentId": "comment1", "textDisplay": "reply", "authorDisplayName": "a"}}
        client = FakeClient([({"items": [row], "nextPageToken": "next"}, {})])
        with patch.dict(os.environ, {"YOUTUBE_API_KEY": "sensitive-test-value"}):
            out = media.youtube(client, self.config, "list.replies", "https://youtube.com/watch?v=abcdefghijk", 5, parent_id="comment1")
        self.assertEqual(out["items"][0]["parent_id"], "comment1")
        self.assertEqual(out["next_cursor"], "next")
        self.assertNotIn("sensitive-test-value", json.dumps(out))
        self.assertNotIn("sensitive-test-value", client.requests[0][0])

    def test_youtube_transcript_unavailable_is_not_an_empty_success(self):
        with patch("mss.adapters.media.importlib.util.find_spec", return_value=None):
            out = retrieve.invoke(FakeClient([]), self.config, "youtube", "read.transcript", "abcdefghijk", 5, once=True)
        self.assertEqual(out["status"], "requires_host")
        self.assertEqual(out["attempts"][0]["status"], "not_configured")

    def test_irrelevant_route_does_not_hide_missing_key(self):
        self.config["sources"]["youtube"] = {"routes": ["data_api", "transcript_api"]}
        with patch.dict(os.environ, {"YOUTUBE_API_KEY": ""}):
            out = retrieve.invoke(FakeClient([]), self.config, "youtube", "search.videos", "topic", 5, once=True)
        self.assertEqual(out["status"], "not_configured")
        self.assertEqual(out["route"], "data_api")

    def test_reddit_oauth_search_and_secret_hygiene(self):
        listing = {"data": {"children": [{"kind": "t3", "data": {"name": "t3_abc", "title": "title", "permalink": "/r/test/comments/abc/x/", "selftext": "body"}}], "after": "t3_next"}}
        client = FakeClient([({"access_token": "secret-token"}, {}), (listing, {})])
        env = {"REDDIT_CLIENT_ID": "secret-id", "REDDIT_CLIENT_SECRET": "secret-password", "REDDIT_USER_AGENT": "test-agent"}
        with patch.dict(os.environ, env):
            out = media.reddit(client, self.config, "search.submissions", "test", 1)
        self.assertEqual(out["next_cursor"], "t3_next")
        self.assertEqual(out["items"][0]["kind"], "submission")
        for value in ("secret-id", "secret-password", "secret-token"):
            self.assertNotIn(value, json.dumps(out))
            self.assertNotIn(value, " ".join(request[0] for request in client.requests))

    def test_reddit_morechildren_preserves_parent_and_cursor(self):
        thread = [{"data": {"children": [{"kind": "t3", "data": {"id": "abc"}}]}},
                  {"data": {"children": [{"kind": "t1", "data": {"name": "t1_c1", "body": "first", "parent_id": "t3_abc"}},
                                         {"kind": "more", "data": {"children": ["c2"]}}]}}]
        continued = {"json": {"errors": [], "data": {"things": [{"kind": "t1", "data": {"name": "t1_c2", "body": "second", "parent_id": "t3_abc"}}]}}}
        client = FakeClient([({"access_token": "token"}, {}), (thread, {}), ({"access_token": "token"}, {}), (continued, {})])
        env = {"REDDIT_CLIENT_ID": "id", "REDDIT_CLIENT_SECRET": "secret", "REDDIT_USER_AGENT": "agent"}
        with patch.dict(os.environ, env):
            first = media.reddit(client, self.config, "list.comments", "https://www.reddit.com/r/a/comments/abc/test/", 1)
            second = media.reddit(client, self.config, "list.comments", "https://www.reddit.com/r/a/comments/abc/test/", 1, cursor=first["next_cursor"])
        self.assertTrue(first["has_more"])
        self.assertEqual(second["items"][0]["parent_id"], "t3_abc")
        self.assertFalse(second["has_more"])
        with self.assertRaises(RetrievalError) as caught:
            media.reddit(FakeClient([]), self.config, "list.replies", "https://www.reddit.com/r/a/comments/abc/test/", 1,
                         cursor=first["next_cursor"], parent_id="t1_other")
        self.assertEqual(caught.exception.status, "invalid_cursor")

    def test_hn_partial_keeps_failed_child_in_cursor(self):
        client = FakeClient([({"id": 7, "kids": [1, 2, 3]}, {}), ({"id": 1, "parent": 7}, {}), RetrievalError("network_error", "failed")])
        out = communities.hn(client, self.config, "list.comments", "https://news.ycombinator.com/item?id=7", 3)
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["next_cursor"], "1")
        self.assertEqual(out["items"][0]["parent_id"], "7")

    def test_budget_persists_across_client_instances(self):
        with tempfile.TemporaryDirectory() as directory:
            state = str(Path(directory) / "run.json")
            first = Client(maximum=2, state_path=state)
            first.consume()
            first.next_wave(1)
            second = Client(maximum=2, state_path=state)
            second.consume()
            with self.assertRaises(RetrievalError):
                second.consume()
            with self.assertRaises(RetrievalError):
                second.next_wave(1)
            self.assertNotIn("query", Path(state).read_text(encoding="utf-8"))

    def test_credentialed_http_is_rejected_before_network_call(self):
        client = Client()
        with self.assertRaises(RetrievalError) as caught:
            client.request("http://example.invalid/", headers={"Authorization": "Bearer secret"})
        self.assertEqual(caught.exception.status, "invalid_config")
        self.assertEqual(client.calls, 0)

    def test_dedup_uses_id_or_canonical_url_but_preserves_comment_rows_without_ids(self):
        rows = [{"id": "1", "url": "https://example.com/page?utm_source=x", "kind": "article"},
                {"id": "2", "url": "https://example.com/page", "kind": "article"},
                {"id": None, "url": "https://example.com/page", "kind": "comment", "text": "one"},
                {"id": None, "url": "https://example.com/page", "kind": "comment", "text": "two"}]
        items, removed = retrieve.deduplicate("example", rows)
        self.assertEqual(removed, 1)
        self.assertEqual([row.get("text") for row in items[-2:]], ["one", "two"])

    def test_new_source_adapter_can_be_registered_without_core_changes(self):
        definition = {"id": "custom", "routes": [], "runtime_routes": [
            {"id": "custom_api", "module": "custom", "actions": ["search.documents"]}]}
        output = {"status": "ok", "source": "custom", "route": "custom_api", "action": "search.documents", "items": [{"id": "1", "url": "https://example.com/item", "kind": "document"}]}
        module = SimpleNamespace(run=lambda *args, **kwargs: copy.deepcopy(output))
        self.config["enabled_sources"].append("custom")
        with patch("retrieve.details", return_value=definition), patch("retrieve.importlib.import_module", return_value=module) as imported:
            actual = retrieve.invoke(FakeClient([]), self.config, "custom", "search.documents", "topic", 1)
        self.assertEqual(actual["status"], "ok")
        self.assertEqual(actual["retrieved_count"], 1)
        imported.assert_called_once_with("mss.adapters.custom")

    def test_source_override_config_example_is_valid_toml(self):
        from mss.core import load_config
        loaded, _ = load_config(str(ROOT / "assets" / "config.example.toml"))
        self.assertEqual(loaded["sources"]["xiaohongshu"]["routes"], ["xiaohongshu_mcp", "opencli", "host_browser"])

    def test_invalid_source_switches_are_not_silently_treated_as_enabled(self):
        from mss.core import load_config
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "bad.toml"
            config.write_text('enabled_sources = "github"\n', encoding="utf-8")
            with self.assertRaises(RetrievalError) as caught:
                load_config(str(config))
        self.assertEqual(caught.exception.status, "invalid_config")

    def test_cli_requests_host_when_no_api_key_is_configured(self):
        env = dict(os.environ)
        env.pop("YOUTUBE_API_KEY", None)
        env.pop("MSS_CONFIG", None)
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / "profile.json"
            profile.write_text(json.dumps({"version": 2, "network": "international", "routing": "auto", "scenarios": ["general"],
                                           "sources": ["youtube"], "authorized_sources": ["youtube"]}), encoding="utf-8")
            process = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "retrieve.py"), "--profile", str(profile),
                                      "search", "topic", "--sources", "youtube", "--once"],
                                     capture_output=True, text=True, encoding="utf-8", env=env)
        output = json.loads(process.stdout)
        self.assertEqual(process.returncode, 3)
        self.assertEqual(output["results"][0]["status"], "requires_host")
        self.assertEqual(output["results"][0]["attempts"][0]["status"], "deferred_authentication")
        self.assertEqual(output["results"][0]["host_request"]["initial_access"], "anonymous")

    def test_mediawiki_search_produces_readable_page_url(self):
        from mss.adapters import generic
        client = FakeClient([({"query": {"search": [{"pageid": 1, "title": "Python (programming language)", "snippet": "language"}]}}, {})])
        out = generic.mediawiki(client, self.config, "search.pages", "Python", 1)
        self.assertTrue(out["items"][0]["url"].startswith("https://en.wikipedia.org/wiki/Python_"))

    def test_world_bank_keeps_distinct_periods_and_missing_values(self):
        rows = [{"indicator": {"id": "NY.GDP.PCAP.CD", "value": "GDP per capita"},
                 "country": {"id": "PH", "value": "Philippines"}, "countryiso3code": "PHL",
                 "date": "2022", "value": 3000, "unit": ""},
                {"indicator": {"id": "NY.GDP.PCAP.CD", "value": "GDP per capita"},
                 "country": {"id": "PH", "value": "Philippines"}, "countryiso3code": "PHL",
                 "date": "2021", "value": None, "unit": ""}]
        client = FakeClient([([{"page": 1, "pages": 2}, rows], {})])
        out = retrieve.invoke(client, self.config, "world_bank", "query.indicator_series", "NY.GDP.PCAP.CD", 2,
                              once=True, country="PHL", start_year=2020, end_year=2022)
        self.assertEqual(out["retrieved_count"], 2)
        self.assertEqual(out["next_cursor"], "2")
        self.assertIsNone(out["items"][1]["value"])
        self.assertIsNone(out["items"][0]["published_at"])
        self.assertEqual(out["items"][0]["period"], "2022")
        self.assertEqual(client.requests[0][1]["params"]["date"], "2020:2022")

    def test_world_bank_rejects_incomplete_year_range_before_network(self):
        client = FakeClient([])
        out = retrieve.invoke(client, self.config, "world_bank", "query.indicator_series", "NY.GDP.PCAP.CD", 5,
                              once=True, country="PHL", start_year=2020)
        self.assertEqual(out["status"], "invalid_request")
        self.assertEqual(client.calls, 0)


if __name__ == "__main__":
    unittest.main()
