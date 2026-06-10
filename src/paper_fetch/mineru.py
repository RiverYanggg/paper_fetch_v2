"""MinerU API integration for PDF fallback image extraction."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import time
from typing import Any, Mapping
import urllib.parse
import zipfile

import urllib3

from .artifacts import ArtifactStore
from .config import env_flag_enabled, parse_positive_int_env
from .models import Asset, FetchEnvelope, RenderOptions
from .tracing import download_marker
from .utils import extend_unique, normalize_text, sanitize_filename

PAPER_FETCH_PDF_PARSER_ENV_VAR = "PAPER_FETCH_PDF_PARSER"
PAPER_FETCH_ENABLE_MINERU_ENV_VAR = "PAPER_FETCH_ENABLE_MINERU"
MINERU_TOKEN_ENV_VAR = "MINERU_API_TOKEN"
MINERU_LEGACY_TOKEN_ENV_VAR = "MINERU_TOKEN"
MINERU_ACCESS_KEY_ID_ENV_VAR = "MINERU_ACCESS_KEY_ID"
MINERU_SECRET_ACCESS_KEY_ENV_VAR = "MINERU_SECRET_ACCESS_KEY"
MINERU_BASE_URL_ENV_VAR = "MINERU_API_BASE_URL"
MINERU_UPLOAD_PATH_ENV_VAR = "MINERU_API_UPLOAD_PATH"
MINERU_RESULT_PATH_ENV_VAR = "MINERU_API_RESULT_PATH"
MINERU_TIMEOUT_ENV_VAR = "MINERU_API_TIMEOUT_SECONDS"
MINERU_POLL_INTERVAL_ENV_VAR = "MINERU_API_POLL_INTERVAL_SECONDS"
MINERU_MAX_POLL_ENV_VAR = "MINERU_API_MAX_POLL_SECONDS"
MINERU_ENABLE_FORMULA_ENV_VAR = "MINERU_ENABLE_FORMULA"
MINERU_ENABLE_TABLE_ENV_VAR = "MINERU_ENABLE_TABLE"
MINERU_IS_OCR_ENV_VAR = "MINERU_IS_OCR"
MINERU_LANGUAGE_ENV_VAR = "MINERU_LANGUAGE"
MINERU_PARSE_METHOD_ENV_VAR = "MINERU_PARSE_METHOD"

DEFAULT_MINERU_BASE_URL = "https://mineru.net"
DEFAULT_MINERU_UPLOAD_PATH = "/api/v4/file-urls/batch"
DEFAULT_MINERU_RESULT_PATH = "/api/v4/extract-results/batch/{batch_id}"
DEFAULT_MINERU_TIMEOUT_SECONDS = 90
DEFAULT_MINERU_POLL_INTERVAL_SECONDS = 5
DEFAULT_MINERU_MAX_POLL_SECONDS = 600

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


@dataclass(frozen=True)
class MinerUConfig:
    token: str
    base_url: str = DEFAULT_MINERU_BASE_URL
    upload_path: str = DEFAULT_MINERU_UPLOAD_PATH
    result_path: str = DEFAULT_MINERU_RESULT_PATH
    timeout_seconds: int = DEFAULT_MINERU_TIMEOUT_SECONDS
    poll_interval_seconds: int = DEFAULT_MINERU_POLL_INTERVAL_SECONDS
    max_poll_seconds: int = DEFAULT_MINERU_MAX_POLL_SECONDS
    enable_formula: bool = True
    enable_table: bool = True
    is_ocr: bool = True
    language: str = "auto"
    parse_method: str | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "MinerUConfig":
        token = _mineru_token(env)
        if not token:
            if normalize_text(env.get(MINERU_ACCESS_KEY_ID_ENV_VAR)) or normalize_text(
                env.get(MINERU_SECRET_ACCESS_KEY_ENV_VAR)
            ):
                raise MinerUError(
                    "missing_token",
                    (
                        f"{MINERU_TOKEN_ENV_VAR} is required. MinerU Access Key ID / Secret Access Key "
                        "are not accepted by the extract API Authorization header; create an API Token "
                        "in the MinerU API management page and set MINERU_API_TOKEN."
                    ),
                )
            raise MinerUError("missing_token", f"{MINERU_TOKEN_ENV_VAR} is required when MinerU parsing is enabled.")
        return cls(
            token=token,
            base_url=normalize_text(env.get(MINERU_BASE_URL_ENV_VAR)) or DEFAULT_MINERU_BASE_URL,
            upload_path=normalize_text(env.get(MINERU_UPLOAD_PATH_ENV_VAR)) or DEFAULT_MINERU_UPLOAD_PATH,
            result_path=normalize_text(env.get(MINERU_RESULT_PATH_ENV_VAR)) or DEFAULT_MINERU_RESULT_PATH,
            timeout_seconds=parse_positive_int_env(
                env,
                MINERU_TIMEOUT_ENV_VAR,
                default=DEFAULT_MINERU_TIMEOUT_SECONDS,
            ),
            poll_interval_seconds=parse_positive_int_env(
                env,
                MINERU_POLL_INTERVAL_ENV_VAR,
                default=DEFAULT_MINERU_POLL_INTERVAL_SECONDS,
            ),
            max_poll_seconds=parse_positive_int_env(
                env,
                MINERU_MAX_POLL_ENV_VAR,
                default=DEFAULT_MINERU_MAX_POLL_SECONDS,
            ),
            enable_formula=_env_bool(env, MINERU_ENABLE_FORMULA_ENV_VAR, default=True),
            enable_table=_env_bool(env, MINERU_ENABLE_TABLE_ENV_VAR, default=True),
            is_ocr=_env_bool(env, MINERU_IS_OCR_ENV_VAR, default=True),
            language=normalize_text(env.get(MINERU_LANGUAGE_ENV_VAR)) or "auto",
            parse_method=normalize_text(env.get(MINERU_PARSE_METHOD_ENV_VAR)) or None,
        )


@dataclass(frozen=True)
class MinerUParseResult:
    batch_id: str
    data_id: str
    output_dir: Path
    zip_path: Path
    extracted_dir: Path
    markdown_path: Path | None
    image_paths: tuple[Path, ...]


class MinerUError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class MinerUClient:
    def __init__(
        self,
        config: MinerUConfig,
        *,
        http: urllib3.PoolManager | None = None,
    ) -> None:
        self.config = config
        self._http = http or urllib3.PoolManager(num_pools=4, maxsize=2, block=True)

    def parse_pdf(self, pdf_path: Path, *, output_dir: Path) -> MinerUParseResult:
        if not pdf_path.exists():
            raise MinerUError("missing_pdf", f"PDF file does not exist: {pdf_path}")
        data_id = sanitize_filename(pdf_path.parent.name or pdf_path.stem or "paper")
        response = self._create_upload_task(pdf_path, data_id=data_id)
        batch_id = _extract_batch_id(response)
        upload_url = _extract_upload_url(response)
        if not batch_id or not upload_url:
            raise MinerUError("bad_upload_response", "MinerU upload response did not include batch_id and upload URL.")

        self._upload_pdf(upload_url, pdf_path)
        full_zip_url = self._poll_full_zip_url(batch_id, data_id=data_id)
        zip_body = self._download_bytes(full_zip_url)

        target_dir = output_dir / "mineru" / data_id
        store = ArtifactStore.from_download_dir(output_dir)
        zip_path = store.write_bytes_file(target_dir / "mineru-result.zip", zip_body)
        extracted_dir = _extract_zip(zip_path, target_dir / "extracted")
        markdown_path = _select_markdown_file(extracted_dir)
        image_paths = tuple(_find_image_paths(extracted_dir))
        return MinerUParseResult(
            batch_id=batch_id,
            data_id=data_id,
            output_dir=target_dir,
            zip_path=zip_path,
            extracted_dir=extracted_dir,
            markdown_path=markdown_path,
            image_paths=image_paths,
        )

    def _create_upload_task(self, pdf_path: Path, *, data_id: str) -> Mapping[str, Any]:
        file_payload: dict[str, Any] = {
            "name": pdf_path.name,
            "is_ocr": self.config.is_ocr,
            "data_id": data_id,
        }
        payload: dict[str, Any] = {
            "files": [file_payload],
            "enable_formula": self.config.enable_formula,
            "enable_table": self.config.enable_table,
            "language": self.config.language,
        }
        if self.config.parse_method:
            payload["parse_method"] = self.config.parse_method
        return self._request_json(
            "POST",
            _join_url(self.config.base_url, self.config.upload_path),
            payload=payload,
            headers=self._auth_headers({"Content-Type": "application/json"}),
        )

    def _upload_pdf(self, upload_url: str, pdf_path: Path) -> None:
        response = self._http.request(
            "PUT",
            upload_url,
            body=pdf_path.read_bytes(),
            headers={},
            timeout=urllib3.Timeout(connect=self.config.timeout_seconds, read=self.config.timeout_seconds),
            retries=False,
        )
        try:
            if int(response.status) >= 400:
                raise MinerUError("upload_failed", f"MinerU signed upload failed with HTTP {response.status}.")
        finally:
            response.release_conn()

    def _poll_full_zip_url(self, batch_id: str, *, data_id: str) -> str:
        deadline = time.monotonic() + self.config.max_poll_seconds
        result_url = _join_url(
            self.config.base_url,
            self.config.result_path.format(batch_id=urllib.parse.quote(batch_id, safe="")),
        )
        last_state = ""
        while True:
            payload = self._request_json("GET", result_url, headers=self._auth_headers({}))
            full_zip_url = _extract_full_zip_url(payload, data_id=data_id)
            if full_zip_url:
                return full_zip_url
            failure = _extract_failure_message(payload, data_id=data_id)
            if failure:
                raise MinerUError("parse_failed", failure)
            state = _extract_state(payload, data_id=data_id)
            last_state = state or last_state
            if time.monotonic() >= deadline:
                raise MinerUError("parse_timeout", f"MinerU parsing timed out; last state: {last_state or 'unknown'}.")
            time.sleep(self.config.poll_interval_seconds)

    def _download_bytes(self, url: str) -> bytes:
        response = self._http.request(
            "GET",
            url,
            timeout=urllib3.Timeout(connect=self.config.timeout_seconds, read=self.config.timeout_seconds),
            preload_content=False,
            retries=False,
        )
        try:
            if int(response.status) >= 400:
                raise MinerUError("download_failed", f"MinerU result download failed with HTTP {response.status}.")
            return bytes(response.data or b"")
        finally:
            response.release_conn()

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        payload: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Mapping[str, Any]:
        body = json.dumps(dict(payload), ensure_ascii=False).encode("utf-8") if payload is not None else None
        response = self._http.request(
            method,
            url,
            body=body,
            headers=dict(headers or {}),
            timeout=urllib3.Timeout(connect=self.config.timeout_seconds, read=self.config.timeout_seconds),
            preload_content=False,
            retries=False,
        )
        try:
            raw_body = bytes(response.data or b"")
            if int(response.status) >= 400:
                raise MinerUError("http_error", f"MinerU API returned HTTP {response.status}.")
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise MinerUError("bad_json", "MinerU API returned a non-JSON response.") from exc
            if not isinstance(parsed, Mapping):
                raise MinerUError("bad_json", "MinerU API returned an unexpected JSON shape.")
            code = parsed.get("code")
            if code not in (None, 0, "0", "ok", "success"):
                message = normalize_text(parsed.get("msg") or parsed.get("message")) or f"MinerU API code: {code}"
                raise MinerUError("api_error", message)
            return parsed
        finally:
            response.release_conn()

    def _auth_headers(self, headers: Mapping[str, str]) -> dict[str, str]:
        result = dict(headers)
        result["Authorization"] = f"Bearer {self.config.token}"
        return result


def mineru_enabled(env: Mapping[str, str]) -> bool:
    parser = normalize_text(env.get(PAPER_FETCH_PDF_PARSER_ENV_VAR)).lower()
    if parser in {"mineru", "mineru_api", "auto"}:
        return True
    return env_flag_enabled(env, PAPER_FETCH_ENABLE_MINERU_ENV_VAR)


def enhance_pdf_fallback_with_mineru(
    envelope: FetchEnvelope,
    *,
    output_dir: Path,
    render: RenderOptions,
    env: Mapping[str, str],
    client: MinerUClient | None = None,
) -> MinerUParseResult | None:
    if not mineru_enabled(env) or envelope.article is None:
        return None
    if not _is_pdf_fallback_source(envelope.source):
        return None
    pdf_path = _find_pdf_fallback_source(output_dir)
    if pdf_path is None:
        _record_mineru_warning(envelope, "MinerU was enabled, but no PDF fallback file was found to parse.")
        return None

    try:
        active_client = client or MinerUClient(MinerUConfig.from_env(env))
        result = active_client.parse_pdf(pdf_path, output_dir=output_dir)
    except MinerUError as exc:
        _record_mineru_warning(envelope, f"MinerU PDF parsing failed: {exc.message}")
        envelope.article.quality.asset_failures.append(
            {"kind": "mineru_pdf_parse", "reason": exc.code, "url": str(pdf_path)}
        )
        return None

    assets = _assets_from_mineru_result(result)
    existing_paths = {normalize_text(asset.path) for asset in envelope.article.assets}
    for asset in assets:
        if normalize_text(asset.path) not in existing_paths:
            envelope.article.assets.append(asset)
            existing_paths.add(normalize_text(asset.path))

    image_count = len(result.image_paths)
    envelope.article.quality.body_metrics.figure_count = max(
        envelope.article.quality.body_metrics.figure_count,
        image_count,
    )
    message = f"MinerU parsed PDF fallback and extracted {image_count} image(s) to {result.output_dir}."
    _record_mineru_warning(envelope, message)
    extend_unique(envelope.source_trail, [download_marker("mineru", "saved")])
    extend_unique(envelope.quality.source_trail, [download_marker("mineru", "saved")])
    extend_unique(envelope.article.quality.source_trail, [download_marker("mineru", "saved")])
    envelope.markdown = envelope.article.to_ai_markdown(
        include_refs=render.include_refs,
        asset_profile=render.asset_profile or "body",
        max_tokens=render.max_tokens,
    )
    return result


def _mineru_token(env: Mapping[str, str]) -> str:
    return normalize_text(env.get(MINERU_TOKEN_ENV_VAR)) or normalize_text(env.get(MINERU_LEGACY_TOKEN_ENV_VAR))


def _env_bool(env: Mapping[str, str], name: str, *, default: bool) -> bool:
    value = normalize_text(env.get(name)).lower()
    if not value:
        return default
    return value in {"1", "true", "yes", "on"}


def _join_url(base_url: str, path: str) -> str:
    if path.startswith(("http://", "https://")):
        return path
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"


def _extract_data(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    data = payload.get("data")
    return data if isinstance(data, Mapping) else payload


def _extract_batch_id(payload: Mapping[str, Any]) -> str | None:
    data = _extract_data(payload)
    for key in ("batch_id", "batchId"):
        value = normalize_text(data.get(key))
        if value:
            return value
    return None


def _extract_upload_url(payload: Mapping[str, Any]) -> str | None:
    data = _extract_data(payload)
    candidates = data.get("file_urls") or data.get("fileUrls") or data.get("upload_urls") or data.get("uploadUrls")
    if isinstance(candidates, list) and candidates:
        first = candidates[0]
        if isinstance(first, str):
            return normalize_text(first) or None
        if isinstance(first, Mapping):
            for key in ("url", "upload_url", "uploadUrl", "file_url", "fileUrl"):
                value = normalize_text(first.get(key))
                if value:
                    return value
    for key in ("upload_url", "uploadUrl", "file_url", "fileUrl"):
        value = normalize_text(data.get(key))
        if value:
            return value
    return None


def _extract_result_items(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    data = _extract_data(payload)
    for key in ("extract_result", "extract_results", "results", "files"):
        value = data.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, Mapping)]
    return [data]


def _matching_result_item(payload: Mapping[str, Any], *, data_id: str) -> Mapping[str, Any]:
    items = _extract_result_items(payload)
    for item in items:
        if normalize_text(item.get("data_id") or item.get("dataId")) == data_id:
            return item
    return items[0] if items else {}


def _extract_full_zip_url(payload: Mapping[str, Any], *, data_id: str) -> str | None:
    item = _matching_result_item(payload, data_id=data_id)
    for key in ("full_zip_url", "fullZipUrl", "zip_url", "zipUrl"):
        value = normalize_text(item.get(key))
        if value:
            return value
    return None


def _extract_failure_message(payload: Mapping[str, Any], *, data_id: str) -> str | None:
    item = _matching_result_item(payload, data_id=data_id)
    state = normalize_text(item.get("state") or item.get("status")).lower()
    if state in {"failed", "fail", "error"}:
        return normalize_text(item.get("err_msg") or item.get("error") or item.get("message")) or "MinerU parsing failed."
    return None


def _extract_state(payload: Mapping[str, Any], *, data_id: str) -> str | None:
    item = _matching_result_item(payload, data_id=data_id)
    return normalize_text(item.get("state") or item.get("status")) or None


def _extract_zip(zip_path: Path, target_dir: Path) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.infolist():
            member_path = Path(member.filename)
            if member_path.is_absolute() or ".." in member_path.parts:
                continue
            archive.extract(member, target_dir)
    return target_dir


def _select_markdown_file(root: Path) -> Path | None:
    candidates = [path for path in root.rglob("*.md") if path.is_file()]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_size)


def _find_image_paths(root: Path) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in _IMAGE_SUFFIXES
    )


def _is_pdf_fallback_source(source: str | None) -> bool:
    normalized = normalize_text(source).lower()
    return normalized.endswith("_pdf") or normalized == "arxiv_pdf"


def _find_pdf_fallback_source(output_dir: Path) -> Path | None:
    downloaded = sorted(output_dir.rglob("downloaded.pdf"), key=lambda path: len(path.parts))
    if downloaded:
        return downloaded[0]
    candidates = sorted(
        path
        for path in output_dir.rglob("*.pdf")
        if "mineru" not in {part.lower() for part in path.parts}
    )
    return candidates[0] if candidates else None


def _assets_from_mineru_result(result: MinerUParseResult) -> list[Asset]:
    assets: list[Asset] = []
    for index, path in enumerate(result.image_paths, start=1):
        assets.append(
            Asset(
                kind="figure",
                heading=f"MinerU Figure {index}",
                path=str(path),
                source_path=str(path.relative_to(result.extracted_dir)),
                source_url=str(result.zip_path),
                content_type=_content_type_for_image(path),
                downloaded_bytes=path.stat().st_size,
                render_state="downloaded",
                download_tier="mineru_pdf",
            )
        )
    return assets


def _content_type_for_image(path: Path) -> str | None:
    suffix = path.suffix.lower()
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
    }.get(suffix)


def _record_mineru_warning(envelope: FetchEnvelope, message: str) -> None:
    extend_unique(envelope.warnings, [message])
    extend_unique(envelope.quality.warnings, [message])
    if envelope.article is not None:
        extend_unique(envelope.article.quality.warnings, [message])


__all__ = [
    "MinerUClient",
    "MinerUConfig",
    "MinerUError",
    "MinerUParseResult",
    "enhance_pdf_fallback_with_mineru",
    "mineru_enabled",
]
