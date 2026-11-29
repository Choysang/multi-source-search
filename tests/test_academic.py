import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import retrieve
from mss.core import DEFAULT_CONFIG


class Client:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.requests = []

    def json(self, url, **kwargs):
        self.calls += 1
        self.requests.append((url, kwargs))
        return self.responses.pop(0), {}

    def request(self, url, **kwargs):
        self.calls += 1
        self.requests.append((url, kwargs))
        return self.responses.pop(0), {}


class AcademicTests(unittest.TestCase):
    def setUp(self):
        self.config = copy.deepcopy(DEFAULT_CONFIG)
        self.config["network_profile"] = "international"

    def test_crossref_search_preserves_doi_and_offset(self):
        response = {"message": {"total-results": 7, "items": [{"DOI": "10.1234/example", "title": ["A paper"],
                     "published": {"date-parts": [[2025, 2, 3]]}}]}}
        client = Client([response])
        output = retrieve.invoke(client, self.config, "crossref", "search.works", "topic", 1, once=True)
        self.assertEqual(output["items"][0]["url"], "https://doi.org/10.1234/example")
        self.assertEqual(output["items"][0]["published_at"], "2025-02-03")
        self.assertEqual(output["next_cursor"], "1")

    def test_openalex_reconstructs_abstract_only_when_available(self):
        response = {"id": "https://openalex.org/W1", "display_name": "Study", "publication_date": "2020-01-01",
                    "abstract_inverted_index": {"world": [1], "hello": [0]}, "authorships": []}
        output = retrieve.invoke(Client([response]), self.config, "openalex", "read.work", "https://openalex.org/W1", 1, once=True)
        self.assertEqual(output["items"][0]["text"], "hello world")

    def test_arxiv_search_marks_preprint_abstract_and_cursor(self):
        atom = b'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"><opensearch:totalResults>2</opensearch:totalResults><entry><id>http://arxiv.org/abs/2501.00001</id><title>Example</title><summary>Abstract</summary><published>2025-01-01T00:00:00Z</published></entry></feed>'''
        output = retrieve.invoke(Client([atom]), self.config, "arxiv", "search.works", "topic", 1, once=True)
        self.assertEqual(output["scope"], "preprint_metadata_and_abstract")
        self.assertEqual(output["items"][0]["url"], "https://arxiv.org/abs/2501.00001")
        self.assertEqual(output["next_cursor"], "1")

    def test_pubmed_read_preserves_labeled_abstract(self):
        xml = b'''<PubmedArticleSet><PubmedArticle><MedlineCitation><Article><ArticleTitle>Study <i>title</i></ArticleTitle><Abstract><AbstractText Label="RESULTS">Result text.</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>'''
        output = retrieve.invoke(Client([xml]), self.config, "pubmed", "read.work", "https://pubmed.ncbi.nlm.nih.gov/123/", 1, once=True)
        self.assertEqual(output["items"][0]["text"], "RESULTS: Result text.")
        self.assertEqual(output["scope"], "abstract")
        self.assertIsNone(output["items"][0]["published_at"])

    def test_arxiv_legacy_id_preserves_category(self):
        atom = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/cs/9801001</id><title>Example</title><summary>Abstract</summary></entry></feed>'''
        output = retrieve.invoke(Client([atom]), self.config, "arxiv", "read.work", "cs/9801001", 1, once=True)
        self.assertEqual(output["items"][0]["id"], "cs/9801001")


if __name__ == "__main__":
    unittest.main()
