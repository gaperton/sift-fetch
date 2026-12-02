import pytest

from sift_fetch import pdf


def test_base64_markdown_image_is_removed():
    md = "before\n\n![figure](data:image/jpeg;base64,AAAA/BBB+CCC==)\n\nafter"
    assert pdf.strip_base64_images(md) == "before\n\nafter"


def test_base64_html_image_is_removed():
    md = 'before <img src="data:image/png;base64,AAAA" alt="x"> after'
    out = pdf.strip_base64_images(md)
    assert "data:image" not in out and "<img" not in out
    assert out.startswith("before") and out.endswith("after")


def test_raw_data_uri_is_removed():
    out = pdf.strip_base64_images("a data:image/png;base64,AAAA b")
    assert "data:image" not in out
    assert out.startswith("a") and out.endswith("b")


def test_normal_markdown_image_is_kept():
    md = "![figure](https://example.com/a.png)"
    assert pdf.strip_base64_images(md) == md


def test_mathy_text_is_detected():
    md = "PE(pos, 2i) = sin(pos / 10000^(2i/d_model))\n" * 3
    assert pdf._looks_mathy(md)


def test_prose_is_not_mathy():
    md = "The quick brown fox jumps over the lazy dog. " * 20
    assert not pdf._looks_mathy(md)


def test_inspector_engine_does_not_run_mineru(monkeypatch):
    monkeypatch.setattr(pdf, "HAS_INSPECTOR", True)
    monkeypatch.setattr(pdf, "HAS_MINERU", True)
    monkeypatch.setattr(pdf, "PDF_ENGINE", "inspector")
    monkeypatch.setattr(pdf, "_inspector_extract", lambda data, ocr=False: ("plain text", {"pages_with_tables": [1]}))
    monkeypatch.setattr(pdf, "_mineru_extract", lambda data: pytest.fail("MinerU must not run"))

    md, method, meta = pdf.extract_pdf(b"%PDF-1.7")

    assert md == "plain text"
    assert method == "pdf-inspector"
    assert meta["pages_with_tables"] == [1]


def test_auto_runs_mineru_for_a_broken_table(monkeypatch):
    monkeypatch.setattr(pdf, "HAS_INSPECTOR", True)
    monkeypatch.setattr(pdf, "HAS_MINERU", True)
    monkeypatch.setattr(pdf, "PDF_ENGINE", "auto")
    monkeypatch.setattr(pdf, "_inspector_extract",
                        lambda data, ocr=False: ("| a | b |\n| --- | --- |\n| x^2 | 1 |", {"pages_with_tables": [2]}))
    monkeypatch.setattr(pdf, "_mineru_extract", lambda data: ("| a | b |\n| --- | --- |\n| 1 | 2 |", {"pdf_engine": "mineru"}))

    md, method, meta = pdf.extract_pdf(b"%PDF-1.7")

    assert method == "mineru"
    assert "| a | b |" in md
    assert meta["pdf_first_stage"] == "pdf-inspector"
    assert meta["formulas"] == 0


def test_rowspan_like_empty_cell_needs_mineru():
    md = "| stage | item |\n| --- | --- |\n| one | a |\n|  | b |"
    assert pdf._tables_need_mineru(md)


def test_merged_year_cells_need_mineru():
    md = "| year | rate |\n| --- | --- |\n| 4 5 6 | 7.4% |"
    assert pdf._tables_need_mineru(md)


def test_large_pdf_stays_on_inspector(monkeypatch):
    monkeypatch.setattr(pdf, "HAS_INSPECTOR", True)
    monkeypatch.setattr(pdf, "HAS_MINERU", True)
    monkeypatch.setattr(pdf, "PDF_ENGINE", "auto")
    monkeypatch.setattr(pdf, "PDF_MINERU_MAX_PAGES", 50)
    monkeypatch.setattr(pdf, "_inspector_extract",
                        lambda data, ocr=False: ("x^2", {"page_count": 100, "pages_with_tables": [2]}))
    monkeypatch.setattr(pdf, "_mineru_extract", lambda data: pytest.fail("MinerU must not run"))

    md, method, meta = pdf.extract_pdf(b"%PDF-1.7")

    assert md == "x^2"
    assert method == "pdf-inspector"
    assert meta["mineru_skipped"] == "too_large"


def test_forced_mineru_ignores_page_cap(monkeypatch):
    monkeypatch.setattr(pdf, "HAS_INSPECTOR", True)
    monkeypatch.setattr(pdf, "HAS_MINERU", True)
    monkeypatch.setattr(pdf, "PDF_ENGINE", "mineru")
    monkeypatch.setattr(pdf, "PDF_MINERU_MAX_PAGES", 50)
    monkeypatch.setattr(pdf, "_inspector_extract",
                        lambda data, ocr=False: ("x^2", {"page_count": 100, "pages_with_tables": [2]}))
    monkeypatch.setattr(pdf, "_mineru_extract", lambda data: ("| a | b |", {"pdf_engine": "mineru"}))

    md, method, meta = pdf.extract_pdf(b"%PDF-1.7")

    assert method == "mineru"
    assert md == "| a | b |"


def test_plain_table_stays_in_inspector(monkeypatch):
    monkeypatch.setattr(pdf, "HAS_INSPECTOR", True)
    monkeypatch.setattr(pdf, "HAS_MINERU", True)
    monkeypatch.setattr(pdf, "PDF_ENGINE", "auto")
    monkeypatch.setattr(pdf, "_inspector_extract",
                        lambda data, ocr=False: ("| a | b |\n| --- | --- |\n| 1 | 2 |", {"pages_with_tables": [2]}))
    monkeypatch.setattr(pdf, "_mineru_extract", lambda data: pytest.fail("MinerU must not run"))

    md, method, meta = pdf.extract_pdf(b"%PDF-1.7")

    assert method == "pdf-inspector"
    assert md.startswith("| a | b |")


def test_auto_keeps_inspector_for_plain_text(monkeypatch):
    monkeypatch.setattr(pdf, "HAS_INSPECTOR", True)
    monkeypatch.setattr(pdf, "HAS_MINERU", True)
    monkeypatch.setattr(pdf, "PDF_ENGINE", "auto")
    monkeypatch.setattr(pdf, "_inspector_extract", lambda data, ocr=False: ("plain prose", {}))
    monkeypatch.setattr(pdf, "_mineru_extract", lambda data: pytest.fail("MinerU must not run"))

    md, method, meta = pdf.extract_pdf(b"%PDF-1.7")

    assert md == "plain prose"
    assert method == "pdf-inspector"


def test_mineru_failure_falls_back_to_inspector(monkeypatch):
    monkeypatch.setattr(pdf, "HAS_INSPECTOR", True)
    monkeypatch.setattr(pdf, "HAS_MINERU", True)
    monkeypatch.setattr(pdf, "PDF_ENGINE", "mineru")
    monkeypatch.setattr(pdf, "_inspector_extract", lambda data, ocr=False: ("fallback", {}))
    monkeypatch.setattr(pdf, "_mineru_extract", lambda data: (_ for _ in ()).throw(RuntimeError("boom")))

    md, method, meta = pdf.extract_pdf(b"%PDF-1.7")

    assert md == "fallback"
    assert method == "pdf-inspector"


def test_plugin_auto_on_gpu_installs_mineru():
    from hermes_plugin.sidecar import APPLE_SILICON, Settings

    settings = Settings(gpu=True, front_page_model="orange-small", pdf_engine="auto", idle_minutes=30)

    assert settings.mineru()
    assert settings.server_env()["PDF_ENGINE"] == "auto"
    assert settings.server_env()["PDF_MINERU_TIER"] == ("standard" if APPLE_SILICON else "basic")
    assert settings.server_env()["PDF_MINERU_VLM"] == ("mlx" if APPLE_SILICON else "auto")


def test_plugin_cpu_auto_keeps_the_small_install():
    from hermes_plugin.sidecar import Settings

    settings = Settings(gpu=False, front_page_model="orange-small", pdf_engine="auto", idle_minutes=30)

    assert not settings.mineru()
    assert settings.server_env()["PDF_ENGINE"] == "inspector"
