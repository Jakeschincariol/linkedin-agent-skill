import httpx

from app.sources import fetch_configured_boards, is_us_job, make_dedupe_hash, normalize_job


def test_normalize_google_shaped_record_and_hash_identity():
    job = normalize_job(
        "greenhouse",
        {
            "id": 123,
            "title": "ML Engineer",
            "company": "Example AI",
            "location": "Seattle, WA",
            "content": "<p>Build models</p>",
            "absolute_url": "https://boards.greenhouse.io/example/jobs/123",
            "salary_min": 120000,
            "salary_max": 160000,
        },
    )
    assert job.source_job_id == "123"
    assert job.country == "US"
    assert job.remote == "unknown"
    assert job.salary_min == 120000
    assert len(job.dedupe_hash) == 64
    assert job.dedupe_hash == make_dedupe_hash(" ML Engineer ", "Example AI", "Seattle, WA")


def test_normalize_detects_remote_and_foreign_country():
    us_remote = normalize_job(
        "google_jobs",
        {
            "title": "Data Scientist",
            "company_name": "Example",
            "location": "Remote",
            "apply_url": "https://example.com/apply",
        },
    )
    foreign = normalize_job(
        "adzuna",
        {
            "title": "Engineer",
            "company": "Example",
            "location": "Toronto, Canada",
            "country": "Canada",
            "url": "https://example.com/job",
        },
    )
    assert us_remote.remote == "remote"
    assert is_us_job(us_remote)
    assert foreign.country == "Canada"
    assert not is_us_job(foreign)


def test_cross_source_duplicate_uses_shared_job_identity():
    one = normalize_job(
        "greenhouse",
        {"id": 1, "title": "Data Scientist", "company": "Acme", "location": "Austin, TX", "url": "https://a.com/1"},
    )
    two = normalize_job(
        "lever",
        {"id": 2, "title": "Data Scientist", "company": "ACME", "location": "Austin, TX", "url": "https://b.com/2"},
    )
    assert one.dedupe_hash == two.dedupe_hash


def test_salary_ranges_in_provider_text_are_normalized():
    job = normalize_job(
        "google_jobs",
        {
            "title": "Engineer",
            "company_name": "Example",
            "location": "Remote",
            "apply_url": "https://example.com/job",
            "salary": "$120,000 - $150,000 a year",
        },
    )
    assert job.salary_min == 120000
    assert job.salary_max == 150000


def test_greenhouse_board_adapter_uses_configured_company_name():
    def handler(request):
        assert "boards-api.greenhouse.io" in request.url.host
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 42,
                        "title": "Engineer",
                        "location": {"name": "Seattle, WA"},
                        "absolute_url": "https://boards.greenhouse.io/acme/jobs/42",
                        "content": "<p>Build reliable services.</p>",
                    }
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        rows, errors = fetch_configured_boards(
            {"greenhouse": [{"slug": "acme", "name": "Acme Inc"}], "lever": [], "ashby": []},
            client=client,
        )

    assert not errors
    assert rows[0][0] == "greenhouse"
    assert rows[0][1]["company"] == "Acme Inc"
    normalized = normalize_job(*rows[0])
    assert normalized.country == "US"
    assert normalized.description == "Build reliable services."
