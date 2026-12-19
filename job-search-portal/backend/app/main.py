import asyncio
import difflib
import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
import httpx
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi import Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse

from . import config, database, sources
from .resume_service import (
    classify_role,
    generate_tailoring,
    inspect_docx,
    keyword_report,
    load_profile,
    outreach_drafts,
)
from .schemas import (
    ApprovalRequest,
    NormalizedJob,
    ProfileUpdate,
    RecruiterUpdate,
    SettingsUpdate,
    StageRequest,
    StatusUpdate,
)


logger = logging.getLogger("job_search_portal")
POLL_TASK: asyncio.Task | None = None
POLL_LOCK = threading.Lock()
JOB_STATUSES = ("new", "seen", "saved", "staged", "applied", "responded", "interview", "offer", "rejected")


@asynccontextmanager
async def lifespan(_: FastAPI):
    global POLL_TASK
    database.initialize_database()
    _restore_settings()
    _store_seed_jobs()
    POLL_TASK = asyncio.create_task(_poll_scheduler())
    try:
        yield
    finally:
        if POLL_TASK:
            POLL_TASK.cancel()
            with suppress(asyncio.CancelledError):
                await POLL_TASK


def _event(kind: str, message: str, job_id: int | None = None) -> None:
    with database.transaction() as connection:
        connection.execute(
            "INSERT INTO activity_events(kind, message, job_id) VALUES (?, ?, ?)",
            (kind, message[:300], job_id),
        )


def _read_settings() -> dict[str, str]:
    with database.connect() as connection:
        return {row["key"]: row["value"] for row in connection.execute("SELECT key, value FROM settings")}


def _restore_settings() -> None:
    values = _read_settings()
    if "poll_interval_minutes" in values:
        config.POLL_INTERVAL_MINUTES = int(values["poll_interval_minutes"])
    if "daily_application_cap" in values:
        config.DAILY_APPLICATION_CAP = int(values["daily_application_cap"])
    for key in (
        "llm_provider", "llm_model", "openai_api_key", "anthropic_api_key",
        "google_jobs_api_key", "adzuna_app_id", "adzuna_app_key",
    ):
        if key in values:
            setattr(config, key.upper(), values[key])


def _store_seed_jobs() -> None:
    seed_path = Path(__file__).resolve().parents[1] / "seed.json"
    if not seed_path.exists():
        return
    records = json.loads(seed_path.read_text(encoding="utf-8"))
    with database.transaction() as connection:
        for record in records:
            item = sources.normalize_job("sample", record)
            if not item.source_job_id or not item.title or not item.company or not str(item.apply_url):
                continue
            connection.execute(
                """INSERT OR IGNORE INTO jobs
                (source, source_job_id, title, company, location, country, remote,
                 salary_min, salary_max, salary_currency, description, apply_url,
                 posted_at, dedupe_hash, recruiter_name, recruiter_url)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    item.source, item.source_job_id, item.title, item.company, item.location,
                    item.country, item.remote, item.salary_min, item.salary_max,
                    item.salary_currency, item.description, str(item.apply_url),
                    item.posted_at, item.dedupe_hash, item.recruiter_name, item.recruiter_url,
                ),
            )


def _job_query_rows(
    role: str | None = None,
    source: str | None = None,
    remote: str | None = None,
    keyword: str | None = None,
    posted_within_days: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    clauses = []
    values: list[Any] = []
    if source:
        clauses.append("source = ?")
        values.append(source)
    if remote:
        clauses.append("remote = ?")
        values.append(remote)
    if keyword:
        clauses.append("(lower(title) LIKE ? OR lower(company) LIKE ? OR lower(description) LIKE ?)")
        pattern = f"%{keyword.casefold()}%"
        values.extend((pattern, pattern, pattern))
    if posted_within_days:
        clauses.append("posted_at IS NOT NULL AND julianday(posted_at) >= julianday('now', ?)")
        values.append(f"-{posted_within_days} days")
    if status:
        clauses.append("status = ?")
        values.append(status)
    query = "SELECT * FROM jobs"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY COALESCE(posted_at, created_at) DESC, id DESC"
    with database.connect() as connection:
        rows = [dict(row) for row in connection.execute(query, values).fetchall()]
    if role:
        rows = [
            row for row in rows
            if classify_role(row["title"], row["description"], use_llm_fallback=False) == role
        ]
    return rows


def _job_with_tailoring(row: dict[str, Any]) -> dict[str, Any]:
    result = dict(row)
    result["score_report"] = json.loads(result.get("score_report") or "{}")
    result["review_approved"] = bool(result.get("review_approved", 0))
    result["tailoring"] = None
    with database.connect() as connection:
        tailoring = connection.execute(
            "SELECT * FROM tailoring WHERE job_id = ? ORDER BY id DESC LIMIT 1", (row["id"],)
        ).fetchone()
        resume = (
            connection.execute(
                "SELECT stored_path FROM resumes WHERE id=?", (tailoring["resume_id"],)
            ).fetchone()
            if tailoring else None
        )
    if tailoring:
        tailoring_result = dict(tailoring)
        tailoring_result["outreach_json"] = json.loads(tailoring["outreach_json"] or "{}")
        tailoring_result["edit_log"] = json.loads(tailoring["edit_log"] or "[]")
        tailoring_result["score_report"] = json.loads(tailoring["score_report"] or "{}")
        if tailoring_result.get("tailored_path") and resume:
            tailoring_result["base_path"] = resume["stored_path"]
            try:
                base_lines = inspect_docx(resume["stored_path"])["lines"]
                tailored_lines = inspect_docx(tailoring_result["tailored_path"])["lines"]
                tailoring_result["base_text"] = "\n".join(line["text"] for line in base_lines)
                tailoring_result["tailored_text"] = "\n".join(line["text"] for line in tailored_lines)
                tailoring_result["diff"] = "\n".join(
                    difflib.unified_diff(
                        tailoring_result["base_text"].splitlines(),
                        tailoring_result["tailored_text"].splitlines(),
                        fromfile="base resume",
                        tofile="tailored resume",
                        lineterm="",
                    )
                )
            except (OSError, ValueError):
                tailoring_result["base_text"] = ""
                tailoring_result["tailored_text"] = ""
                tailoring_result["diff"] = ""
        result["tailoring"] = tailoring_result
    return result


def _safe_doc_path(path: str | None) -> Path:
    if not path:
        raise HTTPException(status_code=404, detail="Requested document is not available.")
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(config.DATA_DIR.resolve()):
        raise HTTPException(status_code=400, detail="Document path is outside the local data directory.")
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="Requested document is not available.")
    return resolved


def _validate_outreach(outreach: Any) -> dict[str, Any]:
    if not isinstance(outreach, dict):
        raise HTTPException(status_code=400, detail="Outreach content must be an object.")
    messages = [outreach.get("linkedin_note"), outreach.get("inmail")]
    email = outreach.get("email", {})
    if email is not None:
        if not isinstance(email, dict):
            raise HTTPException(status_code=400, detail="Email draft must include a subject and body.")
        if len(str(email.get("subject") or "")) > 120:
            raise HTTPException(status_code=400, detail="Email subject must be 120 characters or fewer.")
        messages.append(email.get("body"))
    if any(value is not None and (not isinstance(value, str) or len(value) >= 600) for value in messages):
        raise HTTPException(status_code=400, detail="Outreach messages must be text under 600 characters.")
    return outreach


def _apply_provider_records(records: list[tuple[str, dict[str, Any]]]) -> tuple[int, int]:
    added = skipped = 0
    with database.transaction() as connection:
        for provider, raw in records:
            item = sources.normalize_job(provider, raw)
            if not item.title or not item.company or not str(item.apply_url):
                skipped += 1
                continue
            if not sources.is_us_job(item):
                skipped += 1
                continue
            cursor = connection.execute(
                """INSERT OR IGNORE INTO jobs
                (source, source_job_id, title, company, location, country, remote,
                 salary_min, salary_max, salary_currency, description, apply_url,
                 posted_at, dedupe_hash, recruiter_name, recruiter_url)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    item.source, item.source_job_id, item.title, item.company, item.location,
                    item.country, item.remote, item.salary_min, item.salary_max,
                    item.salary_currency, item.description, str(item.apply_url),
                    item.posted_at, item.dedupe_hash, item.recruiter_name, item.recruiter_url,
                ),
            )
            if cursor.rowcount:
                added += 1
    return added, skipped


def _poll_jobs_impl() -> dict[str, Any]:
    profile = load_profile()
    roles = profile.get("target_roles") or list(
        ("AI/ML Engineer", "Data Scientist", "Machine Learning Engineer", "Data Center Technician")
    )
    boards = sources.load_company_boards()
    records, errors = sources.fetch_configured_boards(boards)
    google_configured = bool(config.GOOGLE_JOBS_API_KEY)
    adzuna_configured = bool(config.ADZUNA_APP_ID and config.ADZUNA_APP_KEY)
    for role in roles:
        if google_configured:
            try:
                records.extend(
                    (("google_jobs", record) for record in sources.fetch_google_jobs(role))
                )
            except (httpx.HTTPError, ValueError) as error:
                errors.append(f"google_jobs: {type(error).__name__}")
        if adzuna_configured:
            try:
                records.extend((("adzuna", record) for record in sources.fetch_adzuna(role)))
            except (httpx.HTTPError, ValueError) as error:
                errors.append(f"adzuna: {type(error).__name__}")
    try:
        added, skipped = _apply_provider_records(records)
    except sqlite3.Error as error:
        logger.exception("Could not save job-source results")
        errors.append(f"database: {type(error).__name__}")
        added, skipped = 0, len(records)

    configured = [
        provider for provider, entries in boards.items() if entries
    ] + (["google_jobs"] if google_configured else []) + (["adzuna"] if adzuna_configured else [])
    if not configured:
        errors.append("No job sources configured; add ATS boards or configure an API provider.")
    summary = {"added": added, "skipped": skipped, "errors": errors, "configured_sources": configured}
    message = f"Polling complete: {added} new US jobs, {skipped} skipped."
    if errors:
        message += f" {len(errors)} source/configuration issue(s)."
    _event("poll", message)
    return summary


def poll_jobs() -> dict[str, Any]:
    if not POLL_LOCK.acquire(blocking=False):
        return {
            "added": 0,
            "skipped": 0,
            "errors": ["A job-source poll is already running."],
            "configured_sources": [],
            "throttled": True,
        }
    try:
        with database.connection() as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key='last_poll_timestamp'"
            ).fetchone()
        last_poll = float(row["value"]) if row else 0
        now = time.time()
        minimum_interval = 5 * 60
        if last_poll and now - last_poll < minimum_interval:
            remaining = max(1, int(minimum_interval - (now - last_poll)))
            return {
                "added": 0,
                "skipped": 0,
                "errors": [f"Polling is rate-limited; try again in {remaining // 60 + 1} minute(s)."],
                "configured_sources": [],
                "throttled": True,
            }
        result = _poll_jobs_impl()
        with database.transaction() as connection:
            connection.execute(
                "INSERT INTO settings(key,value) VALUES ('last_poll_timestamp',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(now),),
            )
        return result
    finally:
        POLL_LOCK.release()


async def _poll_scheduler() -> None:
    last_run = time.monotonic()
    while True:
        interval = max(5, config.POLL_INTERVAL_MINUTES) * 60
        remaining = interval - (time.monotonic() - last_run)
        if remaining > 0:
            await asyncio.sleep(min(5, remaining))
            continue
        try:
            await asyncio.to_thread(poll_jobs)
        except Exception:
            logger.exception("Scheduled source polling failed")
            _event("poll_error", "Scheduled polling failed due to a source or configuration error.")
        last_run = time.monotonic()


async def _events_stream(last_id: int = 0):
    try:
        while True:
            with database.connect() as connection:
                rows = connection.execute(
                    "SELECT id, kind, message, job_id, created_at FROM activity_events WHERE id > ? ORDER BY id",
                    (last_id,),
                ).fetchall()
                counts = {
                    row["status"]: row["count"]
                    for row in connection.execute("SELECT status, COUNT(*) AS count FROM jobs GROUP BY status")
                }
            if rows:
                for row in rows:
                    last_id = row["id"]
                    yield f"id: {last_id}\nevent: activity\ndata: {json.dumps(dict(row))}\n\n"
                yield f"event: counters\ndata: {json.dumps(counts)}\n\n"
            else:
                yield ": keep-alive\n\n"
            await asyncio.sleep(2)
    except asyncio.CancelledError:
        raise


def _uploaded_filename(filename: str) -> str:
    stem = Path(filename).stem
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "-", stem).strip(".-_")[:80]
    return safe or "base-resume"


app = FastAPI(title="Local Job Search Portal", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Last-Event-ID"],
)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/sample-resume")
def sample_resume():
    path = Path(__file__).resolve().parents[2] / "samples" / "structured_base_resume.docx"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Sample resume template is missing.")
    return FileResponse(
        path,
        filename=path.name,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


@app.get("/api/jobs")
def list_jobs(
    role: str | None = None,
    source: str | None = None,
    remote: str | None = None,
    keyword: str | None = None,
    posted_within_days: int | None = Query(default=None, ge=1),
    status: str | None = None,
):
    if status and status not in JOB_STATUSES:
        raise HTTPException(status_code=400, detail="Unsupported job status.")
    return [_job_with_tailoring(row) for row in _job_query_rows(role, source, remote, keyword, posted_within_days, status)]


@app.get("/api/jobs/{job_id}")
def get_job(job_id: int):
    with database.connect() as connection:
        row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Job not found.")
    return _job_with_tailoring(dict(row))


@app.post("/api/poll")
async def manual_poll():
    return await asyncio.to_thread(poll_jobs)


@app.get("/api/events")
async def events(request: Request):
    try:
        last_id = max(0, int(request.headers.get("last-event-id", "0")))
    except ValueError:
        last_id = 0
    return StreamingResponse(
        _events_stream(last_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/stats")
def stats():
    with database.connect() as connection:
        counts = {
            row["status"]: row["count"]
            for row in connection.execute("SELECT status, COUNT(*) AS count FROM jobs GROUP BY status")
        }
        total = connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        applied_today = connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE status = 'applied' AND date(updated_at) = date('now', 'localtime')"
        ).fetchone()[0]
        recent = connection.execute(
            "SELECT id, kind, message, created_at FROM activity_events ORDER BY id DESC LIMIT 12"
        ).fetchall()
    return {
        "total": total,
        "statuses": counts,
        "applied_today": applied_today,
        "daily_cap": config.DAILY_APPLICATION_CAP,
        "recent_events": [dict(row) for row in recent],
    }


@app.get("/api/review-queue")
def review_queue():
    return [_job_with_tailoring(row) for row in _job_query_rows(status="staged")]


@app.get("/api/pipeline")
def pipeline():
    rows = _job_query_rows()
    lanes = {status: [] for status in JOB_STATUSES}
    aliases = {"new": "new", "seen": "new", "saved": "new", "staged": "staged",
               "applied": "applied", "responded": "responded", "interview": "interview",
               "offer": "offer", "rejected": "rejected"}
    for row in rows:
        lanes[aliases[row["status"]]].append(_job_with_tailoring(row))
    return lanes


@app.post("/api/jobs/{job_id}/stage")
def stage_job(job_id: int, request: StageRequest):
    with database.connect() as connection:
        job = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        resume = connection.execute("SELECT * FROM resumes WHERE id = ?", (request.resume_id,)).fetchone()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    if not resume:
        raise HTTPException(status_code=404, detail="Base resume not found.")
    try:
        normalized = NormalizedJob(
            source=job["source"], source_job_id=job["source_job_id"], title=job["title"],
            company=job["company"], location=job["location"], country=job["country"],
            remote=job["remote"], salary_min=job["salary_min"], salary_max=job["salary_max"],
            salary_currency=job["salary_currency"], description=job["description"],
            apply_url=job["apply_url"], posted_at=job["posted_at"], dedupe_hash=job["dedupe_hash"],
            recruiter_name=job["recruiter_name"], recruiter_url=job["recruiter_url"],
        )
        result = generate_tailoring(normalized, resume["stored_path"], resume["target_role"])
    except (ValueError, RuntimeError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    profile = load_profile()
    full_text = "\n".join(line["text"] for line in inspect_docx(resume["stored_path"])["lines"])
    outreach = _validate_outreach(request.outreach_json or outreach_drafts(profile, normalized, full_text))
    cover_note = request.cover_note.strip() or (
        f"Hello, I'm interested in the {job['title']} opportunity at {job['company']}. "
        "Thank you for considering my application."
    )
    report_json = json.dumps(result["score_report"])
    with database.transaction() as connection:
        connection.execute(
            """INSERT INTO tailoring(job_id, resume_id, tailored_path, cover_note, outreach_json, edit_log, score_report)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id, resume_id) DO UPDATE SET
              tailored_path=excluded.tailored_path, cover_note=excluded.cover_note,
              outreach_json=excluded.outreach_json, edit_log=excluded.edit_log,
              score_report=excluded.score_report, approved_at=NULL""",
            (
                job_id, request.resume_id, result["docx_path"], cover_note,
                json.dumps(outreach), json.dumps(result["edit_log"]), report_json,
            ),
        )
        connection.execute(
            """UPDATE jobs SET status='staged', score=?, score_report=?, review_approved=0,
            updated_at=CURRENT_TIMESTAMP WHERE id=?""",
            (result["score_report"]["score"], report_json, job_id),
        )
    _event("staged", f"Prepared a review package for {job['title']} at {job['company']}.", job_id)
    return {
        "job_id": job_id,
        "score_report": result["score_report"],
        "edit_log": result["edit_log"],
        "diff": result["diff"],
        "docx_url": f"/api/jobs/{job_id}/documents/docx",
        "pdf_url": f"/api/jobs/{job_id}/documents/pdf",
        "outreach": outreach,
        "cover_note": cover_note,
    }


@app.post("/api/jobs/{job_id}/approve")
def approve_review(job_id: int, request: ApprovalRequest):
    with database.transaction() as connection:
        job = connection.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
        tailoring = connection.execute("SELECT id FROM tailoring WHERE job_id = ?", (job_id,)).fetchone()
        if not job or not tailoring:
            raise HTTPException(status_code=404, detail="A staged review package is required.")
        if job["status"] != "staged":
            raise HTTPException(status_code=409, detail="Only staged jobs can be approved for manual submission.")
        if not request.approved:
            raise HTTPException(status_code=400, detail="Approval must be explicitly confirmed.")
        connection.execute("UPDATE jobs SET review_approved=1, updated_at=CURRENT_TIMESTAMP WHERE id=?", (job_id,))
        connection.execute("UPDATE tailoring SET approved_at=CURRENT_TIMESTAMP WHERE job_id=?", (job_id,))
    _event("approved", "Review package approved for manual application; nothing was submitted automatically.", job_id)
    return {"approved": True, "manual_only": True}


@app.patch("/api/jobs/{job_id}/status")
def update_job_status(job_id: int, request: StatusUpdate):
    with database.transaction() as connection:
        row = connection.execute(
            "SELECT status, review_approved FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found.")
        if request.status == "applied":
            if not request.user_confirmed:
                raise HTTPException(status_code=400, detail="Confirm that you manually submitted this application.")
            if not row["review_approved"]:
                raise HTTPException(status_code=409, detail="Approve the staged review package before marking applied.")
            cap = config.DAILY_APPLICATION_CAP
            applied_today = connection.execute(
                "SELECT COUNT(*) FROM jobs WHERE status='applied' AND date(updated_at)=date('now','localtime')"
            ).fetchone()[0]
            if applied_today >= cap:
                raise HTTPException(status_code=429, detail="The configured daily application cap has been reached.")
        connection.execute(
            "UPDATE jobs SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (request.status, job_id),
        )
    _event("status", f"Job status changed to {request.status}.", job_id)
    return {"id": job_id, "status": request.status}


@app.patch("/api/jobs/{job_id}/review")
def update_review_content(job_id: int, payload: dict[str, Any]):
    allowed = {"cover_note", "outreach_json"}
    if not payload or set(payload) - allowed:
        raise HTTPException(status_code=400, detail="Only cover_note and outreach_json may be edited.")
    with database.transaction() as connection:
        row = connection.execute("SELECT id FROM tailoring WHERE job_id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Review package not found.")
        if "cover_note" in payload:
            connection.execute("UPDATE tailoring SET cover_note=? WHERE job_id=?", (str(payload["cover_note"])[:2000], job_id))
        if "outreach_json" in payload:
            outreach = _validate_outreach(payload["outreach_json"])
            connection.execute("UPDATE tailoring SET outreach_json=? WHERE job_id=?", (json.dumps(outreach), job_id))
        connection.execute("UPDATE jobs SET review_approved=0, updated_at=CURRENT_TIMESTAMP WHERE id=?", (job_id,))
    return {"updated": True}


@app.post("/api/jobs/{job_id}/skip")
def skip_job(job_id: int):
    with database.transaction() as connection:
        cursor = connection.execute(
            "UPDATE jobs SET status='rejected', review_approved=0, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (job_id,),
        )
        if not cursor.rowcount:
            raise HTTPException(status_code=404, detail="Job not found.")
    _event("skipped", "Job skipped by the user.", job_id)
    return {"id": job_id, "status": "rejected"}


@app.patch("/api/jobs/{job_id}/recruiter")
def update_recruiter(job_id: int, request: RecruiterUpdate):
    with database.transaction() as connection:
        cursor = connection.execute(
            "UPDATE jobs SET recruiter_name=?, recruiter_url=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (
                request.recruiter_name.strip()[:120] or None,
                str(request.recruiter_url) if request.recruiter_url else None,
                job_id,
            ),
        )
        if not cursor.rowcount:
            raise HTTPException(status_code=404, detail="Job not found.")
    _event("recruiter", "Manual recruiter details saved.", job_id)
    return {"updated": True}


@app.get("/api/jobs/{job_id}/documents/{kind}")
def job_document(job_id: int, kind: str):
    if kind not in {"docx", "pdf"}:
        raise HTTPException(status_code=404, detail="Unsupported document type.")
    with database.connect() as connection:
        row = connection.execute("SELECT tailored_path FROM tailoring WHERE job_id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Tailored document not found.")
    path = _safe_doc_path(row["tailored_path"])
    if kind == "pdf":
        path = path.with_suffix(".pdf")
        if not path.is_file():
            raise HTTPException(status_code=404, detail="PDF version is not available.")
    media_type = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if kind == "docx" else "application/pdf"
    )
    return FileResponse(path, filename=path.name, media_type=media_type)


@app.get("/api/resumes")
def list_resumes():
    with database.connect() as connection:
        rows = connection.execute(
            "SELECT id, name, target_role, original_filename, inspection, created_at FROM resumes ORDER BY id DESC"
        ).fetchall()
    return [
        {**dict(row), "inspection": json.loads(row["inspection"] or "{}")}
        for row in rows
    ]


@app.post("/api/resumes")
async def upload_resume(
    file: UploadFile = File(...),
    name: str = Query(default=""),
    target_role: str = Query(default=""),
):
    if not file.filename or Path(file.filename).suffix.casefold() != ".docx":
        raise HTTPException(status_code=400, detail="Upload a .docx base resume.")
    content = await file.read(12 * 1024 * 1024 + 1)
    if len(content) > 12 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Resume upload exceeds the 12 MiB limit.")
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    stored_path = config.UPLOAD_DIR / f"{_uploaded_filename(file.filename)}-{uuid.uuid4().hex[:8]}.docx"
    stored_path.write_bytes(content)
    try:
        inspection = inspect_docx(stored_path)
    except Exception as error:
        stored_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"Could not read the DOCX file ({type(error).__name__}).") from None
    if not inspection["lines"]:
        stored_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="The uploaded document contains no readable text.")
    role = target_role.strip() or "General"
    with database.transaction() as connection:
        cursor = connection.execute(
            "INSERT INTO resumes(name, target_role, original_filename, stored_path, inspection) VALUES (?, ?, ?, ?, ?)",
            (
                name.strip()[:120] or Path(file.filename).stem,
                role[:120],
                _uploaded_filename(file.filename) + ".docx",
                str(stored_path),
                json.dumps(inspection),
            ),
        )
        resume_id = cursor.lastrowid
    _event("resume", f"Added base resume for {role}.")
    return {"id": resume_id, "name": name or Path(file.filename).stem, "target_role": role, "inspection": inspection}


@app.get("/api/resumes/{resume_id}/document")
def resume_document(resume_id: int):
    with database.connect() as connection:
        row = connection.execute("SELECT stored_path, original_filename FROM resumes WHERE id=?", (resume_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Resume not found.")
    path = _safe_doc_path(row["stored_path"])
    return FileResponse(
        path,
        filename=row["original_filename"],
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


@app.get("/api/profile")
def get_profile():
    profile = load_profile()
    values = _read_settings()
    path = Path(values["video_file_path"]) if values.get("video_file_path") else None
    profile["video_file_name"] = path.name if path and path.is_file() else ""
    return profile


@app.put("/api/profile")
def update_profile(request: ProfileUpdate):
    path = config.CONFIG_DIR / "profile.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(request.profile.model_dump(), sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    _event("profile", "Local profile updated.")
    return {"saved": True}


@app.post("/api/profile/video")
async def upload_profile_video(file: UploadFile = File(...)):
    suffix = Path(file.filename or "").suffix.casefold()
    if suffix not in {".mp4", ".mov", ".webm"}:
        raise HTTPException(status_code=400, detail="Choose an MP4, MOV, or WebM video file.")
    content = await file.read(100 * 1024 * 1024 + 1)
    if len(content) > 100 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Video upload exceeds the 100 MiB limit.")
    folder = config.DATA_DIR / "videos"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex[:12]}{suffix}"
    path.write_bytes(content)
    with database.transaction() as connection:
        connection.execute(
            "INSERT INTO settings(key,value) VALUES ('video_file_path',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(path),),
        )
    _event("video", "A local profile video was saved.")
    return {"video_file_name": path.name}


@app.get("/api/profile/video")
def profile_video():
    values = _read_settings()
    path = _safe_doc_path(values.get("video_file_path"))
    media_types = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}
    return FileResponse(path, media_type=media_types.get(path.suffix.casefold(), "application/octet-stream"))


@app.get("/api/settings")
def get_settings():
    with database.connection() as connection:
        llm_call_count = connection.execute("SELECT COUNT(*) FROM llm_call_log").fetchone()[0]
    return {
        "poll_interval_minutes": config.POLL_INTERVAL_MINUTES,
        "daily_application_cap": config.DAILY_APPLICATION_CAP,
        "llm_provider": config.LLM_PROVIDER,
        "llm_model": config.LLM_MODEL,
        "openai_api_key_configured": bool(config.OPENAI_API_KEY),
        "anthropic_api_key_configured": bool(config.ANTHROPIC_API_KEY),
        "google_jobs_api_key_configured": bool(config.GOOGLE_JOBS_API_KEY),
        "adzuna_configured": bool(config.ADZUNA_APP_ID and config.ADZUNA_APP_KEY),
        "ats_boards": sources.load_company_boards(),
        "llm_call_count": llm_call_count,
    }


@app.patch("/api/settings")
async def update_settings(request: SettingsUpdate):
    provided = request.model_dump(exclude_unset=True)
    for key, value in provided.items():
        if key.endswith("_api_key") or key in {"adzuna_app_id", "adzuna_app_key"}:
            setattr(config, key.upper(), value or "")
        elif key == "llm_provider":
            config.LLM_PROVIDER = value
        elif key == "llm_model":
            config.LLM_MODEL = (value or "").strip()
        elif key == "poll_interval_minutes":
            config.POLL_INTERVAL_MINUTES = value
        elif key == "daily_application_cap":
            config.DAILY_APPLICATION_CAP = value
    with database.transaction() as connection:
        for key, value in provided.items():
            connection.execute(
                "INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, "" if value is None else str(value)),
            )
    _event("settings", "Local application settings updated.")
    return get_settings()


@app.get("/api/sources")
def source_status():
    boards = sources.load_company_boards()
    configured = [provider for provider, slugs in boards.items() if slugs]
    if config.GOOGLE_JOBS_API_KEY:
        configured.append("google_jobs")
    if config.ADZUNA_APP_ID and config.ADZUNA_APP_KEY:
        configured.append("adzuna")
    return {
        "configured": configured,
        "available": ["greenhouse", "lever", "ashby", "google_jobs", "adzuna"],
        "notice": "No credentials or boards are configured for providers not listed as configured.",
    }
