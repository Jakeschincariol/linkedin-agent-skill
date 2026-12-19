import os

from docx import Document
from docx.shared import Inches, Pt

from app import config
from app.resume_service import (
    classify_role,
    generate_tailoring,
    inspect_docx,
    keyword_report,
    _validate_llm_edits,
    _validate_skill_order,
)
from app.schemas import NormalizedJob


def _sample_resume(path):
    document = Document()
    document.sections[0].top_margin = Inches(0.6)
    title = document.add_paragraph()
    run = title.add_run("Alex Candidate")
    run.font.name = "Arial"
    run.font.size = Pt(14)
    document.add_heading("Experience", level=1)
    bullet = document.add_paragraph(style="List Bullet")
    run = bullet.add_run("Built Python services that processed 25,000 records weekly.")
    run.font.name = "Calibri"
    run.font.size = Pt(11)
    document.add_heading("Skills", level=1)
    document.add_paragraph("Python, SQL, Docker")
    document.save(path)


def test_inspection_reports_fonts_margins_and_section_order(tmp_path):
    resume = tmp_path / "base.docx"
    _sample_resume(resume)

    inspection = inspect_docx(resume)

    assert inspection["font_names"] == ["Arial", "Calibri"]
    assert 14.0 in inspection["font_sizes_pt"]
    assert 11.0 in inspection["font_sizes_pt"]
    assert inspection["sections"][0]["top_inches"] == 0.6
    assert inspection["section_order"] == ["Experience", "Skills"]


def test_role_classification_and_gap_report_are_local_and_explicit():
    assert classify_role("Data Center Technician II") == "Data Center Technician"
    assert classify_role("Account Executive") is None

    report = keyword_report(
        "Build machine learning systems with Python, PyTorch, and Kubernetes.",
        "Python and PyTorch experience.",
    )
    assert "python" in report["matched"]
    assert "pytorch" in report["matched"]
    assert "kubernetes" in report["gaps"]
    assert "machine learning" in report["gaps"]
    assert report["score"] < 100
    assert "not added" in report["notice"]


def test_llm_classification_fallback_accepts_only_configured_role(monkeypatch):
    import app.resume_service as service

    monkeypatch.setattr(config, "LLM_PROVIDER", "openai")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(
        service,
        "_llm_request",
        lambda prompt, instruction: ({"role": "Data Scientist"}, "openai", "test", 4, 2),
    )
    monkeypatch.setattr(service, "_record_llm_call", lambda *args: None)

    assert classify_role("Research Associate") == "Data Scientist"


def test_llm_edits_reject_new_numeric_claims():
    inspection = {
        "lines": [{"line_id": "line-0", "text": "Processed 25,000 records weekly."}]
    }

    try:
        _validate_llm_edits(
            {"edits": [{"source_line_id": "line-0", "new_text": "Processed 50,000 records weekly."}]},
            inspection,
        )
    except ValueError as error:
        assert "numeric claim" in str(error)
    else:
        raise AssertionError("an unsupported numeric claim must be rejected")


def test_skill_order_only_reorders_existing_skills_section_lines():
    inspection = {
        "lines": [
            {"line_id": "line-0", "text": "Technical Skills", "is_heading": True},
            {"line_id": "line-1", "text": "Python", "is_heading": False},
            {"line_id": "line-2", "text": "SQL", "is_heading": False},
            {"line_id": "line-3", "text": "Experience", "is_heading": True},
        ]
    }
    assert _validate_skill_order({"skills_order": ["line-2", "line-1"]}, inspection) == ["line-2", "line-1"]
    try:
        _validate_skill_order({"skills_order": ["line-2", "new-skill"]}, inspection)
    except ValueError as error:
        assert "existing skills-section" in str(error)
    else:
        raise AssertionError("new skill lines must not be added")


def test_llm_tailoring_reorders_existing_skills_and_logs_metadata_only(tmp_path, monkeypatch):
    import app.resume_service as service

    source = tmp_path / "skills.docx"
    document = Document()
    document.add_heading("Technical Skills", level=1)
    document.add_paragraph("Python")
    document.add_paragraph("SQL")
    document.add_heading("Experience", level=1)
    document.add_paragraph("Processed 25,000 records weekly.")
    document.save(source)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "data" / "resumes")
    monkeypatch.setattr(config, "GENERATED_DIR", tmp_path / "data" / "generated")
    monkeypatch.setattr(config, "LLM_PROVIDER", "openai")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "not-a-real-secret")
    monkeypatch.setattr(config, "LLM_MODEL", "test-model")
    logged = []
    monkeypatch.setattr(service, "_record_llm_call", lambda *metadata: logged.append(metadata))
    monkeypatch.setattr(
        service,
        "_llm_request",
        lambda prompt: (
            {"edits": [], "skills_order": ["line-2", "line-1"]},
            "openai",
            "test-model",
            12,
            3,
        ),
    )
    job = NormalizedJob(
        source="sample", source_job_id="job-llm", title="Data Scientist", company="Example",
        location="United States", country="US", apply_url="https://example.com/apply",
        description="Python and SQL.", dedupe_hash="2" * 64,
    )

    result = generate_tailoring(job, source)
    lines = [line["text"] for line in inspect_docx(result["docx_path"])["lines"]]

    assert lines.index("SQL") < lines.index("Python")
    assert result["edit_log"][0]["action"] == "reorder_skills"
    assert logged == [("openai", "test-model", 12, 3)]


def test_generation_preserves_source_fonts_and_creates_pdf(tmp_path, monkeypatch):
    source = tmp_path / "source.docx"
    output = tmp_path / "generated"
    _sample_resume(source)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "data" / "resumes")
    monkeypatch.setattr(config, "GENERATED_DIR", output)
    monkeypatch.setattr(config, "LLM_PROVIDER", "")
    job = NormalizedJob(
        source="sample",
        source_job_id="job-1",
        title="Machine Learning Engineer",
        company="Example AI",
        location="United States",
        country="US",
        apply_url="https://example.com/apply",
        description="Python and PyTorch, plus Kubernetes.",
        dedupe_hash="1" * 64,
    )

    result = generate_tailoring(job, source)
    generated = inspect_docx(result["docx_path"])

    assert os.path.exists(result["docx_path"])
    assert os.path.exists(result["pdf_path"])
    assert "Arial" in generated["font_names"]
    assert "Calibri" in generated["font_names"]
    assert generated["font_sizes_pt"] == [11.0, 14.0]
    assert "kubernetes" in result["score_report"]["gaps"]
