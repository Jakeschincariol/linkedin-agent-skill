# Local Job Search Portal

A single-user job-search workspace that runs on your laptop. Jobs, resume files,
generated documents, profile data, and settings are stored locally in SQLite and
`data/`. The web UI and API bind to loopback addresses only.

## Requirements

- Python 3.11 or newer
- Node.js 18 or newer, with npm
- Windows or macOS

## Start the app

From this directory, run:

```powershell
py -3 run_dev.py
```

On macOS, use `python3 run_dev.py`. The script creates the backend virtual
environment, installs Python and frontend dependencies when needed, then starts
both development servers.

- UI: <http://127.0.0.1:5173>
- API docs: <http://127.0.0.1:8000/docs>
- Local database and files: `data/`

Copy `.env.example` to `.env` to set environment variables before startup. The
Settings page can also set optional provider keys; those values are kept in the
local SQLite settings table and are never returned by the settings API. They
are not encrypted by this app, so protect the laptop account and local data
folder. Do not expose either server port to a network.

## First use

1. Open Settings and download `samples/structured_base_resume.docx` from the
   provided link, or upload your own `.docx` resume. The sample contains
   placeholders, not a fictional candidate's work history.
2. Fill in `config/profile.yaml` in the UI with accurate current-role and
   experience information. Use only achievements, skills, certifications,
   employers, dates, and metrics that you can verify.
3. Configure at least one source: add authorized public board slugs to
   `config/companies.yaml`, or set up Google Jobs (SerpAPI) or Adzuna in
   Settings. Empty provider lists are intentional; the app never polls example
   companies by default.
4. Click **Refresh sources**, or let the configured polling interval run.
   Sample jobs are included so the local review workflow is usable before a
   provider is configured.
5. Select a job and base resume, then choose **Prepare for review**. Inspect the
   keyword coverage, gaps, generated DOCX/PDF, cover note, and outreach drafts.
   Edit copy-ready text as needed, then explicitly approve the package before
   using outreach copy controls or marking an application as submitted.
6. To apply, open the employer's application page yourself, complete and submit
   it yourself, then confirm **Mark applied** in the UI. The app does not fill
   forms, submit applications, or send messages.

## Job sources and terms

- **Greenhouse, Lever, Ashby:** public job-board JSON endpoints configured as
  slugs in `config/companies.yaml`. You may optionally use `{slug, name}` YAML
  entries. Only use boards you are authorized to query.
- **Google Jobs:** queried through SerpAPI's Google Jobs engine; configure a
  SerpAPI key. This is a third-party paid API, not direct Google Jobs access.
- **Adzuna:** optional US jobs API; configure both app ID and app key.
- No provider password, LinkedIn credential, or browser session is collected.
  LinkedIn is never scraped. Recruiter names or profile URLs can be shown when
  a source supplies them, and profile URLs may be entered manually.
- Providers have their own terms, quotas, and rate limits. Review those terms
  and set a conservative interval before polling. The default interval is 30
  minutes, with a five-minute minimum interval between manual/scheduled runs.
  Provider errors and unconfigured states are shown in the UI.
- Results are normalized and deduplicated across sources and filtered to US
  jobs by default. Some source records omit country or location detail, so
  verify the work location on the employer's own site.

## Resume tailoring and privacy

Resume tailoring is local-only by default. If OpenAI or Anthropic is
deliberately configured, the selected resume text and job description are sent
to that provider for structured JSON edits. API call logs contain only provider,
model, prompt version, token counts, and timestamp; prompt and resume contents
are not logged. Provider retention and privacy terms still apply.

Generated edits are mapped to existing source lines. The app rejects new
numeric claims and technical skills that do not appear in the base resume.
Keyword gaps are reported but never inserted automatically. The tailored DOCX
starts from the uploaded file and retains its paragraph styles and run fonts;
the accompanying PDF is a plain ATS-friendly text rendering. Review every
change yourself before use. Local keyword coverage is a heuristic, not a
quality or hiring prediction.

The optional video setting accepts a local MP4, MOV, or WebM file (up to 100
MiB) or a hosted URL. A truthful 60-second introduction script is provided as
editable text with a placeholder for a verified achievement. The app does not
create synthetic video. Outreach drafts are capped below 600 characters and
are only copied to the clipboard or opened in a local email composer after
review approval; nothing is sent.

## Data and operations

- SQLite: `data/jobs.sqlite3`
- Original resume uploads: `data/resumes/`
- Tailored DOCX/PDF files: `data/generated/`
- Optional local introduction video: `data/videos/`
- Editable board and profile configuration: `config/companies.yaml` and
  `config/profile.yaml`
- Seed listings: `backend/seed.json`
- Sample structured resume: `samples/structured_base_resume.docx`

Back up the `data/` directory and profile configuration as needed. These files
may contain sensitive personal information; do not commit them or share them.
The default cap is 15 confirmed applications per local calendar day. The cap
can be adjusted in Settings. It applies to explicit user confirmations and is
not an automated throttle for employer submissions.

## Tests and production build

```powershell
cd backend
.venv\Scripts\python.exe -m pytest -q
cd ..\frontend
npm run build
```

On macOS, run `cd backend && .venv/bin/python -m pytest -q`, then
`cd ../frontend && npm run build`.
