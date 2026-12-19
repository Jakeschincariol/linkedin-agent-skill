from typing import Any, Literal

from pydantic import BaseModel, Field, HttpUrl


JobStatus = Literal[
    "new", "seen", "saved", "staged", "applied", "rejected", "interview", "responded", "offer"
]


class NormalizedJob(BaseModel):
    source: str
    source_job_id: str
    title: str
    company: str
    location: str = ""
    country: str = ""
    remote: Literal["remote", "hybrid", "onsite", "unknown"] = "unknown"
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    description: str = ""
    apply_url: HttpUrl | str
    posted_at: str | None = None
    dedupe_hash: str
    recruiter_name: str | None = None
    recruiter_url: str | None = None


class StatusUpdate(BaseModel):
    status: JobStatus
    user_confirmed: bool = False


class StageRequest(BaseModel):
    resume_id: int
    cover_note: str = ""
    outreach_json: dict[str, Any] | None = None


class ApprovalRequest(BaseModel):
    approved: bool


class RecruiterUpdate(BaseModel):
    recruiter_name: str = ""
    recruiter_url: HttpUrl | None = None


class SettingsUpdate(BaseModel):
    poll_interval_minutes: int | None = Field(default=None, ge=5, le=1440)
    daily_application_cap: int | None = Field(default=None, ge=1, le=1000)
    llm_provider: Literal["", "openai", "anthropic"] | None = None
    llm_model: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    google_jobs_api_key: str | None = None
    adzuna_app_id: str | None = None
    adzuna_app_key: str | None = None


class Profile(BaseModel):
    name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    current_role: str = ""
    years_experience: float = Field(default=0, ge=0)
    linkedin_url: str = ""
    video_url: str = ""
    target_roles: list[str] = Field(default_factory=list)


class ProfileUpdate(BaseModel):
    profile: Profile


class JobFilters(BaseModel):
    role: str | None = None
    source: str | None = None
    remote: str | None = None
    keyword: str | None = None
    posted_within_days: int | None = Field(default=None, ge=1)
