from __future__ import annotations

import json
import unittest

from paper_fetch.search import dedupe_search_results, search_crossref_keyword, search_openalex_keyword, search_papers
from paper_fetch.search import PaperSearchResult


class FakeTransport:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return {
            "url": "https://api.crossref.org/works?query=test",
            "body": json.dumps(self.payload).encode("utf-8"),
        }


class SearchTests(unittest.TestCase):
    def test_search_crossref_keyword_returns_fetchable_unique_candidates(self) -> None:
        transport = FakeTransport(
            {
                "message": {
                    "items": [
                        {
                            "DOI": "10.1000/A",
                            "title": ["First paper"],
                            "container-title": ["Journal"],
                            "publisher": "Publisher",
                            "issued": {"date-parts": [[2024, 1, 2]]},
                            "resource": {"primary": {"URL": "https://example.test/a"}},
                        },
                        {
                            "DOI": "10.1000/a",
                            "title": ["Duplicate paper"],
                        },
                        {
                            "title": ["Title only paper"],
                            "URL": "https://example.test/title-only",
                        },
                    ]
                }
            }
        )

        results = search_crossref_keyword(
            "machine learning",
            limit=10,
            transport=transport,
            env={"CROSSREF_MAILTO": "dev@example.test"},
            filter_="type:journal-article",
        )

        self.assertEqual([result.query for result in results], ["10.1000/a", "https://example.test/title-only"])
        self.assertEqual(results[0].title, "First paper")
        self.assertEqual(results[0].published, "2024-1-2")
        self.assertEqual(results[0].journal_title, "Journal")
        _, _, kwargs = transport.calls[0]
        self.assertEqual(kwargs["query"]["query"], "machine learning")
        self.assertEqual(kwargs["query"]["rows"], "10")
        self.assertEqual(kwargs["query"]["filter"], "type:journal-article")
        self.assertEqual(kwargs["query"]["mailto"], "dev@example.test")

    def test_search_crossref_keyword_rejects_empty_keyword(self) -> None:
        with self.assertRaises(ValueError):
            search_crossref_keyword(" ", limit=10, transport=FakeTransport({}), env={})

    def test_search_openalex_keyword_returns_fetchable_candidates_with_abstracts(self) -> None:
        transport = FakeTransport(
            {
                "results": [
                    {
                        "doi": "https://doi.org/10.1000/OA",
                        "title": "OpenAlex paper",
                        "publication_year": 2025,
                        "abstract_inverted_index": {"Lightweight": [0], "steel": [1], "study": [2]},
                        "open_access": {"is_oa": True},
                        "primary_location": {
                            "landing_page_url": "https://example.test/openalex",
                            "source": {"display_name": "Materials Journal"},
                        },
                    }
                ]
            }
        )

        results = search_openalex_keyword(
            "lightweight steel",
            limit=5,
            transport=transport,
            env={"CROSSREF_MAILTO": "dev@example.test"},
            filter_="from_publication_date:2024-01-01,type:article",
        )

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].query, "10.1000/oa")
        self.assertEqual(results[0].source, "openalex")
        self.assertEqual(results[0].abstract, "Lightweight steel study")
        self.assertEqual(results[0].year, 2025)
        self.assertTrue(results[0].open_access)
        self.assertEqual(results[0].journal_title, "Materials Journal")
        _, url, kwargs = transport.calls[0]
        self.assertEqual(url, "https://api.openalex.org/works")
        self.assertEqual(kwargs["query"]["search"], "lightweight steel")
        self.assertEqual(kwargs["query"]["per-page"], "5")
        self.assertEqual(kwargs["query"]["filter"], "from_publication_date:2024-01-01,type:article")
        self.assertEqual(kwargs["query"]["mailto"], "dev@example.test")

    def test_dedupe_search_results_prefers_first_source_order(self) -> None:
        results = dedupe_search_results(
            [
                PaperSearchResult(query="10.1000/a", doi="10.1000/a", title="Same Title", source="openalex", rank=1),
                PaperSearchResult(query="10.1000/A", doi="10.1000/a", title="Duplicate DOI", source="crossref", rank=1),
                PaperSearchResult(query="title", doi=None, title="Same   Title", source="crossref", rank=2),
                PaperSearchResult(query="10.1000/b", doi="10.1000/b", title="Other", source="crossref", rank=3),
            ],
            limit=10,
        )

        self.assertEqual([result.query for result in results], ["10.1000/a", "10.1000/b"])
        self.assertEqual([result.rank for result in results], [1, 2])

    def test_search_papers_all_queries_openalex_then_crossref_and_dedupes(self) -> None:
        class MultiPayloadTransport:
            def __init__(self):
                self.calls = []

            def request(self, method, url, **kwargs):
                self.calls.append((method, url, kwargs))
                if "openalex" in url:
                    payload = {
                        "results": [
                            {"doi": "10.1000/a", "title": "A", "publication_year": 2025},
                        ]
                    }
                else:
                    payload = {
                        "message": {
                            "items": [
                                {"DOI": "10.1000/A", "title": ["A duplicate"]},
                                {"DOI": "10.1000/B", "title": ["B"]},
                            ]
                        }
                    }
                return {"url": url, "body": json.dumps(payload).encode("utf-8")}

        transport = MultiPayloadTransport()
        results = search_papers(
            "test",
            source="all",
            limit=10,
            transport=transport,
            env={},
            crossref_filter="type:journal-article",
            openalex_filter="type:article",
        )

        self.assertEqual([result.query for result in results], ["10.1000/a", "10.1000/b"])
        self.assertEqual([call[1] for call in transport.calls], ["https://api.openalex.org/works", "https://api.crossref.org/works"])
