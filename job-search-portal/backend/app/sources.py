import hashlib
import html
import json
import re
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
import yaml

from . import config
from .schemas import NormalizedJob


HTTP_TIMEOUT = httpx.Timeout(20.0, connect=8.0)
US_COUNTRIES = {"us", "usa", "united states", "united states of america"}
US_LOCATION_HINTS = re.compile(
    r"(?:,\s*)(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|"
    r"MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|"
    r"UT|VT|VA|WA|WV|WI|WY|DC)(?:\s|$|,)",
    re.IGNORECASE,
)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        return str(value.get("name") or value.get("label") or "")
    return str(value).strip()


def _plain_description(value: Any) -> str:
    text = _text(value)
    text = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1\s*>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"-?\d[\d,]*(?:\.\d+)?", str(value))
    return float(match.group(0).replace(",", "")) if match else None


def _canonical_url(value: str) -> str:
    parts = urlsplit(value.strip())
    if not parts.scheme or not parts.netloc:
        return value.strip().rstrip("/")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def make_dedupe_hash(title: str, company: str, location: str, apply_url: str = "") -> str:
    identity = "|".join(
        re.sub(r"\s+", " ", part).strip().casefold()
        for part in (title, company, location)
    )
    if not all((title.strip(), company.strip())):
        identity += "|" + _canonical_url(apply_url)
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _country(location: str, explicit: Any = None) -> str:
    value = _text(explicit).strip()
    if value:
        return "US" if value.casefold() in US_COUNTRIES else value
    normalized = location.casefold()
    if any(country in normalized for country in ("united states", "u.s.", "usa", " us")):
        return "US"
    if US_LOCATION_HINTS.search(location):
        return "US"
    if "remote" in normalized and not any(
        token in normalized for token in ("europe", "canada", "india", "uk", "australia")
    ):
        return "US"
    return ""


def is_us_job(job: NormalizedJob) -> bool:
    country = job.country.strip().casefold()
    if country:
        return country in US_COUNTRIES or country == "us"
    return _country(job.location) == "US"


def normalize_job(source: str, raw: dict[str, Any]) -> NormalizedJob:
    """Translate provider-shaped records into the app's single job representation."""
    company = _text(
        raw.get("company")
        or raw.get("company_name")
        or raw.get("employer_name")
        or raw.get("employer")
    )
    title = _text(raw.get("title") or raw.get("job_title") or raw.get("name"))
    location_value = raw.get("location") or raw.get("job_location") or raw.get("locations")
    if isinstance(location_value, list):
        location = ", ".join(filter(None, (_text(item) for item in location_value)))
    elif isinstance(location_value, dict):
        address = location_value.get("address") or {}
        location = ", ".join(
            filter(
                None,
                (
                    _text(location_value.get("name")),
                    _text(address.get("addressLocality")),
                    _text(address.get("addressRegion")),
                    _text(address.get("addressCountry")),
                ),
            )
        )
    else:
        location = _text(location_value)

    raw_remote = " ".join(
        (
            _text(raw.get("remote")),
            _text(raw.get("workplace_type")),
            _text(raw.get("location_type")),
            location,
        )
    ).casefold()
    remote = "remote" if "remote" in raw_remote else (
        "hybrid" if "hybrid" in raw_remote else (
            "onsite" if any(word in raw_remote for word in ("on-site", "onsite", "in office")) else "unknown"
        )
    )

    salary_min = raw.get("salary_min") or raw.get("min_salary")
    salary_max = raw.get("salary_max") or raw.get("max_salary")
    salary = raw.get("salary")
    if isinstance(salary, dict):
        salary_min = salary_min or salary.get("min") or salary.get("minValue")
        salary_max = salary_max or salary.get("max") or salary.get("maxValue")
    elif isinstance(salary, str) and not salary_min and not salary_max:
        salary_numbers = re.findall(r"\d[\d,]*(?:\.\d+)?", salary)
        if salary_numbers:
            salary_min = salary_numbers[0]
            salary_max = salary_numbers[1] if len(salary_numbers) > 1 else None

    apply_url = _text(
        raw.get("apply_url")
        or raw.get("url")
        or raw.get("job_url")
        or raw.get("absolute_url")
        or raw.get("apply_link")
    )
    source_id = _text(raw.get("source_job_id") or raw.get("id") or raw.get("job_id") or apply_url)
    posted_at = raw.get("posted_at") or raw.get("date_posted") or raw.get("created_at")
    if isinstance(posted_at, (int, float)):
        posted_at = datetime.fromtimestamp(posted_at).isoformat()
    elif posted_at:
        posted_at = str(posted_at)

    return NormalizedJob(
        source=source,
        source_job_id=source_id,
        title=title,
        company=company,
        location=location,
        country=_country(location, raw.get("country") or raw.get("country_code")),
        remote=remote,
        salary_min=_number(salary_min),
        salary_max=_number(salary_max),
        salary_currency=_text(raw.get("salary_currency") or raw.get("currency")) or None,
        description=_plain_description(
            raw.get("description")
            or raw.get("content")
            or raw.get("job_description")
            or raw.get("snippet")
        ),
        apply_url=apply_url,
        posted_at=posted_at,
        dedupe_hash=make_dedupe_hash(title, company, location, apply_url),
        recruiter_name=_text(raw.get("recruiter_name") or raw.get("contact_name")) or None,
        recruiter_url=_text(raw.get("recruiter_url") or raw.get("contact_url")) or None,
    )


def load_company_boards(path=None) -> dict[str, list[dict[str, str]]]:
    company_file = path or config.CONFIG_DIR / "companies.yaml"
    if not company_file.exists():
        return {"greenhouse": [], "lever": [], "ashby": []}
    loaded = yaml.safe_load(company_file.read_text(encoding="utf-8")) or {}
    boards = {}
    for provider in ("greenhouse", "lever", "ashby"):
        entries = []
        for item in loaded.get(provider, []):
            entry = {"slug": str(item.get("slug", "")).strip(), "name": str(item.get("name", "")).strip()} if isinstance(item, dict) else {
                "slug": str(item).strip(),
                "name": "",
            }
            if entry["slug"]:
                entries.append(entry)
        boards[provider] = entries
    return boards


def fetch_greenhouse(slug: str, client: httpx.Client | None = None) -> list[dict[str, Any]]:
    request = client or httpx
    response = request.get(
        f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
        timeout=HTTP_TIMEOUT,
    )
    response.raise_for_status()
    records = response.json().get("jobs", [])
    output = []
    for item in records:
        location = item.get("location", {}).get("name", "")
        output.append(
            {
                **item,
                "source_job_id": item.get("id"),
                "company": slug,
                "location": location,
                "description": item.get("content", ""),
            }
        )
    return output


def fetch_lever(slug: str, client: httpx.Client | None = None) -> list[dict[str, Any]]:
    request = client or httpx
    response = request.get(f"https://api.lever.co/v0/postings/{slug}?mode=json", timeout=HTTP_TIMEOUT)
    response.raise_for_status()
    records = response.json()
    output = []
    for item in records:
        categories = item.get("categories", {})
        output.append(
            {
                **item,
                "source_job_id": item.get("id"),
                "company": slug,
                "location": categories.get("location") or categories.get("allLocations", ""),
                "description": item.get("descriptionPlain") or item.get("description", ""),
                "apply_url": item.get("hostedUrl") or item.get("applyUrl"),
                "posted_at": item.get("createdAt"),
            }
        )
    return output


def fetch_ashby(slug: str, client: httpx.Client | None = None) -> list[dict[str, Any]]:
    request = client or httpx
    response = request.get(
        f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true",
        timeout=HTTP_TIMEOUT,
    )
    response.raise_for_status()
    records = response.json().get("jobs", [])
    return [
        {
            **item,
            "source_job_id": item.get("id"),
            "company": slug,
            "location": item.get("location", ""),
            "apply_url": item.get("jobUrl") or item.get("applyUrl"),
            "description": item.get("descriptionPlain") or item.get("descriptionHtml", ""),
            "posted_at": item.get("publishedAt"),
            "remote": item.get("workplaceType", ""),
        }
        for item in records
    ]


def fetch_google_jobs(query: str, api_key: str | None = None, client: httpx.Client | None = None):
    key = api_key if api_key is not None else config.GOOGLE_JOBS_API_KEY
    if not key:
        raise RuntimeError("Google Jobs is not configured; set GOOGLE_JOBS_API_KEY.")
    request = client or httpx
    response = request.get(
        "https://serpapi.com/search.json",
        params={"engine": "google_jobs", "q": query, "location": "United States", "api_key": key},
        timeout=HTTP_TIMEOUT,
    )
    response.raise_for_status()
    records = response.json().get("jobs_results", [])
    output = []
    for item in records:
        extensions = item.get("detected_extensions") or {}
        apply_options = item.get("apply_options") or []
        output.append(
            {
                **item,
                "source_job_id": item.get("job_id") or item.get("title"),
                "company": item.get("company_name"),
                "location": item.get("location", ""),
                "description": item.get("description", ""),
                "apply_url": (apply_options[0].get("link") if apply_options else item.get("share_link")),
                "posted_at": extensions.get("posted_at"),
                "remote": "remote" if extensions.get("work_from_home") else "",
                "salary": extensions.get("salary"),
            }
        )
    return output


def fetch_adzuna(query: str, app_id: str | None = None, app_key: str | None = None, client: httpx.Client | None = None):
    app_id = app_id if app_id is not None else config.ADZUNA_APP_ID
    app_key = app_key if app_key is not None else config.ADZUNA_APP_KEY
    if not app_id or not app_key:
        raise RuntimeError("Adzuna is not configured; set ADZUNA_APP_ID and ADZUNA_APP_KEY.")
    request = client or httpx
    response = request.get(
        f"https://api.adzuna.com/v1/api/jobs/us/search/1",
        params={"app_id": app_id, "app_key": app_key, "what": query, "results_per_page": 50},
        timeout=HTTP_TIMEOUT,
    )
    response.raise_for_status()
    output = []
    for item in response.json().get("results", []):
        output.append(
            {
                **item,
                "source_job_id": item.get("id"),
                "company": item.get("company", {}).get("display_name", ""),
                "location": item.get("location", {}).get("display_name", ""),
                "apply_url": item.get("redirect_url", ""),
                "posted_at": item.get("created"),
                "remote": "remote" if "remote" in item.get("title", "").casefold() else "",
                "salary_currency": "USD",
            }
        )
    return output


def fetch_configured_boards(boards: dict[str, list[dict[str, str]]], client: httpx.Client | None = None):
    adapters = {
        "greenhouse": fetch_greenhouse,
        "lever": fetch_lever,
        "ashby": fetch_ashby,
    }
    results: list[tuple[str, dict[str, Any]]] = []
    errors: list[str] = []
    for provider, entries in boards.items():
        fetcher = adapters.get(provider)
        if fetcher is None:
            continue
        for board in entries:
            slug = board["slug"]
            try:
                for record in fetcher(slug, client=client):
                    if board["name"]:
                        record["company"] = board["name"]
                    results.append((provider, record))
            except (httpx.HTTPError, ValueError, KeyError) as error:
                errors.append(f"{provider}/{slug}: {type(error).__name__}: {error}")
    return results, errors


def normalized_json(job: NormalizedJob) -> str:
    return json.dumps(job.model_dump(mode="json"), ensure_ascii=False)
