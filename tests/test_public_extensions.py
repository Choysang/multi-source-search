import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import retrieve
from mss.core import DEFAULT_CONFIG, RetrievalError, SafeRedirect, env_value


class Client:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []

    def json(self, url, **kwargs):
        self.requests.append((url, kwargs))
        return next(self.responses), {}

    def request(self, url, **kwargs):
        self.requests.append((url, kwargs))
        return next(self.responses), {"content-type": "text/html"}


class PublicExtensionTests(unittest.TestCase):
    def setUp(self):
        self.config = copy.deepcopy(DEFAULT_CONFIG)
        self.config["network_profile"] = "international"
        self.user_env = patch("mss.core._windows_user_env", return_value=None)
        self.user_env.start()
        self.addCleanup(self.user_env.stop)

    def test_discourse_search_preserves_page_remainder(self):
        self.config.setdefault("sources", {}).setdefault("discourse", {})["base_url"] = "https://meta.discourse.org"
        data = {"posts": [{"id": n, "topic_id": 100+n, "post_number": 1} for n in range(1, 6)],
                "topics": [{"id": 100+n, "title": str(n)} for n in range(1, 6)],
                "grouped_search_result": {"more_full_page_results": True}}
        first = retrieve.invoke(Client([data]), self.config, "discourse", "search.topics", "pagination", 2, once=True)
        second = retrieve.invoke(Client([data]), self.config, "discourse", "search.topics", "pagination", 2,
                                 once=True, cursor=first["next_cursor"])
        third = retrieve.invoke(Client([data]), self.config, "discourse", "search.topics", "pagination", 2,
                                once=True, cursor=second["next_cursor"])
        self.assertEqual([x["id"] for x in first["items"] + second["items"] + third["items"]], ["1", "2", "3", "4", "5"])
        self.assertEqual(third["next_cursor"], "2:0")
        self.assertIsNone(first["items"][0]["parent_id"])
        self.assertEqual(first["items"][0]["topic_id"], "101")

    def test_discourse_topic_url_reads_topic_not_post_number(self):
        self.config.setdefault("sources", {}).setdefault("discourse", {})["base_url"] = "https://meta.discourse.org"
        data = {"id": 134687, "title": "topic", "post_stream": {"posts": [
            {"id": 666468, "post_number": 1}, {"id": 666600, "post_number": 2},
            {"id": 666737, "post_number": 3, "reply_to_post_number": 2}],
            "stream": [666468, 666600, 666737]}}
        for target in ("https://meta.discourse.org/t/134687/3", "https://meta.discourse.org/t/title/134687/3"):
            with self.subTest(target=target):
                client = Client([data])
                out = retrieve.invoke(client, self.config, "discourse", "read.topic", target, 1, once=True)
                self.assertEqual(client.requests[0][0], "https://meta.discourse.org/t/134687.json")
                self.assertEqual(out["items"][0]["id"], "666468")

    def test_discourse_posts_page_and_parent_ids_are_preserved(self):
        self.config.setdefault("sources", {}).setdefault("discourse", {})["base_url"] = "https://meta.discourse.org"
        stream = [101, 102, 103, 104, 105]
        page1 = {"id": 42, "posts_count": 5, "post_stream": {"stream": stream, "posts": [
            {"id": 101, "post_number": 1}, {"id": 102, "post_number": 2},
            {"id": 103, "post_number": 3, "reply_to_post_number": 2}]}}
        page2 = {"id": 42, "posts_count": 5, "post_stream": {"stream": stream, "posts": [
            {"id": 104, "post_number": 4, "reply_to_post_number": 2},
            {"id": 105, "post_number": 5, "reply_to_post_number": 4}]}}
        target = "https://meta.discourse.org/t/42/1"
        first = retrieve.invoke(Client([page1]), self.config, "discourse", "list.posts", target, 2, once=True)
        second = retrieve.invoke(Client([page1]), self.config, "discourse", "list.posts", target, 2,
                                 once=True, cursor=first["next_cursor"])
        third = retrieve.invoke(Client([page2]), self.config, "discourse", "list.posts", target, 2,
                                once=True, cursor=second["next_cursor"])
        self.assertEqual([x["id"] for x in first["items"] + second["items"] + third["items"]], [str(x) for x in stream])
        self.assertEqual(second["items"][0]["parent_id"], "102")
        self.assertIsNone(third["items"][0]["parent_id"])
        self.assertEqual(third["items"][0]["reply_to_post_number"], 2)
        self.assertEqual(third["items"][1]["parent_id"], "104")
        self.assertFalse(third["has_more"])

    def test_discourse_incomplete_stream_and_mismatched_topic_are_not_successful_completeness(self):
        self.config.setdefault("sources", {}).setdefault("discourse", {})["base_url"] = "https://meta.discourse.org"
        target = "https://meta.discourse.org/t/42/1"
        data = {"id": 42, "posts_count": 2, "post_stream": {"stream": [101], "posts": [{"id": 101, "post_number": 1}]}}
        out = retrieve.invoke(Client([data]), self.config, "discourse", "list.posts", target, 2, once=True)
        self.assertIsNone(out["has_more"])
        self.assertIsNone(out["next_cursor"])
        data["id"] = 1
        wrong = retrieve.invoke(Client([data]), self.config, "discourse", "read.topic", target, 1, once=True)
        self.assertEqual(wrong["status"], "invalid_response")
        invalid = retrieve.invoke(Client([]), self.config, "discourse", "list.posts", target, 1, once=True, cursor="-1:0")
        self.assertEqual(invalid["status"], "invalid_cursor")

    def test_discourse_topic_must_match_configured_origin_and_path(self):
        self.config.setdefault("sources", {}).setdefault("discourse", {})["base_url"] = "https://forum.example.org/community"
        data = {"id": 42, "post_stream": {"posts": [{"id": 101, "post_number": 1}], "stream": [101]}}
        client = Client([data])
        out = retrieve.invoke(client, self.config, "discourse", "read.topic",
                              "https://forum.example.org/community/t/42/1", 1, once=True)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(client.requests[0][0], "https://forum.example.org/community/t/42.json")
        for target in ("https://forum.example.org:8443/community/t/42/1", "http://forum.example.org/community/t/42/1",
                       "https://user@forum.example.org/community/t/42/1", "https://forum.example.org/t/42/1"):
            with self.subTest(target=target):
                out = retrieve.invoke(Client([]), self.config, "discourse", "read.topic", target, 1, once=True)
                self.assertEqual(out["status"], "invalid_target")

    def test_discussions_do_not_skip_rest_of_upstream_page(self):
        data = {"start": 0, "count": 50, "discussions": [
            {"num": n, "title": str(n), "author": {"name": "user"}} for n in range(50)]}
        first = retrieve.invoke(Client([data]), self.config, "hugging_face", "list.discussions", "owner/model", 3, once=True)
        second = retrieve.invoke(Client([data]), self.config, "hugging_face", "list.discussions", "owner/model", 3, once=True, cursor=first["next_cursor"])
        self.assertEqual([x["title"] for x in first["items"]], ["0", "1", "2"])
        self.assertEqual([x["title"] for x in second["items"]], ["3", "4", "5"])
        self.assertEqual(second["next_cursor"], "6")

    def test_discussion_comments_keep_parent_and_cursor(self):
        data = {"num": 1, "events": [{"id": str(n), "type": "comment", "author": {"name": "a"},
                "data": {"latest": {"raw": str(n)}}} for n in range(3)]}
        output = retrieve.invoke(Client([data]), self.config, "hugging_face", "list.comments",
                                 "https://huggingface.co/owner/model/discussions/1", 1, once=True, cursor="1")
        self.assertEqual(output["items"][0]["text"], "1")
        self.assertEqual(output["items"][0]["parent_id"], "owner/model/discussions/1")
        self.assertEqual(output["next_cursor"], "2")

    def test_huggingface_datasets_and_spaces_keep_repository_types(self):
        for kind, plural in (("dataset", "datasets"), ("space", "spaces")):
            with self.subTest(kind=kind):
                row = {"id": "owner/repo", "likes": 7, "sdk": "static"}
                search_client = Client([[row]])
                found = retrieve.invoke(search_client, self.config, "hugging_face", f"search.{plural}", "repo", 2, once=True)
                self.assertEqual(found["items"][0]["kind"], kind)
                self.assertEqual(found["items"][0]["id"], f"{plural}/owner/repo")
                self.assertEqual(found["items"][0]["url"], f"https://huggingface.co/{plural}/owner/repo")
                self.assertEqual(search_client.requests[0][0], f"https://huggingface.co/api/{plural}")
                read_client = Client([row])
                out = retrieve.invoke(read_client, self.config, "hugging_face", f"read.{kind}",
                                      f"https://huggingface.co/{plural}/owner/repo", 1, once=True)
                self.assertEqual(out["items"][0]["id"], f"{plural}/owner/repo")
                self.assertEqual(read_client.requests[0][0], f"https://huggingface.co/api/{plural}/owner/repo")

    def test_huggingface_dataset_discussion_and_comments_keep_type_and_parent(self):
        target = "https://huggingface.co/datasets/owner/repo/discussions/7"
        listing = {"start": 0, "count": 1, "discussions": [{"num": 7, "title": "A"}]}
        list_client = Client([listing])
        out = retrieve.invoke(list_client, self.config, "hugging_face", "list.discussions", target, 2, once=True)
        self.assertEqual(out["items"][0]["id"], "datasets/owner/repo/discussions/7")
        self.assertEqual(out["items"][0]["url"], target)
        self.assertEqual(list_client.requests[0][0], "https://huggingface.co/api/datasets/owner/repo/discussions")
        details = {"num": 7, "events": [{"id": "comment", "type": "comment", "data": {"latest": {"raw": "hi"}}}]}
        comments = retrieve.invoke(Client([details]), self.config, "hugging_face", "list.comments", target, 2, once=True)
        self.assertEqual(comments["items"][0]["parent_id"], "datasets/owner/repo/discussions/7")
        self.assertEqual(comments["items"][0]["url"], target)

    def test_huggingface_rejects_wrong_repo_type_and_unknown_subpaths(self):
        targets = ("https://huggingface.co/datasets/owner/repo", "https://huggingface.co/owner/repo/resolve/main/a",
                   "https://huggingface.co.evil.example/owner/repo", "http://huggingface.co/owner/repo")
        for target in targets:
            with self.subTest(target=target):
                out = retrieve.invoke(Client([]), self.config, "hugging_face", "read.model", target, 1, once=True)
                self.assertEqual(out["status"], "invalid_target")

    def test_huggingface_search_cursor_stays_within_the_requested_repo_kind(self):
        class LinkClient(Client):
            def __init__(self, header):
                super().__init__([])
                self.header = header

            def json(self, url, **kwargs):
                return [{"id": "owner/repo"}], {"link": self.header}

        link = '<https://huggingface.co/api/datasets?search=repo&limit=2&cursor=next%3D>; rel="next"'
        found = retrieve.invoke(LinkClient(link), self.config, "hugging_face", "search.datasets", "repo", 2, once=True)
        self.assertEqual(found["next_cursor"], "next=")
        self.assertTrue(found["has_more"])
        wrong = link.replace("/api/datasets", "/api/models")
        out = retrieve.invoke(LinkClient(wrong), self.config, "hugging_face", "search.datasets", "repo", 2, once=True)
        self.assertEqual(out["status"], "invalid_response")

    def test_huggingface_incomplete_discussion_page_is_not_an_empty_success(self):
        data = {"start": 0, "count": 3, "discussions": []}
        out = retrieve.invoke(Client([data]), self.config, "hugging_face", "list.discussions",
                              "https://huggingface.co/spaces/owner/repo", 2, once=True)
        self.assertEqual(out["status"], "invalid_response")

    def test_huggingface_model_search_retains_legacy_unqualified_results(self):
        out = retrieve.invoke(Client([[{"id": "gpt2"}]]), self.config, "hugging_face", "search.models", "gpt2", 2, once=True)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["items"][0]["id"], "gpt2")
        self.assertEqual(out["items"][0]["url"], "https://huggingface.co/gpt2")
        model = retrieve.invoke(Client([{"id": "openai-community/gpt2"}]), self.config, "hugging_face", "read.model",
                                "https://huggingface.co/gpt2", 1, once=True)
        self.assertEqual(model["status"], "ok")
        self.assertEqual(model["items"][0]["url"], "https://huggingface.co/openai-community/gpt2")
        wrong = retrieve.invoke(Client([{"id": "owner/other"}]), self.config, "hugging_face", "read.model",
                                "https://huggingface.co/gpt2", 1, once=True)
        self.assertEqual(wrong["status"], "invalid_response")

    def test_huggingface_canonical_case_does_not_reject_same_repository(self):
        out = retrieve.invoke(Client([{"id": "HuggingFaceFW/fineweb-edu"}]), self.config, "hugging_face", "read.dataset",
                              "https://huggingface.co/datasets/huggingfacefw/fineweb-edu", 1, once=True)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["items"][0]["id"], "datasets/HuggingFaceFW/fineweb-edu")

    def test_world_bank_country_catalog_keeps_aggregates_and_pagination(self):
        data = [{"page": 1, "pages": 2, "per_page": "2", "total": 3}, [
            {"id": "ABW", "iso2Code": "AW", "name": "Aruba", "region": {"id": "LCN", "value": "Latin America"}},
            {"id": "AFE", "iso2Code": "ZH", "name": "Africa Eastern and Southern", "region": {"id": "NA", "value": "Aggregates"}}]]
        client = Client([data])
        out = retrieve.invoke(client, self.config, "world_bank", "list.countries", "all", 2, once=True)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["next_cursor"], "2")
        self.assertEqual([row["id"] for row in out["items"]], ["ABW", "AFE"])
        self.assertEqual(out["items"][1]["region_name"], "Aggregates")
        self.assertEqual(client.requests[0][1]["params"]["per_page"], 2)
        self.assertEqual(client.requests[0][0], "https://api.worldbank.org/v2/country")

    def test_world_bank_country_lookup_rejects_bad_targets_and_wrong_pages(self):
        invalid = retrieve.invoke(Client([]), self.config, "world_bank", "list.countries", "../private", 2, once=True)
        self.assertEqual(invalid["status"], "invalid_target")
        data = [{"page": 2, "pages": 3, "per_page": "2", "total": 5}, []]
        wrong_page = retrieve.invoke(Client([data]), self.config, "world_bank", "list.countries", "all", 2, once=True)
        self.assertEqual(wrong_page["status"], "invalid_response")
        short = [{"page": 1, "pages": 3, "per_page": "2", "total": 5}, [{"id": "CHN", "name": "China"}]]
        short_page = retrieve.invoke(Client([short]), self.config, "world_bank", "list.countries", "all", 2, once=True)
        self.assertEqual(short_page["status"], "invalid_response")
        data = [{"page": 1, "pages": 1, "per_page": "2", "total": 1}, [{"id": "CHN", "name": "China"}]]
        client = Client([data])
        lookup = retrieve.invoke(client, self.config, "world_bank", "list.countries", "chn", 2, once=True)
        self.assertEqual(lookup["items"][0]["id"], "CHN")
        self.assertEqual(client.requests[0][0], "https://api.worldbank.org/v2/country/CHN")

    def test_federal_search_keeps_remaining_results_from_upstream_page(self):
        data = {"count": 20, "results": [{"document_number": f"2026-{n:05d}", "title": str(n), "agencies": []} for n in range(20)]}
        first = retrieve.invoke(Client([data]), self.config, "federal_register", "search.documents", "climate", 2, once=True)
        second = retrieve.invoke(Client([data]), self.config, "federal_register", "search.documents", "climate", 2, once=True, cursor=first["next_cursor"])
        self.assertEqual([x["title"] for x in second["items"]], ["2", "3"])
        self.assertEqual(second["next_cursor"], "4")

    def test_federal_read_rejects_unexpected_body_host(self):
        data = {"document_number": "2026-11091", "agencies": [], "body_html_url": "https://example.com/document"}
        output = retrieve.invoke(Client([data]), self.config, "federal_register", "read.document", "2026-11091", 1, once=True)
        self.assertEqual(output["status"], "invalid_response")

    def test_invalid_openalex_cursor_is_not_silently_restarted(self):
        output = retrieve.invoke(Client([]), self.config, "openalex", "search.works", "query", 1, once=True, cursor="bad")
        self.assertEqual(output["status"], "invalid_cursor")

    def test_v2ex_snapshot_retains_reply_pagination_and_parent(self):
        data = [{"id": n, "topic_id": 123, "content": str(n), "member": {"username": "a"}} for n in range(3)]
        output = retrieve.invoke(Client([data]), self.config, "v2ex", "list.replies", "https://www.v2ex.com/t/123", 1, once=True, cursor="1")
        self.assertEqual(output["items"][0]["text"], "1")
        self.assertEqual(output["items"][0]["parent_id"], "123")
        self.assertEqual(output["next_cursor"], "2")
        self.assertEqual(output["scope"], "public_replies_snapshot")

    def test_v2ex_search_is_a_host_index_handoff_not_native_search(self):
        output = retrieve.invoke(Client([]), self.config, "v2ex", "search.content", "python", 1, once=True)
        self.assertEqual(output["status"], "requires_host")
        self.assertEqual(output["scope"], "indexed")
        self.assertEqual(output["host_request"]["domain"], "v2ex.com")
        self.assertEqual(output["items"], [])

    def test_xueqiu_native_and_index_search_are_distinct_handoffs(self):
        self.assertEqual(retrieve.DEFAULT_SEARCH["xueqiu"], "search.stocks")
        output = retrieve.invoke(Client([]), self.config, "xueqiu", "search.content", "人工智能", 2, once=True)
        self.assertEqual(output["status"], "requires_host")
        self.assertEqual(output["route"], "host_browser")
        self.assertEqual(output["host_request"]["target"], "人工智能")
        indexed = retrieve.invoke(Client([]), self.config, "xueqiu", "search.content", "人工智能", 2,
                                  once=True, skip_routes=["host_browser"])
        self.assertEqual(indexed["route"], "host_web_index")
        self.assertEqual(indexed["scope"], "indexed")
        self.assertEqual(indexed["host_request"]["domain"], "xueqiu.com")

    @patch("mss.adapters.opencli.shutil.which", return_value=None)
    def test_xueqiu_stock_search_falls_back_to_host_browser(self, _which):
        output = retrieve.invoke(Client([]), self.config, "xueqiu", "search.stocks", "SH601155", 2, once=True)
        self.assertEqual(output["status"], "requires_host")
        self.assertEqual(output["route"], "host_browser")
        self.assertEqual(output["host_request"]["target"], "SH601155")
        self.assertEqual(output["attempts"][0]["status"], "not_configured")

    def test_xueqiu_post_comments_handoff_preserves_context(self):
        target = "https://www.xueqiu.com/8445395748/415995534#comment"
        self.assertEqual(retrieve.DEFAULT_READ["xueqiu"], "read.post")
        self.assertEqual(retrieve.detect_source(target), "xueqiu")
        for action in ("read.post", "list.comments", "list.replies"):
            with self.subTest(action=action):
                out = retrieve.invoke(Client([]), self.config, "xueqiu", action, target, 3, once=True,
                                      parent_id="428183332", cursor="visible-offset")
                self.assertEqual(out["status"], "requires_host")
                self.assertEqual(out["route"], "host_browser")
                self.assertEqual(out["host_request"]["target"], target)
                self.assertEqual(out["host_request"]["parent_id"], "428183332")
                self.assertEqual(out["host_request"]["cursor"], "visible-offset")
                self.assertEqual(out["items"], [])
        skipped = retrieve.invoke(Client([]), self.config, "xueqiu", "list.comments", target, 3,
                                  once=True, skip_routes=["host_browser"])
        self.assertEqual(skipped["status"], "not_implemented")

    def test_xueqiu_post_handoff_rejects_other_hosts_and_objects(self):
        targets = ("http://xueqiu.com/1/2", "https://xueqiu.com:443/1/2",
                   "https://user@xueqiu.com/1/2", "https://xueqiu.com.evil.example/1/2",
                   "https://www.xueqiu.com/S/SH601155", "https://www.xueqiu.com/1/2/3")
        for target in targets:
            for action in ("read.post", "list.comments", "list.replies"):
                with self.subTest(target=target, action=action):
                    out = retrieve.invoke(Client([]), self.config, "xueqiu", action, target, 3, once=True)
                    self.assertEqual(out["status"], "invalid_target")

    def test_substack_publication_search_requires_scoped_configuration(self):
        action = "search.publication_articles"
        missing = retrieve.invoke(Client([]), self.config, "substack", action, "python", 3, once=True)
        self.assertEqual(missing["status"], "not_configured")
        self.config["sources"]["substack"] = {"publication_url": "https://simonw.substack.com/"}
        out = retrieve.invoke(Client([]), self.config, "substack", action, "python", 3, once=True, cursor="visible")
        self.assertEqual(out["status"], "requires_host")
        self.assertEqual(out["route"], "host_browser")
        self.assertEqual(out["host_request"]["target"], "python")
        self.assertEqual(out["host_request"]["publication_url"], "https://simonw.substack.com/")
        self.assertEqual(out["host_request"]["cursor"], "visible")
        self.assertEqual(out["items"], [])
        skipped = retrieve.invoke(Client([]), self.config, "substack", action, "python", 3, once=True,
                                  skip_routes=["host_browser"])
        self.assertEqual(skipped["status"], "not_implemented")

    def test_substack_publication_search_rejects_unsafe_or_unverified_scope(self):
        invalid = ("http://simonw.substack.com/", "https://user@simonw.substack.com/",
                   "https://simonw.substack.com:443/", "https://simonw.substack.com.evil.example/",
                   "https://substack.com/", "https://simonw.substack.com/p/example",
                   "https://simonw.substack.com/?q=x", 1)
        for publication in invalid:
            with self.subTest(publication=publication):
                self.config["sources"]["substack"] = {"publication_url": publication}
                out = retrieve.invoke(Client([]), self.config, "substack", "search.publication_articles", "python", 3, once=True)
                self.assertEqual(out["status"], "invalid_config")

    def test_oschina_software_news_is_a_bounded_browser_handoff(self):
        args = retrieve.parser().parse_args(["expand", "project", "--source", "oschina", "--relation", "news", "--once"])
        self.assertEqual(args.relation, "news")
        out = retrieve.invoke(Client([]), self.config, "oschina", "list.news", "project", 3, once=True,
                              cursor="visible-offset")
        self.assertEqual(out["status"], "requires_host")
        self.assertEqual(out["route"], "host_browser")
        self.assertEqual(out["host_request"]["target"], "project")
        self.assertEqual(out["host_request"]["cursor"], "visible-offset")
        self.assertEqual(out["items"], [])
        invalid = retrieve.invoke(Client([]), self.config, "oschina", "list.news", "https://example.com", 3, once=True)
        self.assertEqual(invalid["status"], "invalid_target")
        skipped = retrieve.invoke(Client([]), self.config, "oschina", "list.news", "project", 3,
                                  once=True, skip_routes=["host_browser"])
        self.assertEqual(skipped["status"], "not_implemented")

    def test_juejin_browser_handoff_is_separate_from_api_reply_cursor(self):
        target = "https://juejin.cn/post/7591413678983266350"
        parent = "7591717244583150362"
        for action in ("list.comments", "list.replies"):
            with self.subTest(action=action):
                out = retrieve.invoke(Client([]), self.config, "juejin", action, target, 5, once=True,
                                      parent_id=parent, route_override="host_browser")
                self.assertEqual(out["status"], "requires_host")
                self.assertEqual(out["route"], "host_browser")
                self.assertEqual(out["host_request"]["parent_id"], parent)
                self.assertEqual(out["items"], [])
                bad_cursor = retrieve.invoke(Client([]), self.config, "juejin", action, target, 5, once=True,
                                             parent_id=parent, cursor="0:20:0", route_override="host_browser")
                self.assertEqual(bad_cursor["status"], "invalid_cursor")
        missing_parent = retrieve.invoke(Client([]), self.config, "juejin", "list.replies", target, 5,
                                         once=True, route_override="host_browser")
        self.assertEqual(missing_parent["status"], "invalid_request")

    def test_juejin_browser_discussion_requires_its_own_article(self):
        for target in ("https://example.com/post/7591413678983266350", "http://juejin.cn/post/7591413678983266350",
                       "https://juejin.cn:443/post/7591413678983266350", "https://juejin.cn/user/7591413678983266350"):
            with self.subTest(target=target):
                out = retrieve.invoke(Client([]), self.config, "juejin", "list.comments", target, 5,
                                      once=True, route_override="host_browser")
                self.assertEqual(out["status"], "invalid_target")
        numeric = retrieve.invoke(Client([]), self.config, "juejin", "list.comments", "7591413678983266350", 5,
                                  once=True, route_override="host_browser")
        self.assertEqual(numeric["status"], "requires_host")

    def test_bluesky_native_search_and_index_discovery_remain_distinct(self):
        self.assertEqual(retrieve.DEFAULT_SEARCH["bluesky"], "search.posts")
        native = retrieve.invoke(Client([]), self.config, "bluesky", "search.posts", "python asyncio", 3, once=True)
        self.assertEqual(native["status"], "requires_host")
        self.assertEqual(native["route"], "host_browser")
        cursor = retrieve.invoke(Client([]), self.config, "bluesky", "search.posts", "python", 3, once=True, cursor="1")
        self.assertEqual(cursor["status"], "invalid_cursor")
        indexed = retrieve.invoke(Client([]), self.config, "bluesky", "search.content", "python asyncio", 3, once=True)
        self.assertEqual(indexed["route"], "host_web_index")
        self.assertEqual(indexed["scope"], "indexed")
        skipped = retrieve.invoke(Client([]), self.config, "bluesky", "search.posts", "python", 3,
                                  once=True, skip_routes=["host_browser"])
        self.assertEqual(skipped["status"], "not_implemented")

    def test_bluesky_browser_discussion_is_scoped_and_cursor_is_not_shared(self):
        target = "https://bsky.app/profile/tqft.bsky.social/post/3mz3ssjonfs2a"
        for action in ("read.post", "list.comments", "list.replies"):
            with self.subTest(action=action):
                out = retrieve.invoke(Client([]), self.config, "bluesky", action, target, 3, once=True,
                                      route_override="host_browser")
                self.assertEqual(out["status"], "requires_host")
                self.assertEqual(out["host_request"]["target"], target)
                self.assertEqual(out["items"], [])
                bad_cursor = retrieve.invoke(Client([]), self.config, "bluesky", action, target, 3, once=True,
                                             cursor="1", route_override="host_browser")
                self.assertEqual(bad_cursor["status"], "invalid_cursor")
        for bad in ("http://bsky.app/profile/a/post/b", "https://bsky.app:443/profile/a/post/b",
                    "https://bsky.app.evil.example/profile/a/post/b", "https://bsky.app/profile/a"):
            with self.subTest(target=bad):
                out = retrieve.invoke(Client([]), self.config, "bluesky", "read.post", bad, 3,
                                      once=True, route_override="host_browser")
                self.assertEqual(out["status"], "invalid_target")

    def test_bluesky_fallback_preserves_unreadable_api_result_with_cursor(self):
        target = "https://bsky.app/profile/did:plc:abc/post/xyz"
        out = retrieve.invoke(Client([{"thread": {}}]), self.config, "bluesky", "list.replies", target, 3,
                              once=True, cursor="1")
        self.assertEqual(out["status"], "unreadable")
        self.assertEqual(out["route"], "bluesky_public_api")

    def test_toutiao_visible_replies_require_an_article_and_preserve_unknown_parent(self):
        target = "https://www.toutiao.com/article/7705764998215107087/#comment"
        out = retrieve.invoke(Client([]), self.config, "toutiao", "list.replies", target, 4, once=True)
        self.assertEqual(out["status"], "requires_host")
        self.assertEqual(out["route"], "host_browser")
        self.assertIsNone(out["host_request"]["parent_id"])
        self.assertEqual(out["items"], [])
        bad_cursor = retrieve.invoke(Client([]), self.config, "toutiao", "list.replies", target, 4, once=True, cursor="1")
        self.assertEqual(bad_cursor["status"], "invalid_cursor")
        for bad in ("http://toutiao.com/article/123", "https://toutiao.com:443/article/123",
                    "https://toutiao.com.evil.example/article/123", "https://www.toutiao.com/video/123"):
            with self.subTest(target=bad):
                result = retrieve.invoke(Client([]), self.config, "toutiao", "list.replies", bad, 4, once=True)
                self.assertEqual(result["status"], "invalid_target")

    def test_explicit_empty_routes_disable_host_index_fallback(self):
        self.config["sources"]["v2ex"] = {"routes": []}
        output = retrieve.invoke(Client([]), self.config, "v2ex", "search.content", "python", 1, once=True)
        self.assertEqual(output["status"], "not_implemented")

    @patch("mss.adapters.mastodon._private_host", return_value=False)
    @patch.dict("os.environ", {}, clear=True)
    def test_mastodon_search_does_not_call_public_full_text_without_token(self, _private):
        client = Client([])
        output = retrieve.invoke(client, self.config, "mastodon", "search.statuses", "python", 1, once=True)
        self.assertEqual(output["status"], "authentication_required")
        self.assertEqual(client.requests, [])

    @patch("mss.adapters.mastodon._private_host", return_value=False)
    @patch.dict("os.environ", {}, clear=True)
    def test_mastodon_context_end_does_not_claim_complete_thread(self, _private):
        data = {"descendants": [{"id": "2", "content": "<p>reply</p>", "account": {"acct": "x"},
                                 "in_reply_to_id": "1"}]}
        output = retrieve.invoke(Client([data]), self.config, "mastodon", "list.replies", "1", 5, once=True)
        self.assertEqual(output["items"][0]["parent_id"], "1")
        self.assertIsNone(output["has_more"])
        self.assertIsNone(output["next_cursor"])

    def test_cross_origin_redirect_rejects_query_string_credentials(self):
        redirect = SafeRedirect()
        req = Request("https://api.example.org/data?api_key=private")
        with self.assertRaises(RetrievalError) as error:
            redirect.redirect_request(req, None, 302, "", {}, "https://elsewhere.example/data")
        self.assertEqual(error.exception.status, "blocked_redirect")

    def test_source_specific_page_cannot_redirect_to_another_origin(self):
        req = Request("https://www.cnblogs.com/post")
        req._mss_same_origin = True
        with self.assertRaises(RetrievalError) as error:
            SafeRedirect().redirect_request(req, None, 302, "", {}, "https://example.com/post")
        self.assertEqual(error.exception.status, "blocked_redirect")

    @patch("mss.adapters.generic._private_host", return_value=False)
    def test_selected_article_source_rejects_other_hosts(self, _private):
        output = retrieve.invoke(Client([]), self.config, "cnblogs", "read.article", "https://example.com/post", 1, once=True)
        self.assertEqual(output["status"], "invalid_target")

    def test_cnblogs_comments_handoff_preserves_parent_and_cursor(self):
        target = "https://www.cnblogs.com/codigger/p/23519349#5429427"
        for action in ("list.comments", "list.replies"):
            with self.subTest(action=action):
                out = retrieve.invoke(Client([]), self.config, "cnblogs", action, target, 3, once=True,
                                      parent_id="5429427", cursor="page-offset")
                self.assertEqual(out["status"], "requires_host")
                self.assertEqual(out["route"], "host_browser")
                self.assertEqual(out["host_request"]["target"], target)
                self.assertEqual(out["host_request"]["parent_id"], "5429427")
                self.assertEqual(out["host_request"]["cursor"], "page-offset")
                self.assertEqual(out["items"], [])
        skipped = retrieve.invoke(Client([]), self.config, "cnblogs", "list.comments", target, 3, once=True,
                                  skip_routes=["host_browser"])
        self.assertEqual(skipped["status"], "not_implemented")

    def test_cnblogs_comment_handoff_rejects_other_hosts_and_objects(self):
        targets = ("http://www.cnblogs.com/codigger/p/23519349", "https://www.cnblogs.com:8443/codigger/p/23519349",
                   "https://www.cnblogs.com.evil.example/codigger/p/23519349", "https://news.cnblogs.com/n/1",
                   "https://www.cnblogs.com/codigger/")
        for target in targets:
            with self.subTest(target=target):
                out = retrieve.invoke(Client([]), self.config, "cnblogs", "list.comments", target, 3, once=True)
                self.assertEqual(out["status"], "invalid_target")

    @patch.dict("os.environ", {"CONGRESS_API_KEY": "test-secret"})
    def test_congress_bills_keep_next_page_and_do_not_expose_key(self):
        data = {"bills": [{"congress": 117, "type": "HR", "number": "3076", "title": "Bill",
                           "introducedDate": "2021-01-01", "latestAction": {"text": "Referred"}}],
                "pagination": {"next": "https://api.congress.gov/v3/bill?offset=1"}}
        output = retrieve.invoke(Client([data]), self.config, "congress_gov", "list.bills", "117", 1, once=True)
        self.assertEqual(output["next_cursor"], "1")
        self.assertEqual(output["items"][0]["introduced_date"], "2021-01-01")
        self.assertNotIn("test-secret", str(output))

    @patch.dict("os.environ", {}, clear=True)
    def test_congress_missing_key_is_explicit(self):
        client = Client([])
        output = retrieve.invoke(client, self.config, "congress_gov", "read.bill", "117/hr/3076", 1, once=True)
        self.assertEqual(output["status"], "not_configured")
        self.assertFalse(client.requests)

    @patch.dict("os.environ", {"FRED_API_KEY": "test-secret"})
    def test_fred_observations_preserve_missing_values_and_page(self):
        data = {"count": 3, "observations": [{"date": "2020-01-01", "value": ".",
                  "realtime_start": "2026-01-01", "realtime_end": "2026-01-01"}]}
        output = retrieve.invoke(Client([data]), self.config, "fred", "list.observations", "GDP", 1, once=True)
        self.assertIsNone(output["items"][0]["value"])
        self.assertIsNone(output["items"][0]["published_at"])
        self.assertEqual(output["next_cursor"], "1")
        self.assertNotIn("test-secret", str(output))

    @patch.dict("os.environ", {}, clear=True)
    def test_fred_missing_key_is_not_empty_success(self):
        output = retrieve.invoke(Client([]), self.config, "fred", "search.series", "gdp", 1, once=True)
        self.assertEqual(output["status"], "not_configured")

    @patch.dict("os.environ", {"SEC_EDGAR_USER_AGENT": "Example Research researcher@example.org"})
    def test_sec_filing_snapshot_does_not_claim_older_history_was_loaded(self):
        data = {"name": "Company", "filings": {"recent": {"accessionNumber": ["0000000001-26-000001"],
                "filingDate": ["2026-01-01"], "form": ["10-K"], "primaryDocument": ["filing.htm"]},
                "files": [{"name": "older.json"}]}}
        output = retrieve.invoke(Client([data]), self.config, "sec_edgar", "read.filer_submissions", "1", 10, once=True)
        self.assertEqual(output["items"][0]["parent_id"], "0000000001")
        self.assertIsNone(output["has_more"])
        self.assertTrue(output["historical_files_available"])
        self.assertNotIn("researcher@example.org", str(output))

    @patch.dict("os.environ", {}, clear=True)
    def test_sec_requires_declared_user_agent(self):
        output = retrieve.invoke(Client([]), self.config, "sec_edgar", "read.filer_submissions", "1", 1, once=True)
        self.assertEqual(output["status"], "not_configured")

    def test_bluesky_unavailable_replies_are_not_silently_counted_as_empty(self):
        uri = "at://did:plc:abc/app.bsky.feed.post/xyz"
        post = {"uri": uri, "record": {"text": "post"}, "author": {"handle": "author"}}
        data = {"thread": {"post": post, "replies": [{"post": post}, {"blocked": True}]}}
        output = retrieve.invoke(Client([data]), self.config, "bluesky", "list.replies", uri, 2, once=True)
        self.assertEqual(output["status"], "partial")
        self.assertEqual(output["unavailable_count"], 1)
        self.assertIsNone(output["has_more"])

    @patch("mss.adapters.opencli.shutil.which", return_value=None)
    @patch.dict("os.environ", {}, clear=True)
    def test_social_browser_handoffs_preserve_requested_action_and_parent(self, _which):
        targets = {
            "xiaohongshu": "https://www.xiaohongshu.com/explore/123",
            "douyin": "https://www.douyin.com/video/123",
            "wechat_mp": "https://mp.weixin.qq.com/s/example",
            "reddit": "https://www.reddit.com/r/test/comments/abc123/example/",
            "youtube": "https://www.youtube.com/watch?v=Qb9s3UiMSTA",
            "bilibili": "https://www.bilibili.com/video/BV1cW4ZeoEvv/",
            "zhihu": "https://www.zhihu.com/question/55493026/answer/1917946747214368790",
            "tieba": "https://tieba.baidu.com/p/11169868106",
        }
        for source, target in targets.items():
            with self.subTest(source=source):
                output = retrieve.invoke(Client([]), self.config, source, "list.replies", target, 2,
                                         once=True, parent_id="parent")
                self.assertEqual(output["status"], "requires_host")
                self.assertEqual(output["route"], "host_browser")
                self.assertEqual(output["host_request"]["action"], "list.replies")
                self.assertEqual(output["host_request"]["parent_id"], "parent")

    def test_douyin_selected_video_and_original_share_identity(self):
        primary = "https://www.douyin.com/video/7552857143385361698"
        rows = [
            {"url": primary, "kind": "video"},
            {"url": "https://jingxuan.douyin.com/m/video/7552857143385361698", "kind": "video"},
            {"url": "https://jingxuan.douyin.com/m/video/7561021379571731727", "kind": "video"},
            {"url": primary, "kind": "comment", "text": "visible user comment"},
        ]
        kept, removed = retrieve.deduplicate("douyin", rows)
        self.assertEqual(removed, 1)
        self.assertEqual(kept, [rows[0], rows[2], rows[3]])

    def test_wechat_verification_page_is_not_article_content_or_login(self):
        html = ("<p>环境异常</p><p>当前环境异常，完成验证后即可继续访问。</p>"
                "<button>去验证</button><p>视频</p>").encode("utf-8")
        target = "https://mp.weixin.qq.com/s/example"
        config = dict(self.config, auth_policy="anonymous_first")
        for source, action in (("wechat_mp", "read.article"), ("website", "read.page")):
            with self.subTest(source=source):
                client = Client([html])
                output = retrieve.invoke(client, config, source, action, target, 1, once=True)
                self.assertEqual(output["status"], "security_block")
                self.assertEqual(output["route"], "public_html")
                self.assertEqual(output["access_phase"], "anonymous")
                self.assertEqual(output["items"], [])
                self.assertNotIn("host_request", output)
                self.assertEqual(len(client.requests), 1)

    def test_wechat_article_can_discuss_verification_without_being_blocked(self):
        html = ("<title>如何理解验证提示</title><article><p>环境异常</p>"
                "<p>当前环境异常，完成验证后即可继续访问。</p><p>去验证</p>"
                "<p>上面是示例提示，本文解释它的来源。</p></article>").encode("utf-8")
        target = "https://mp.weixin.qq.com/s/example"
        output = retrieve.invoke(Client([html]), self.config, "wechat_mp", "read.article", target, 1, once=True)
        self.assertEqual(output["status"], "ok")
        self.assertEqual(output["items"][0]["title"], "如何理解验证提示")
        self.assertIn("本文解释它的来源", output["items"][0]["text"])

    def test_toutiao_browser_search_can_fall_back_to_index(self):
        first = retrieve.invoke(Client([]), self.config, "toutiao", "search.content", "人工智能", 2, once=True)
        fallback = retrieve.invoke(Client([]), self.config, "toutiao", "search.content", "人工智能", 2,
                                   once=True, skip_routes=["host_browser"])
        self.assertEqual(first["route"], "host_browser")
        self.assertEqual(first["status"], "requires_host")
        self.assertEqual(fallback["route"], "host_web_index")
        self.assertEqual(fallback["scope"], "indexed")

    def test_wechat_channels_app_handoff_keeps_action_parent_and_policy(self):
        target = "https://weixin.qq.com/sph/example"
        self.assertEqual(retrieve.detect_source(target), "wechat_channels")
        self.assertEqual(retrieve.detect_source("https://mp.weixin.qq.com/s/example"), "wechat_mp")
        self.assertEqual(retrieve.detect_source("https://weixin.qq.com/other/example"), "website")
        for action in ("search.videos", "read.video", "list.comments", "list.replies"):
            with self.subTest(action=action):
                output = retrieve.invoke(Client([]), self.config, "wechat_channels", action, target, 2,
                                         once=True, parent_id="parent", cursor="cursor")
                self.assertEqual(output["status"], "requires_host")
                self.assertEqual(output["route"], "host_app")
                self.assertEqual(output["host_request"]["app"], "WeChat")
                self.assertEqual(output["host_request"]["parent_id"], "parent")
                self.assertEqual(output["host_request"]["cursor"], "cursor")
                self.assertEqual(output["items"], [])
        self.config["sources"]["wechat_channels"] = {"routes": []}
        blocked = retrieve.invoke(Client([]), self.config, "wechat_channels", "search.videos", "query", 2, once=True)
        self.assertEqual(blocked["status"], "not_implemented")

    def test_browser_sources_have_correct_defaults_and_url_identity(self):
        cases = (("x", "https://x.com/example/status/123", "search.posts", "read.post"),
                 ("kuaishou", "https://www.kuaishou.com/short-video/123", "search.content", "read.content"),
                 ("guba", "https://guba.eastmoney.com/news,600036,123.html", None, "read.thread"),
                 ("segmentfault", "https://segmentfault.com/a/1190000020610336", None, "read.article"),
                 ("medium", "https://medium.com/@writer/article-2da6972a9437", "search.articles", "read.article"))
        for source, target, search_action, read_action in cases:
            with self.subTest(source=source):
                self.assertEqual(retrieve.detect_source(target), source)
                self.assertEqual(retrieve.DEFAULT_READ[source], read_action)
                if search_action:
                    self.assertEqual(retrieve.DEFAULT_SEARCH[source], search_action)
                handoff = retrieve.invoke(Client([]), self.config, source, "list.replies", target, 3,
                                          once=True, parent_id="parent")
                self.assertEqual(handoff["status"], "requires_host")
                self.assertEqual(handoff["route"], "host_browser")
                self.assertEqual(handoff["host_request"]["parent_id"], "parent")
        self.assertEqual(retrieve.detect_source("https://twitter.com/example/status/123"), "x")

    def test_medium_native_search_and_index_are_separate_handoffs(self):
        native = retrieve.invoke(Client([]), self.config, "medium", "search.articles", "python", 3, once=True)
        index = retrieve.invoke(Client([]), self.config, "medium", "search.content", "python", 3, once=True)
        self.assertEqual(native["status"], "requires_host")
        self.assertEqual(native["route"], "host_browser")
        self.assertEqual(index["status"], "requires_host")
        self.assertEqual(index["scope"], "indexed")
        self.assertEqual(index["host_request"]["domain"], "medium.com")

    def test_segmentfault_native_search_and_index_have_distinct_scopes(self):
        self.assertEqual(retrieve.DEFAULT_SEARCH["segmentfault"], "search.site")
        for action in ("search.site", "search.qa", "search.articles"):
            with self.subTest(action=action):
                out = retrieve.invoke(Client([]), self.config, "segmentfault", action, "python asyncio", 3, once=True)
                self.assertEqual(out["status"], "requires_host")
                self.assertEqual(out["route"], "host_browser")
                self.assertEqual(out["host_request"]["action"], action)
        index = retrieve.invoke(Client([]), self.config, "segmentfault", "search.content", "python asyncio", 3, once=True)
        self.assertEqual(index["route"], "host_web_index")
        self.assertEqual(index["scope"], "indexed")

    def test_segmentfault_question_and_answers_require_a_question_target(self):
        target = "https://segmentfault.com/q/1010000012795470"
        for action in ("read.question", "list.answers"):
            with self.subTest(action=action):
                out = retrieve.invoke(Client([]), self.config, "segmentfault", action, target, 3,
                                      once=True, cursor="next-page")
                self.assertEqual(out["status"], "requires_host")
                self.assertEqual(out["route"], "host_browser")
                self.assertEqual(out["host_request"]["target"], target)
                self.assertEqual(out["host_request"]["cursor"], "next-page")
                self.assertEqual(out["items"], [])
        for invalid in ("https://segmentfault.com/a/1190000047743309", "https://segmentfault.com.evil.example/q/1",
                        "https://segmentfault.com:8443/q/1", "http://segmentfault.com/q/1"):
            with self.subTest(target=invalid):
                out = retrieve.invoke(Client([]), self.config, "segmentfault", "list.answers", invalid, 3, once=True)
                self.assertEqual(out["status"], "invalid_target")

    def test_substack_visible_comments_use_article_handoff(self):
        for target in ("https://writer.substack.com/p/story", "https://writer.substack.com/p/story/comments"):
            with self.subTest(target=target):
                output = retrieve.invoke(Client([]), self.config, "substack", "list.comments", target, 4,
                                         once=True, cursor="next-page")
                self.assertEqual(output["status"], "requires_host")
                self.assertEqual(output["route"], "host_browser")
                self.assertEqual(output["host_request"]["target"], target)
                self.assertEqual(output["host_request"]["cursor"], "next-page")
                self.assertEqual(output["items"], [])
        for target in ("https://substack.com.evil.example/p/story", "https://writer.substack.com:8443/p/story",
                       "http://writer.substack.com/p/story", "https://writer.substack.com/",
                       "https://substack.com/p/story"):
            with self.subTest(target=target):
                output = retrieve.invoke(Client([]), self.config, "substack", "list.comments", target, 4, once=True)
                self.assertEqual(output["status"], "invalid_target")
        skipped = retrieve.invoke(Client([]), self.config, "substack", "list.comments",
                                  "https://writer.substack.com/p/story", 4, once=True,
                                  skip_routes=["host_browser"])
        self.assertEqual(skipped["status"], "not_implemented")

    def test_medium_comments_require_medium_host_and_preserve_parent(self):
        target = "https://medium.com/@writer/article-2da6972a9437"
        for action in ("list.comments", "list.replies"):
            with self.subTest(action=action):
                result = retrieve.invoke(Client([]), self.config, "medium", action, target, 3,
                                         once=True, parent_id="response-id", cursor="next-page")
                self.assertEqual(result["status"], "requires_host")
                self.assertEqual(result["host_request"]["parent_id"], "response-id")
                self.assertEqual(result["host_request"]["cursor"], "next-page")
        for target in ("https://medium.com.evil.example/article", "https://medium.com:8443/article", "http://medium.com/article"):
            with self.subTest(target=target):
                result = retrieve.invoke(Client([]), self.config, "medium", "list.comments", target, 3, once=True)
                self.assertEqual(result["status"], "invalid_target")

    def test_guba_snapshot_excludes_other_hosts_and_keeps_offset(self):
        rows = ''.join(f'<tr class="listitem"><td><div class="reply">{n}</div></td>'
                       f'<td><div class="title"><a data-postid="{n}" href="/news,600036,{n}.html">post {n}</a></div></td>'
                       f'<td><div class="author"><a>author {n}</a></div></td></tr>' for n in range(1, 4))
        html = ('<table><tbody class="listbody">' + rows +
                '<tr class="listitem"><td><div class="title"><a data-postid="7" '
                'href="https://example.com/news,600036,7.html">external</a></div></td></tr></tbody></table>').encode()
        first = retrieve.invoke(Client([html]), self.config, "guba", "list.topics", "600036", 1, once=True)
        second = retrieve.invoke(Client([html]), self.config, "guba", "list.topics", "600036", 1,
                                 once=True, cursor=first["next_cursor"])
        self.assertEqual(first["items"][0]["id"], "1")
        self.assertEqual(first["items"][0]["comment_count"], 1)
        self.assertEqual(second["items"][0]["id"], "2")
        self.assertEqual(second["scope"], "stock_forum_first_page_snapshot")
        self.assertIsNone(second["items"][0]["published_at"])
        last = retrieve.invoke(Client([html]), self.config, "guba", "list.topics", "600036", 5,
                               once=True, cursor="2")
        self.assertIsNone(last["has_more"])
        self.assertEqual(len(last["items"]), 1)

    def test_guba_read_preserves_raw_time_and_rejects_other_hosts(self):
        html = (b'<title>Thread</title><div class="newsauthor"><a class="name">Alice</a>'
                b'<div class="time">2026-11-09 13:03:29</div></div><div class="newstext">'
                b'<div class="xeditor_content"><p>Hello <b>world</b></p><script>ignore</script>'
                b'</div></div>')
        url = "https://guba.eastmoney.com/news,600036,123.html"
        output = retrieve.invoke(Client([html]), self.config, "guba", "read.thread", url, 1, once=True)
        self.assertEqual(output["status"], "ok")
        self.assertEqual(output["items"][0]["text"], "Hello world")
        self.assertEqual(output["items"][0]["author"], "Alice")
        self.assertIsNone(output["items"][0]["published_at"])
        self.assertEqual(output["items"][0]["published_at_raw"], "2026-11-09 13:03:29")
        client = Client([])
        denied = retrieve.invoke(client, self.config, "guba", "read.thread",
                                 "https://example.com/news,600036,123.html", 1, once=True)
        self.assertEqual(denied["status"], "invalid_target")
        self.assertEqual(client.requests, [])

    def test_guba_unrecognized_html_does_not_become_empty_success(self):
        output = retrieve.invoke(Client([b'<html>challenge</html>']), self.config, "guba", "list.topics", "600036", 1,
                                 once=True, route_override="guba_public_html")
        self.assertEqual(output["status"], "invalid_response")

    def test_guba_long_thread_marks_text_truncation_without_cursor(self):
        html = ('<div class="newstext"><div class="xeditor_content">' + 'x' * 20001 + '</div></div>').encode()
        url = "https://guba.eastmoney.com/news,600036,123.html"
        output = retrieve.invoke(Client([html]), self.config, "guba", "read.thread", url, 1, once=True)
        self.assertEqual(len(output["items"][0]["text"]), 20000)
        self.assertTrue(output["items"][0]["text_truncated"])
        self.assertTrue(output["has_more"])
        self.assertIsNone(output["next_cursor"])

    def test_douban_book_search_subject_and_short_reviews_are_host_handoffs(self):
        target = "https://book.douban.com/subject/35092665/"
        self.assertEqual(retrieve.detect_source(target), "douban")
        self.assertEqual(retrieve.DEFAULT_SEARCH["douban"], "search.books")
        self.assertEqual(retrieve.DEFAULT_READ["douban"], "read.subject")
        for action, value in (("search.books", "三体"), ("read.subject", target), ("list.short_reviews", target)):
            with self.subTest(action=action):
                output = retrieve.invoke(Client([]), self.config, "douban", action, value, 2, once=True)
                self.assertEqual(output["status"], "requires_host")
                self.assertEqual(output["route"], "host_browser")
                self.assertEqual(output["host_request"]["action"], action)
                self.assertEqual(output["items"], [])
        args = retrieve.parser().parse_args(["expand", target, "--relation", "short_reviews"])
        self.assertEqual(args.relation, "short_reviews")
        catalog_args = retrieve.parser().parse_args(["catalog", "--source", "douban", "--action", "search.books"])
        self.assertEqual(retrieve.catalog(self.config, catalog_args)["count"], 1)

    def test_douban_group_search_and_topic_read_are_distinct_from_books(self):
        for action in ("search.groups", "search.group_topics", "read.group_topic"):
            with self.subTest(action=action):
                output = retrieve.invoke(Client([]), self.config, "douban", action, "target", 2, once=True)
                self.assertEqual(output["status"], "requires_host")
                self.assertEqual(output["host_request"]["action"], action)
        self.assertEqual(retrieve.DEFAULT_SEARCH["douban"], "search.books")
        args = retrieve.parser().parse_args(["search", "人工智能", "--sources", "douban", "--kind", "group_topics", "--once"])
        self.assertEqual(args.kind, "group_topics")

    def test_douban_group_comments_handoff_preserves_parent_and_pagination(self):
        target = "https://www.douban.com/group/topic/504899486/?start=100"
        for action in ("list.comments", "list.replies"):
            with self.subTest(action=action):
                output = retrieve.invoke(Client([]), self.config, "douban", action, target, 5, once=True,
                                         parent_id="6810433605", cursor="100:5")
                self.assertEqual(output["status"], "requires_host")
                self.assertEqual(output["route"], "host_browser")
                self.assertEqual(output["host_request"]["target"], target)
                self.assertEqual(output["host_request"]["parent_id"], "6810433605")
                self.assertEqual(output["host_request"]["cursor"], "100:5")
                self.assertEqual(output["items"], [])
        args = retrieve.parser().parse_args(["catalog", "--source", "douban"])
        actions = retrieve.catalog(self.config, args)["sources"][0]["host_routes"]["host_browser"]
        self.assertIn("list.comments", actions)
        self.assertIn("list.replies", actions)

    def test_douban_group_comments_do_not_claim_other_objects_or_hosts(self):
        targets = ("https://book.douban.com/subject/35092665/",
                   "https://www.douban.com.evil.example/group/topic/123/",
                   "https://www.douban.com:8443/group/topic/123/",
                   "http://www.douban.com/group/topic/123/")
        for target in targets:
            with self.subTest(target=target):
                output = retrieve.invoke(Client([]), self.config, "douban", "list.comments", target, 5, once=True)
                self.assertEqual(output["status"], "invalid_target")
        skipped = retrieve.invoke(Client([]), self.config, "douban", "list.comments",
                                  "https://www.douban.com/group/topic/123/", 5, once=True,
                                  skip_routes=["host_browser"])
        self.assertEqual(skipped["status"], "not_implemented")

    @patch("mss.adapters.opencli.shutil.which", return_value=None)
    def test_36kr_host_handoff_follows_missing_opencli(self, _which):
        for action, target in (("search.articles", "人工智能"), ("read.article", "https://36kr.com/p/4051851187246215")):
            with self.subTest(action=action):
                output = retrieve.invoke(Client([]), self.config, "36kr", action, target, 2, once=True)
                self.assertEqual(output["status"], "requires_host")
                self.assertEqual(output["route"], "host_browser")
                self.assertEqual(output["host_request"]["action"], action)
                self.assertEqual(output["attempts"][0]["status"], "not_configured")

    @patch("mss.adapters.opencli.shutil.which", return_value=None)
    def test_weibo_host_handoff_reuses_visible_discussion_without_opencli(self, _which):
        post = "https://weibo.com/7922194461/RqqvclI73?refer_flag=1001030103_"
        for action, target in (("search.posts", "人工智能"), ("read.post", post),
                               ("list.comments", post), ("list.replies", post)):
            with self.subTest(action=action):
                out = retrieve.invoke(Client([]), self.config, "weibo", action, target, 3, once=True,
                                      parent_id="comment-id", cursor="page-cursor")
                self.assertEqual(out["status"], "requires_host")
                self.assertEqual(out["route"], "host_browser")
                self.assertEqual(out["host_request"]["target"], target)
                self.assertEqual(out["host_request"]["parent_id"], "comment-id")
                self.assertEqual(out["host_request"]["cursor"], "page-cursor")
                self.assertEqual(out["items"], [])
        self.config["sources"]["weibo"] = {"routes": ["opencli"]}
        out = retrieve.invoke(Client([]), self.config, "weibo", "list.replies", post, 3, once=True)
        self.assertEqual(out["status"], "not_implemented")

    @patch("mss.adapters.opencli.shutil.which", return_value="installed-opencli")
    def test_weibo_alphanumeric_post_comments_use_host_without_breaking_opencli(self, _which):
        post = "https://weibo.com/7922194461/RqqvclI73"
        out = retrieve.invoke(Client([]), self.config, "weibo", "list.comments", post, 3, once=True)
        self.assertEqual(out["status"], "requires_host")
        self.assertEqual(out["route"], "host_browser")
        self.assertEqual(out["attempts"], [])
        next_page = retrieve.invoke(Client([]), self.config, "weibo", "search.posts", "人工智能", 3,
                                    once=True, cursor="page-cursor")
        self.assertEqual(next_page["status"], "requires_host")
        self.assertEqual(next_page["host_request"]["cursor"], "page-cursor")

    def test_weibo_host_discussion_rejects_unverified_targets(self):
        targets = ("https://weibo.com.evil.example/7922194461/RqqvclI73",
                   "https://weibo.com:8443/7922194461/RqqvclI73", "http://weibo.com/7922194461/RqqvclI73",
                   "https://weibo.com/u/7922194461")
        for target in targets:
            with self.subTest(target=target):
                out = retrieve.invoke(Client([]), self.config, "weibo", "list.replies", target, 3, once=True,
                                      route_override="host_browser")
                self.assertEqual(out["status"], "invalid_target")

    def test_csdn_search_cursor_preserves_unreturned_results_on_page(self):
        data = {"total_page": 2.0, "result_vos": [{"id": str(n), "title": f"<em>hit</em>{n}"} for n in range(3)]}
        first = retrieve.invoke(Client([data]), self.config, "csdn", "search.blogs", "python", 2, once=True)
        second = retrieve.invoke(Client([data]), self.config, "csdn", "search.blogs", "python", 2, once=True,
                                 cursor=first["next_cursor"])
        self.assertEqual([x["id"] for x in first["items"]], ["0", "1"])
        self.assertEqual([x["id"] for x in second["items"]], ["2"])
        self.assertEqual(second["next_cursor"], "2:0")

    def test_csdn_comment_reply_cursor_keeps_parent_and_page(self):
        info = {"commentId": 71, "parentId": 0, "content": "top", "postTime": "2026-01-01"}
        replies = [{"commentId": 72, "parentId": 71, "content": "first"},
                   {"commentId": 73, "parentId": 72, "content": "second"}]
        data = {"code": 200, "data": {"pageCount": 1, "list": [{"info": info, "sub": replies}]}}
        target = "https://blog.csdn.net/example/article/details/123?tracking=1"
        comments = retrieve.invoke(Client([data]), self.config, "csdn", "list.comments", target, 1, once=True)
        top = comments["items"][0]
        self.assertEqual(top["parent_id"], "123")
        self.assertEqual(top["reply_cursor"], "1:0")
        first = retrieve.invoke(Client([data]), self.config, "csdn", "list.replies", target, 1, once=True,
                                parent_id=top["id"], cursor=top["reply_cursor"])
        second = retrieve.invoke(Client([data]), self.config, "csdn", "list.replies", target, 1, once=True,
                                 parent_id=top["id"], cursor=first["next_cursor"])
        self.assertEqual(first["items"][0]["parent_id"], "71")
        self.assertEqual(second["items"][0]["parent_id"], "72")
        self.assertIsNone(second["has_more"])
        self.assertEqual(second["scope"], "embedded_replies_on_comment_page")

    def test_csdn_replies_require_parent_and_do_not_call_other_hosts(self):
        missing = retrieve.invoke(Client([]), self.config, "csdn", "list.replies", "123", 2, once=True)
        self.assertEqual(missing["status"], "invalid_request")
        other = retrieve.invoke(Client([]), self.config, "csdn", "list.comments",
                                "https://example.org/user/article/details/123", 2, once=True)
        self.assertEqual(other["status"], "invalid_target")
        wrong_article = {"code": 200, "data": {"pageCount": 1, "list": [
            {"info": {"commentId": 2, "articleId": 999}, "sub": []}]}}
        output = retrieve.invoke(Client([wrong_article]), self.config, "csdn", "list.comments", "123", 2, once=True)
        self.assertEqual(output["status"], "invalid_response")

    def test_discord_requires_explicit_guild_channel_and_bot_token(self):
        client = Client([])
        output = retrieve.invoke(client, self.config, "discord", "search.guild_messages", "python", 2, once=True)
        self.assertEqual(output["status"], "not_configured")
        self.config["sources"]["discord"] = {"guild_id": "123", "channel_id": "456"}
        with patch.dict("os.environ", {"DISCORD_BOT_TOKEN": ""}):
            output = retrieve.invoke(client, self.config, "discord", "search.guild_messages", "python", 2, once=True)
        self.assertEqual(output["status"], "not_configured")
        self.assertEqual(client.requests, [])

    @patch.dict("os.environ", {"DISCORD_BOT_TOKEN": "test-secret"})
    def test_discord_search_scopes_channel_and_pages_by_requested_size(self):
        self.config["sources"]["discord"] = {"guild_id": "123", "channel_id": "456"}
        data = {"total_results": 10, "messages": [[{"id": "789", "channel_id": "456",
                "content": "hello", "author": {"username": "a"}}]]}
        client = Client([data])
        output = retrieve.invoke(client, self.config, "discord", "search.guild_messages", "hello", 2, once=True)
        self.assertEqual(output["status"], "ok")
        self.assertEqual(output["next_cursor"], "2")
        self.assertIsNone(output["has_more"])
        self.assertEqual(client.requests[0][1]["params"]["channel_id"], "456")
        self.assertNotIn("test-secret", str(output))

    @patch.dict("os.environ", {"DISCORD_BOT_TOKEN": "test-secret"})
    def test_discord_pending_index_and_redacted_content_are_not_empty_success(self):
        self.config["sources"]["discord"] = {"guild_id": "123", "channel_id": "456"}
        pending = retrieve.invoke(Client([{"code": 110000, "retry_after": 2}]), self.config,
                                  "discord", "search.guild_messages", "hello", 2, once=True)
        self.assertEqual(pending["status"], "index_pending")
        self.assertEqual(pending["retry_after"], 2)
        row = {"id": "789", "channel_id": "456", "content": "", "author": {"username": "a"}}
        redacted = retrieve.invoke(Client([row]), self.config, "discord", "read.message", "789", 1, once=True)
        self.assertEqual(redacted["status"], "partial")
        self.assertEqual(redacted["items"][0]["content_status"], "empty_or_unavailable")

    @patch.dict("os.environ", {"DISCORD_BOT_TOKEN": "test-secret"})
    def test_discord_rejects_other_channels_and_preserves_reply_reference(self):
        self.config["sources"]["discord"] = {"guild_id": "123", "channel_id": "456"}
        client = Client([])
        denied = retrieve.invoke(client, self.config, "discord", "read.message",
                                 "https://discord.com/channels/123/999/789", 1, once=True)
        self.assertEqual(denied["status"], "invalid_target")
        self.assertEqual(client.requests, [])
        row = {"id": "790", "channel_id": "456", "content": "reply",
               "message_reference": {"message_id": "789"}, "referenced_message": None}
        data = {"total_results": 1, "messages": [[row]]}
        client = Client([data])
        output = retrieve.invoke(client, self.config, "discord", "list.replies", "789", 2, once=True)
        self.assertEqual(output["items"][0]["parent_id"], "789")
        self.assertEqual(output["items"][0]["reference_state"], "deleted")
        self.assertEqual(client.requests[0][1]["params"]["replied_to_message_id"], "789")

    @patch("mss.adapters.generic._private_host", return_value=False)
    def test_publication_feed_cursor_preserves_remaining_entries(self, _private):
        rss = b"<rss><channel><item><guid>1</guid><title>one</title></item><item><guid>2</guid><title>two</title></item></channel></rss>"
        client = Client([rss])
        output = retrieve.invoke(client, self.config, "substack", "list.feed", "https://writer.substack.com", 1, once=True)
        self.assertEqual(output["next_cursor"], "1")
        self.assertEqual(client.requests[0][0], "https://writer.substack.com/feed")
        second = retrieve.invoke(Client([rss]), self.config, "substack", "list.feed", "https://writer.substack.com", 1, once=True, cursor="1")
        self.assertEqual(second["items"][0]["title"], "two")
        self.assertEqual(second["scope"], "feed_snapshot")

    @patch("mss.adapters.generic._private_host", return_value=True)
    def test_rss_rejects_private_network_targets_by_default(self, _private):
        client = Client([])
        output = retrieve.invoke(client, self.config, "rss", "list.feed", "http://127.0.0.1/feed", 1)
        self.assertEqual(output["status"], "blocked_target")
        self.assertFalse(client.requests)

    @patch.dict("os.environ", {}, clear=True)
    @patch("mss.core._windows_user_env", return_value="configured-value")
    def test_windows_user_environment_is_used_when_process_has_no_value(self, lookup):
        self.assertEqual(env_value("FRED_API_KEY"), "configured-value")
        lookup.assert_called_once_with("FRED_API_KEY")

    @patch.dict("os.environ", {"FRED_API_KEY": ""}, clear=True)
    @patch("mss.core._windows_user_env", return_value="configured-value")
    def test_explicit_empty_process_value_does_not_restore_user_setting(self, lookup):
        self.assertIsNone(env_value("FRED_API_KEY"))
        lookup.assert_not_called()

    def test_eastmoney_quote_missing_price_is_not_zero_or_current_time(self):
        data = {"data": {"diff": [{"f12": "600000", "f13": 1, "f14": "Example", "f2": "-", "f3": 1.2}]}}
        output = retrieve.invoke(Client([data]), self.config, "eastmoney", "read.quote", "SH600000", 1, once=True)
        self.assertIsNone(output["items"][0]["price"])
        self.assertIsNone(output["items"][0]["published_at"])
        self.assertEqual(output["scope"], "public_quote_snapshot")

    def test_eastmoney_announcements_keep_exchange_and_next_page(self):
        data = {"data": {"total_hits": 3, "page_index": 1, "page_size": 1, "list": [{"art_code": "AN123", "title": "Notice",
                "codes": [{"stock_code": "600000", "short_name": "Example"}]}]}}
        output = retrieve.invoke(Client([data]), self.config, "eastmoney", "list.announcements", "SHA", 1, once=True)
        self.assertEqual(output["items"][0]["parent_id"], "600000")
        self.assertEqual(output["next_cursor"], "2")
        self.assertIn("notices/detail/600000/AN123", output["items"][0]["url"])

    def test_juejin_hot_list_preserves_remaining_snapshot(self):
        data = {"err_no": 0, "data": [{"content": {"content_id": str(6800000000000000000 + n), "title": str(n)},
                 "content_counter": {}, "author": {}} for n in range(3)]}
        first = retrieve.invoke(Client([data]), self.config, "juejin", "list.hot", "backend", 1, once=True)
        second = retrieve.invoke(Client([data]), self.config, "juejin", "list.hot", "backend", 1, once=True, cursor=first["next_cursor"])
        self.assertEqual(second["items"][0]["title"], "1")
        self.assertEqual(second["scope"], "category_hot_snapshot")

    def test_juejin_zero_timestamp_is_unknown_not_the_unix_epoch(self):
        data = {"err_no": 0, "data": [{"content": {"content_id": "7703844942363918370", "ctime": 0},
                 "content_counter": {}, "author": {}}]}
        output = retrieve.invoke(Client([data]), self.config, "juejin", "list.hot", "backend", 1, once=True)
        self.assertIsNone(output["items"][0]["published_at"])

    def test_juejin_recommendations_are_not_keyword_search(self):
        output = retrieve.invoke(Client([]), self.config, "juejin", "list.recommended", "python", 1, once=True)
        self.assertEqual(output["status"], "invalid_target")

    def test_juejin_comments_keep_article_parent_and_provider_cursor(self):
        ident = "7703844942363918370"
        data = {"err_no": 0, "has_more": True, "cursor": "7", "data": [{"comment_info": {
                "comment_id": "9", "comment_content": "hello", "reply_count": 2}, "user_info": {"user_name": "reader"}}]}
        output = retrieve.invoke(Client([data]), self.config, "juejin", "list.comments", ident, 1, once=True)
        self.assertEqual(output["items"][0]["parent_id"], ident)
        self.assertEqual(output["items"][0]["reply_count"], 2)
        self.assertEqual(output["next_cursor"], "7")

    def test_juejin_embedded_replies_preserve_page_cursor_and_actual_parent(self):
        ident = "7591413678983266350"
        def reply(reply_id, reply_to):
            return {"reply_info": {"reply_id": reply_id, "reply_comment_id": "9", "item_id": ident,
                    "reply_to_reply_id": reply_to, "reply_content": reply_id}, "user_info": {"user_name": "reader"}}
        data = {"err_no": 0, "has_more": False, "cursor": "0", "data": [{"comment_info": {
                "comment_id": "9", "comment_content": "parent", "reply_count": 4},
                "user_info": {}, "reply_infos": [reply("10", "0"), reply("11", "10")]}]}
        comments = retrieve.invoke(Client([data]), self.config, "juejin", "list.comments", ident, 1, once=True)
        reply_cursor = comments["items"][0]["reply_cursor"]
        self.assertEqual(reply_cursor, "0:1:0")
        client = Client([data])
        first = retrieve.invoke(client, self.config, "juejin", "list.replies", ident, 1, once=True,
                                parent_id="9", cursor=reply_cursor)
        self.assertEqual(first["items"][0]["parent_id"], "9")
        self.assertEqual(first["next_cursor"], "0:1:1")
        request = json.loads(client.requests[0][1]["data"])
        self.assertEqual((request["cursor"], request["limit"]), ("0", 1))
        second = retrieve.invoke(Client([data]), self.config, "juejin", "list.replies", ident, 1, once=True,
                                 parent_id="9", cursor=first["next_cursor"])
        self.assertEqual(second["items"][0]["parent_id"], "10")
        self.assertEqual(second["items"][0]["thread_id"], "9")
        self.assertEqual(second["scope"], "embedded_reply_preview")
        self.assertIsNone(second["has_more"])
        self.assertIsNone(second["next_cursor"])

    def test_juejin_embedded_replies_do_not_invent_missing_parent_or_empty_preview(self):
        ident = "7591413678983266350"
        client = Client([])
        missing = retrieve.invoke(client, self.config, "juejin", "list.replies", ident, 1, once=True, cursor="0:20:0")
        self.assertEqual(missing["status"], "invalid_request")
        invalid_cursor = retrieve.invoke(client, self.config, "juejin", "list.replies", ident, 1,
                                         once=True, parent_id="9", cursor="0")
        self.assertEqual(invalid_cursor["status"], "invalid_cursor")
        self.assertEqual(client.requests, [])
        row = {"comment_info": {"comment_id": "9", "reply_count": 2}, "reply_infos": []}
        data = {"err_no": 0, "has_more": False, "cursor": "0", "data": [row]}
        empty = retrieve.invoke(Client([data]), self.config, "juejin", "list.replies", ident, 1,
                                once=True, parent_id="9", cursor="0:20:0")
        self.assertEqual(empty["status"], "partial")
        row["comment_info"].pop("reply_count")
        unknown_count = retrieve.invoke(Client([data]), self.config, "juejin", "list.replies", ident, 1,
                                        once=True, parent_id="9", cursor="0:20:0")
        self.assertEqual(unknown_count["status"], "partial")
        row["comment_info"]["reply_count"] = 0
        known_empty = retrieve.invoke(Client([data]), self.config, "juejin", "list.replies", ident, 1,
                                      once=True, parent_id="9", cursor="0:20:0")
        self.assertEqual(known_empty["status"], "ok")
        row["reply_infos"] = [{"reply_info": {"reply_id": "10", "reply_comment_id": "9",
                               "item_id": ident, "reply_content": "reply"}}]
        unknown = retrieve.invoke(Client([data]), self.config, "juejin", "list.replies", ident, 1,
                                  once=True, parent_id="9", cursor="0:20:0")
        self.assertIsNone(unknown["items"][0]["parent_id"])

    def test_juejin_embedded_reply_rejects_wrong_article(self):
        ident = "7591413678983266350"
        row = {"comment_info": {"comment_id": "9"}, "reply_infos": [{"reply_info": {
               "reply_id": "10", "reply_comment_id": "9", "item_id": "9999999999999999999"}}]}
        data = {"err_no": 0, "has_more": False, "cursor": "0", "data": [row]}
        output = retrieve.invoke(Client([data]), self.config, "juejin", "list.replies", ident, 1,
                                 once=True, parent_id="9", cursor="0:20:0")
        self.assertEqual(output["status"], "invalid_response")

    def test_juejin_reply_cursor_keeps_nonfirst_comment_page(self):
        ident = "7591413678983266350"
        row = {"comment_info": {"comment_id": "9", "reply_count": 1}, "reply_infos": [{"reply_info": {
               "reply_id": "10", "reply_comment_id": "9", "reply_to_reply_id": "0", "item_id": ident}}]}
        data = {"err_no": 0, "has_more": True, "cursor": "41", "data": [row]}
        comments = retrieve.invoke(Client([data]), self.config, "juejin", "list.comments", ident, 1,
                                   once=True, cursor="40")
        self.assertEqual(comments["items"][0]["reply_cursor"], "40:1:0")
        client = Client([data])
        reply = retrieve.invoke(client, self.config, "juejin", "list.replies", ident, 1, once=True,
                                parent_id="9", cursor=comments["items"][0]["reply_cursor"])
        self.assertEqual(reply["items"][0]["parent_id"], "9")
        self.assertEqual(json.loads(client.requests[0][1]["data"])["cursor"], "40")
        missing = retrieve.invoke(Client([data]), self.config, "juejin", "list.replies", ident, 1, once=True,
                                  parent_id="99", cursor="40:1:0")
        self.assertEqual(missing["status"], "not_found")


if __name__ == "__main__":
    unittest.main()
