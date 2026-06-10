from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from paper_fetch.mineru import MinerUParseResult, enhance_pdf_fallback_with_mineru, mineru_enabled
from paper_fetch.models import FetchEnvelope, RenderOptions

from ._paper_fetch_support import build_envelope, sample_article


class _FakeMinerUClient:
    def parse_pdf(self, pdf_path: Path, *, output_dir: Path) -> MinerUParseResult:
        self.pdf_path = pdf_path
        target_dir = output_dir / "mineru" / "fake-paper"
        extracted_dir = target_dir / "extracted"
        image_dir = extracted_dir / "images"
        image_dir.mkdir(parents=True)
        image_path = image_dir / "figure-1.png"
        image_path.write_bytes(b"png")
        markdown_path = extracted_dir / "paper.md"
        markdown_path.write_text("# Parsed\n", encoding="utf-8")
        zip_path = target_dir / "mineru-result.zip"
        zip_path.write_bytes(b"zip")
        return MinerUParseResult(
            batch_id="batch-1",
            data_id="fake-paper",
            output_dir=target_dir,
            zip_path=zip_path,
            extracted_dir=extracted_dir,
            markdown_path=markdown_path,
            image_paths=(image_path,),
        )


class MinerUTests(unittest.TestCase):
    def test_mineru_enabled_accepts_parser_or_flag(self) -> None:
        self.assertTrue(mineru_enabled({"PAPER_FETCH_PDF_PARSER": "mineru"}))
        self.assertTrue(mineru_enabled({"PAPER_FETCH_PDF_PARSER": "auto"}))
        self.assertTrue(mineru_enabled({"PAPER_FETCH_ENABLE_MINERU": "true"}))
        self.assertFalse(mineru_enabled({"PAPER_FETCH_PDF_PARSER": "pymupdf"}))

    def test_enhance_pdf_fallback_adds_mineru_images_to_envelope(self) -> None:
        article = sample_article()
        article.source = "arxiv_pdf"
        envelope: FetchEnvelope = build_envelope(article)
        envelope.source = "arxiv_pdf"
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            pdf_dir = output_dir / "arxiv_pdf_fallback"
            pdf_dir.mkdir(parents=True)
            pdf_path = pdf_dir / "downloaded.pdf"
            pdf_path.write_bytes(b"%PDF-1.7\n")

            client = _FakeMinerUClient()
            result = enhance_pdf_fallback_with_mineru(
                envelope,
                output_dir=output_dir,
                render=RenderOptions(asset_profile="body", max_tokens="full_text"),
                env={"PAPER_FETCH_PDF_PARSER": "mineru", "MINERU_API_TOKEN": "test-token"},
                client=client,
            )

        self.assertIsNotNone(result)
        self.assertEqual(client.pdf_path, pdf_path)
        self.assertEqual(len(envelope.article.assets), 1)
        self.assertEqual(envelope.article.assets[0].download_tier, "mineru_pdf")
        self.assertIn("MinerU parsed PDF fallback", "\n".join(envelope.warnings))
        self.assertIn("figure-1.png", envelope.markdown or "")

    def test_enhance_skips_non_pdf_source(self) -> None:
        envelope = build_envelope(sample_article())
        with tempfile.TemporaryDirectory() as tmpdir:
            result = enhance_pdf_fallback_with_mineru(
                envelope,
                output_dir=Path(tmpdir),
                render=RenderOptions(),
                env={"PAPER_FETCH_PDF_PARSER": "mineru", "MINERU_API_TOKEN": "test-token"},
                client=_FakeMinerUClient(),
            )

        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
