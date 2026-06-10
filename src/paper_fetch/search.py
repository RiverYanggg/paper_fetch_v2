"""Keyword search helpers for building batch fetch query lists."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Literal, Mapping
import urllib.parse

from .config import build_user_agent
from .http import DEFAULT_TIMEOUT_SECONDS, HttpTransport, RequestFailure
from .metadata.crossref import CrossrefLookupClient
from .metadata.types import CrossrefMetadata
from .providers.base import map_request_failure
from .publisher_identity import normalize_doi

SearchSource = Literal["crossref", "openalex", "all"]


@dataclass(frozen=True)
class PaperSearchResult:
    """A candidate paper returned by a scholarly index search."""

    query: str
    doi: str | None
    title: str | None
    source: str
    rank: int
    published: str | None = None
    journal_title: str | None = None
    publisher: str | None = None
    landing_page_url: str | None = None
    abstract: str | None = None
    year: int | None = None
    open_access: bool | None = None
    matched_query: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "query": self.query,
            "doi": self.doi,
            "title": self.title,
            "source": self.source,
            "published": self.published,
            "journal_title": self.journal_title,
            "publisher": self.publisher,
            "landing_page_url": self.landing_page_url,
            "abstract": self.abstract,
            "year": self.year,
            "open_access": self.open_access,
            "matched_query": self.matched_query,
        }


def _metadata_to_search_result(metadata: CrossrefMetadata, *, rank: int, matched_query: str) -> PaperSearchResult | None:
    doi = normalize_doi(metadata.get("doi"))
    title = (metadata.get("title") or "").strip() or None
    landing_page_url = (metadata.get("landing_page_url") or "").strip() or None
    query = doi or landing_page_url or title
    if not query:
        return None
    return PaperSearchResult(
        query=query,
        doi=doi,
        title=title,
        source="crossref",
        rank=rank,
        published=metadata.get("published"),
        journal_title=metadata.get("journal_title"),
        publisher=metadata.get("publisher"),
        landing_page_url=landing_page_url,
        abstract=metadata.get("abstract"),
        matched_query=matched_query,
    )


def search_crossref_keyword(
    keyword: str,
    *,
    limit: int,
    transport: HttpTransport,
    env: Mapping[str, str],
    filter_: str | None = None,
) -> list[PaperSearchResult]:
    """Search Crossref works by keyword and return fetchable candidates."""

    normalized_keyword = keyword.strip()
    if not normalized_keyword:
        raise ValueError("search keyword must not be empty.")
    if limit <= 0:
        raise ValueError("search limit must be greater than 0.")

    client = CrossrefLookupClient(transport, env)
    params = client.query_params()
    params.update(
        {
            "query": normalized_keyword,
            "rows": str(limit),
            "sort": "relevance",
            "order": "desc",
        }
    )
    if filter_ and filter_.strip():
        params["filter"] = filter_.strip()

    try:
        response = transport.request(
            "GET",
            "https://api.crossref.org/works",
            headers={
                "Accept": "application/json",
                "User-Agent": build_user_agent(env),
            },
            query=params,
            timeout=DEFAULT_TIMEOUT_SECONDS,
            retry_on_rate_limit=True,
            retry_on_transient=True,
        )
    except RequestFailure as exc:
        raise map_request_failure(exc) from exc

    payload = json.loads(response["body"].decode("utf-8"))
    items = payload.get("message", {}).get("items", [])
    results: list[PaperSearchResult] = []
    seen_queries: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        result = _metadata_to_search_result(
            client.normalize_message(item, response["url"]),
            rank=len(results) + 1,
            matched_query=normalized_keyword,
        )
        if result is None:
            continue
        key = result.query.lower()
        if key in seen_queries:
            continue
        seen_queries.add(key)
        results.append(result)
        if len(results) >= limit:
            break
    return results


def _openalex_abstract_text(index: Mapping[str, Any] | None) -> str | None:
    if not isinstance(index, Mapping) or not index:
        return None
    positions: list[tuple[int, str]] = []
    for token, raw_indexes in index.items():
        if not isinstance(token, str):
            continue
        if not isinstance(raw_indexes, list):
            continue
        for raw_index in raw_indexes:
            if isinstance(raw_index, int):
                positions.append((raw_index, token))
    if not positions:
        return None
    return " ".join(token for _, token in sorted(positions)).strip() or None


def _openalex_primary_location_url(work: Mapping[str, Any]) -> str | None:
    primary_location = work.get("primary_location")
    if isinstance(primary_location, Mapping):
        landing_page_url = primary_location.get("landing_page_url")
        if isinstance(landing_page_url, str) and landing_page_url.strip():
            return landing_page_url.strip()
        source = primary_location.get("source")
        if isinstance(source, Mapping):
            homepage_url = source.get("homepage_url")
            if isinstance(homepage_url, str) and homepage_url.strip():
                return homepage_url.strip()
    ids = work.get("ids")
    if isinstance(ids, Mapping):
        openalex_url = ids.get("openalex")
        if isinstance(openalex_url, str) and openalex_url.strip():
            return openalex_url.strip()
    return None


def _openalex_source_name(work: Mapping[str, Any]) -> str | None:
    primary_location = work.get("primary_location")
    if not isinstance(primary_location, Mapping):
        return None
    source = primary_location.get("source")
    if not isinstance(source, Mapping):
        return None
    display_name = source.get("display_name")
    return display_name.strip() if isinstance(display_name, str) and display_name.strip() else None


def _openalex_result_to_search_result(
    work: Mapping[str, Any],
    *,
    rank: int,
    matched_query: str,
) -> PaperSearchResult | None:
    doi = normalize_doi(work.get("doi") if isinstance(work.get("doi"), str) else None)
    title = work.get("title")
    title_text = title.strip() if isinstance(title, str) and title.strip() else None
    landing_page_url = _openalex_primary_location_url(work)
    query = doi or landing_page_url or title_text
    if not query:
        return None
    publication_year = work.get("publication_year")
    year = publication_year if isinstance(publication_year, int) else None
    open_access_payload = work.get("open_access")
    is_open_access = (
        bool(open_access_payload.get("is_oa"))
        if isinstance(open_access_payload, Mapping) and open_access_payload.get("is_oa") is not None
        else None
    )
    return PaperSearchResult(
        query=query,
        doi=doi,
        title=title_text,
        source="openalex",
        rank=rank,
        published=str(year) if year is not None else None,
        journal_title=_openalex_source_name(work),
        landing_page_url=landing_page_url,
        abstract=_openalex_abstract_text(work.get("abstract_inverted_index")),
        year=year,
        open_access=is_open_access,
        matched_query=matched_query,
    )


def search_openalex_keyword(
    keyword: str,
    *,
    limit: int,
    transport: HttpTransport,
    env: Mapping[str, str],
    filter_: str | None = None,
) -> list[PaperSearchResult]:
    """Search OpenAlex works by keyword and return fetchable candidates."""

    normalized_keyword = keyword.strip()
    if not normalized_keyword:
        raise ValueError("search keyword must not be empty.")
    if limit <= 0:
        raise ValueError("search limit must be greater than 0.")

    params = {
        "search": normalized_keyword,
        "per-page": str(limit),
    }
    mailto = env.get("CROSSREF_MAILTO", "").strip()
    if mailto:
        params["mailto"] = mailto
    if filter_ and filter_.strip():
        params["filter"] = filter_.strip()

    try:
        response = transport.request(
            "GET",
            "https://api.openalex.org/works",
            headers={
                "Accept": "application/json",
                "User-Agent": build_user_agent(env),
            },
            query=params,
            timeout=DEFAULT_TIMEOUT_SECONDS,
            retry_on_rate_limit=True,
            retry_on_transient=True,
        )
    except RequestFailure as exc:
        raise map_request_failure(exc) from exc

    payload = json.loads(response["body"].decode("utf-8"))
    items = payload.get("results", [])
    results: list[PaperSearchResult] = []
    seen_queries: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        result = _openalex_result_to_search_result(item, rank=len(results) + 1, matched_query=normalized_keyword)
        if result is None:
            continue
        key = result.query.lower()
        if key in seen_queries:
            continue
        seen_queries.add(key)
        results.append(result)
        if len(results) >= limit:
            break
    return results


def _normalized_title_key(title: str | None) -> str | None:
    if not title:
        return None
    key = re.sub(r"\W+", " ", title.casefold()).strip()
    return key or None


def dedupe_search_results(results: list[PaperSearchResult], *, limit: int) -> list[PaperSearchResult]:
    deduped: list[PaperSearchResult] = []
    seen_dois: set[str] = set()
    seen_titles: set[str] = set()
    seen_queries: set[str] = set()
    for result in results:
        doi_key = result.doi.casefold() if result.doi else None
        title_key = _normalized_title_key(result.title)
        query_key = result.query.casefold()
        if doi_key and doi_key in seen_dois:
            continue
        if title_key and title_key in seen_titles:
            continue
        if query_key in seen_queries:
            continue
        if doi_key:
            seen_dois.add(doi_key)
        if title_key:
            seen_titles.add(title_key)
        seen_queries.add(query_key)
        deduped.append(
            PaperSearchResult(
                query=result.query,
                doi=result.doi,
                title=result.title,
                source=result.source,
                rank=len(deduped) + 1,
                published=result.published,
                journal_title=result.journal_title,
                publisher=result.publisher,
                landing_page_url=result.landing_page_url,
                abstract=result.abstract,
                year=result.year,
                open_access=result.open_access,
                matched_query=result.matched_query,
            )
        )
        if len(deduped) >= limit:
            break
    return deduped


def search_papers(
    keyword: str,
    *,
    source: SearchSource,
    limit: int,
    transport: HttpTransport,
    env: Mapping[str, str],
    crossref_filter: str | None = None,
    openalex_filter: str | None = None,
) -> list[PaperSearchResult]:
    if source == "crossref":
        return search_crossref_keyword(
            keyword,
            limit=limit,
            transport=transport,
            env=env,
            filter_=crossref_filter,
        )
    if source == "openalex":
        return search_openalex_keyword(
            keyword,
            limit=limit,
            transport=transport,
            env=env,
            filter_=openalex_filter,
        )
    if source != "all":
        raise ValueError(f"unsupported search source: {source}")
    # Ask each source for enough candidates so dedupe can still return up to
    # the requested final limit when the indexes overlap heavily.
    per_source_limit = max(limit, min(limit * 2, 100))
    combined = [
        *search_openalex_keyword(
            keyword,
            limit=per_source_limit,
            transport=transport,
            env=env,
            filter_=openalex_filter,
        ),
        *search_crossref_keyword(
            keyword,
            limit=per_source_limit,
            transport=transport,
            env=env,
            filter_=crossref_filter,
        ),
    ]
    return dedupe_search_results(combined, limit=limit)


def write_search_results_jsonl(results: list[PaperSearchResult], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for result in results:
            handle.write(json.dumps(result.to_dict(), ensure_ascii=False) + "\n")
    return path


def build_crossref_search_url(keyword: str, *, limit: int, filter_: str | None = None) -> str:
    params: dict[str, str] = {
        "query": keyword,
        "rows": str(limit),
        "sort": "relevance",
        "order": "desc",
    }
    if filter_ and filter_.strip():
        params["filter"] = filter_.strip()
    return "https://api.crossref.org/works?" + urllib.parse.urlencode(params)


def build_openalex_search_url(keyword: str, *, limit: int, filter_: str | None = None) -> str:
    params = {
        "search": keyword,
        "per-page": str(limit),
    }
    if filter_ and filter_.strip():
        params["filter"] = filter_.strip()
    return "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
