import io
import pytest
from docx import Document
from fastapi.testclient import TestClient

from app import config, database, main
from app.schemas import NormalizedJob


@pytest.fixture
def client(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setattr(database, "DATABASE_PATH", data / "jobs.sqlite3")
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setattr(config, "UPLOAD_DIR", data / "resumes")
    monkeypatch.setattr(config, "GENERATED_DIR", data / "generated")
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "config")
    monkeypatch.setattr(config, "POLL_INTERVAL_MINUTES", 30)
    monkeypatch.setattr(config, "DAILY_APPLICATION_CAP", 15)
    monkeypatch.setattr(config, "LLM_PROVIDER", "")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(config, "GOOGLE_JOBS_API_KEY", "")
    monkeypatch.setattr(config, "ADZUNA_APP_ID", "")
    monkeypatch.setattr(config, "ADZUNA_APP_KEY", "")
    with TestClient(main.app) as test_client:
        yield test_client


def _upload_resume(client):
    document = Document()
    document.add_heading("Experience", level=1)
    document.add_paragraph("Built Python services for data processing.")
    buffer = io.BytesIO()
    document.save(buffer)
    return client.post(
        "/api/resumes",
        params={"name": "Base resume", "target_role": "Machine Learning Engineer"},
        files={"file": ("base.docx", buffer.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )


def test_seed_jobs_and_default_us_filter(client):
    assert len(client.get("/api/jobs").json()) >= 2
    domestic = NormalizedJob(
        source="test", source_job_id="us-1", title="ML Engineer", company="Acme",
        location="New York, NY", country="US", apply_url="https://example.com/us",
        description="Role", dedupe_hash="a" * 64,
    )
    foreign = NormalizedJob(
        source="test", source_job_id="ca-1", title="ML Engineer", company="Other",
        location="Toronto", country="Canada", apply_url="https://example.com/ca",
        description="Role", dedupe_hash="b" * 64,
    )
    added, skipped = main._apply_provider_records([("test", domestic.model_dump()), ("test", foreign.model_dump())])
    assert (added, skipped) == (1, 1)
    assert all(row["country"] in ("US", "") for row in client.get("/api/jobs").json())


def test_approval_and_manual_apply_gates(client):
    job = client.get("/api/jobs").json()[0]
    assert client.patch(f"/api/jobs/{job['id']}/status", json={"status": "applied"}).status_code == 400
    uploaded = _upload_resume(client)
    assert uploaded.status_code == 200
    staged = client.post(
        f"/api/jobs/{job['id']}/stage",
        json={"resume_id": uploaded.json()["id"]},
    )
    assert staged.status_code == 200
    assert staged.json()["score_report"]["gaps"]
    assert client.get(staged.json()["docx_url"]).status_code == 200
    assert client.get(staged.json()["pdf_url"]).status_code == 200
    details = client.get(f"/api/jobs/{job['id']}").json()
    assert details["tailoring"]["base_text"]
    assert details["tailoring"]["tailored_text"]
    assert client.post(f"/api/jobs/{job['id']}/approve", json={"approved": True}).json()["manual_only"]
    applied = client.patch(
        f"/api/jobs/{job['id']}/status",
        json={"status": "applied", "user_confirmed": True},
    )
    assert applied.status_code == 200
    assert applied.json()["status"] == "applied"


def test_daily_cap_and_review_edit_revoke_approval(client, monkeypatch):
    monkeypatch.setattr(config, "DAILY_APPLICATION_CAP", 1)
    jobs = client.get("/api/jobs").json()
    resume_id = _upload_resume(client).json()["id"]
    for job in jobs[:2]:
        assert client.post(f"/api/jobs/{job['id']}/stage", json={"resume_id": resume_id}).status_code == 200
        assert client.post(f"/api/jobs/{job['id']}/approve", json={"approved": True}).status_code == 200
    assert client.patch(
        f"/api/jobs/{jobs[0]['id']}/status",
        json={"status": "applied", "user_confirmed": True},
    ).status_code == 200
    assert client.patch(
        f"/api/jobs/{jobs[1]['id']}/status",
        json={"status": "applied", "user_confirmed": True},
    ).status_code == 429
    assert client.patch(f"/api/jobs/{jobs[0]['id']}/review", json={"cover_note": "Edited"}).status_code == 200
    assert client.get(f"/api/jobs/{jobs[0]['id']}").json()["review_approved"] is False
    too_long = client.patch(
        f"/api/jobs/{jobs[0]['id']}/review",
        json={"outreach_json": {"linkedin_note": "x" * 600}},
    )
    assert too_long.status_code == 400


def test_api_keys_are_never_returned(client):
    secret = "local-test-secret-value"
    response = client.patch("/api/settings", json={"openai_api_key": secret})
    assert response.status_code == 200
    assert secret not in response.text
    assert client.get("/api/settings").json()["openai_api_key_configured"] is True


def test_manual_recruiter_and_local_video_features(client):
    job = client.get("/api/jobs").json()[0]
    saved = client.patch(
        f"/api/jobs/{job['id']}/recruiter",
        json={"recruiter_name": "Recruiter Name", "recruiter_url": "https://www.linkedin.com/in/recruiter"},
    )
    assert saved.status_code == 200
    assert client.get(f"/api/jobs/{job['id']}").json()["recruiter_name"] == "Recruiter Name"

    video_bytes = b"test video bytes"
    uploaded = client.post(
        "/api/profile/video",
        files={"file": ("intro.mp4", video_bytes, "video/mp4")},
    )
    assert uploaded.status_code == 200
    assert client.get("/api/profile").json()["video_file_name"].endswith(".mp4")
    assert client.get("/api/profile/video").content == video_bytes


def test_manual_poll_runs_on_demand_and_respects_cooldown(client):
    first = client.post("/api/poll")
    assert first.status_code == 200
    assert first.json()["added"] == 0
    second = client.post("/api/poll")
    assert second.status_code == 200
    assert second.json()["throttled"] is True
    assert "rate-limited" in second.json()["errors"][0]
