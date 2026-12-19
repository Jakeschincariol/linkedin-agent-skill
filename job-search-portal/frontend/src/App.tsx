import { FormEvent, useEffect, useMemo, useState } from "react";

type Status =
  | "new"
  | "seen"
  | "saved"
  | "staged"
  | "applied"
  | "responded"
  | "interview"
  | "offer"
  | "rejected";

type ScoreReport = {
  score?: number;
  keywords?: string[];
  matched?: string[];
  gaps?: string[];
  notice?: string;
};

type Outreach = {
  linkedin_note?: string;
  inmail?: string;
  email?: { subject?: string; body?: string };
  video_script_60s?: string;
  video_url?: string;
  [key: string]: unknown;
};

type Tailoring = {
  resume_id: number;
  tailored_path?: string;
  base_path?: string;
  cover_note: string;
  outreach_json: Outreach;
  score_report: ScoreReport;
  base_text?: string;
  tailored_text?: string;
  diff?: string;
};

type Job = {
  id: number;
  title: string;
  company: string;
  location: string;
  country: string;
  remote: string;
  source: string;
  status: Status;
  description: string;
  apply_url: string;
  posted_at: string | null;
  salary_min: number | null;
  salary_max: number | null;
  salary_currency: string | null;
  score?: number | null;
  score_report?: ScoreReport;
  recruiter_name?: string | null;
  recruiter_url?: string | null;
  review_approved?: boolean;
  tailoring?: Tailoring | null;
};

type Resume = {
  id: number;
  name: string;
  target_role: string;
  original_filename: string;
  inspection?: {
    font_names?: string[];
    font_sizes_pt?: number[];
    section_order?: string[];
    sections?: { top_inches: number; bottom_inches: number; left_inches: number; right_inches: number }[];
  };
};
type Profile = {
  name: string;
  email: string;
  phone: string;
  location: string;
  current_role: string;
  years_experience: number;
  linkedin_url: string;
  video_url: string;
  video_file_name?: string;
  target_roles: string[];
};
type Settings = {
  poll_interval_minutes: number;
  daily_application_cap: number;
  llm_provider: string;
  llm_model: string;
  openai_api_key_configured: boolean;
  anthropic_api_key_configured: boolean;
  google_jobs_api_key_configured: boolean;
  adzuna_configured: boolean;
  ats_boards: Record<string, { slug: string; name: string }[]>;
  llm_call_count: number;
};
type Stats = {
  total: number;
  statuses: Record<string, number>;
  applied_today: number;
  daily_cap: number;
  recent_events: { id: number; kind: string; message: string; created_at: string }[];
};
type SourceStatus = { configured: string[]; available: string[]; notice: string };

const EMPTY_PROFILE: Profile = {
  name: "",
  email: "",
  phone: "",
  location: "",
  current_role: "",
  years_experience: 0,
  linkedin_url: "",
  video_url: "",
  target_roles: [
    "AI/ML Engineer",
    "Data Scientist",
    "Machine Learning Engineer",
    "Data Center Technician",
  ],
};

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const body = await response.json();
      detail = body.detail || detail;
    } catch {
      // Use the status text when the server does not return JSON.
    }
    throw new Error(detail);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

function safeWebUrl(value: string | undefined): string | undefined {
  if (!value) return undefined;
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : undefined;
  } catch {
    return undefined;
  }
}

function money(job: Job): string {
  if (job.salary_min == null && job.salary_max == null) return "";
  const currency = job.salary_currency || "USD";
  const low = job.salary_min?.toLocaleString() ?? "";
  const high = job.salary_max?.toLocaleString() ?? "";
  return `${currency} ${low}${low && high ? "–" : ""}${high}`;
}

function dateLabel(value: string | null): string {
  if (!value) return "Date not listed";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString();
}

function App() {
  const [page, setPage] = useState<"jobs" | "review" | "pipeline" | "settings">("jobs");
  const [jobs, setJobs] = useState<Job[]>([]);
  const [allJobs, setAllJobs] = useState<Job[]>([]);
  const [reviewJobs, setReviewJobs] = useState<Job[]>([]);
  const [resumes, setResumes] = useState<Resume[]>([]);
  const [stats, setStats] = useState<Stats>({
    total: 0,
    statuses: {},
    applied_today: 0,
    daily_cap: 15,
    recent_events: [],
  });
  const [settings, setSettings] = useState<Settings | null>(null);
  const [profile, setProfile] = useState<Profile>(EMPTY_PROFILE);
  const [sourceStatus, setSourceStatus] = useState<SourceStatus>({
    configured: [],
    available: [],
    notice: "",
  });
  const [selectedJobId, setSelectedJobId] = useState<number | null>(null);
  const [selectedResumeId, setSelectedResumeId] = useState<number | null>(null);
  const [filters, setFilters] = useState({
    keyword: "",
    role: "",
    source: "",
    remote: "",
    posted_within_days: "",
  });
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const selectedJob = useMemo(
    () => jobs.find((job) => job.id === selectedJobId) ?? null,
    [jobs, selectedJobId],
  );
  const [reviewJobId, setReviewJobId] = useState<number | null>(null);
  const reviewJob = useMemo(
    () => reviewJobs.find((job) => job.id === reviewJobId) ?? reviewJobs[0] ?? null,
    [reviewJobs, reviewJobId],
  );
  const [coverNote, setCoverNote] = useState("");
  const [outreach, setOutreach] = useState<Outreach>({});
  const [reviewHasChanges, setReviewHasChanges] = useState(false);

  const loadAll = async (filterValues = filters) => {
    const params = new URLSearchParams();
    Object.entries(filterValues).forEach(([key, value]) => {
      if (value) params.set(key, value);
    });
    const suffix = params.size ? `?${params.toString()}` : "";
    const [jobRows, allJobRows, reviewRows, statsData, resumeRows, settingsData, profileData, sourcesData] =
      await Promise.all([
        request<Job[]>(`/api/jobs${suffix}`),
        request<Job[]>("/api/jobs"),
        request<Job[]>("/api/review-queue"),
        request<Stats>("/api/stats"),
        request<Resume[]>("/api/resumes"),
        request<Settings>("/api/settings"),
        request<Profile>("/api/profile"),
        request<SourceStatus>("/api/sources"),
      ]);
    setJobs(jobRows);
    setAllJobs(allJobRows);
    setReviewJobs(reviewRows);
    setStats(statsData);
    setResumes(resumeRows);
    setSettings(settingsData);
    setProfile({ ...EMPTY_PROFILE, ...profileData });
    setSourceStatus(sourcesData);
    if (!selectedResumeId && resumeRows.length) setSelectedResumeId(resumeRows[0].id);
  };

  useEffect(() => {
    void loadAll().catch((reason: unknown) =>
      setError(reason instanceof Error ? reason.message : "Could not load the application."),
    );
    const events = new EventSource("/api/events");
    events.addEventListener("activity", () => {
      void loadAll().catch(() => undefined);
    });
    events.addEventListener("counters", () => {
      void request<Stats>("/api/stats").then(setStats).catch(() => undefined);
    });
    return () => events.close();
    // Load once; later refreshes are explicitly triggered by actions and SSE activity.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (reviewJob?.tailoring) {
      setCoverNote(reviewJob.tailoring.cover_note);
      setOutreach(reviewJob.tailoring.outreach_json);
    } else {
      setCoverNote("");
      setOutreach({});
    }
  }, [reviewJobId, reviewJob?.id]);

  const refresh = async (filterValues = filters) => {
    setError("");
    await loadAll(filterValues);
  };

  const perform = async (operation: () => Promise<unknown>, success?: string) => {
    setError("");
    setNotice("");
    setBusy(true);
    try {
      await operation();
      if (success) setNotice(success);
      await refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Action failed.");
    } finally {
      setBusy(false);
    }
  };

  const changeFilter = (key: keyof typeof filters, value: string) => {
    setFilters((current) => ({ ...current, [key]: value }));
  };

  const runPoll = () =>
    perform(
      async () => {
        const result = await request<{ added: number; errors: string[]; throttled?: boolean }>("/api/poll", {
          method: "POST",
        });
        setNotice(result.throttled
          ? result.errors[0] || "Polling is rate-limited; try again shortly."
          : `Polling finished: ${result.added} new jobs.${result.errors.length ? ` ${result.errors.join(" ")}` : ""}`);
      },
    );

  const saveJob = (job: Job) =>
    perform(
      () =>
        request(`/api/jobs/${job.id}/status`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: "saved" }),
        }),
      "Job saved.",
    );

  const stageJob = (job: Job) => {
    if (!selectedResumeId) {
      setPage("settings");
      setError("Upload a base resume before creating a tailored review package.");
      return;
    }
    void perform(
      async () => {
        const result = await request(`/api/jobs/${job.id}/stage`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ resume_id: selectedResumeId }),
        });
        setReviewJobId(job.id);
        setPage("review");
        setNotice("Tailored files are ready for review. Nothing has been submitted.");
        return result;
      },
    );
  };

  const skipJob = (job: Job) => {
    if (!window.confirm(`Skip ${job.title} at ${job.company}?`)) return;
    void perform(
      () => request(`/api/jobs/${job.id}/skip`, { method: "POST" }),
      "Job skipped.",
    );
  };

  const saveReview = async () => {
    if (!reviewJob) return;
    await perform(
      () =>
        request(`/api/jobs/${reviewJob.id}/review`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ cover_note: coverNote, outreach_json: outreach }),
        }),
      "Review edits saved.",
    );
  };

  const approveReview = async () => {
    if (!reviewJob) return;
    if (!window.confirm("Approve this package for your manual review/application? Nothing will be sent or submitted automatically.")) return;
    await perform(
      () =>
        request(`/api/jobs/${reviewJob.id}/approve`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ approved: true }),
        }),
      "Approved for manual use only.",
    );
  };

  const markApplied = async () => {
    if (!reviewJob) return;
    if (!window.confirm("Have you personally submitted this application on the employer's website?")) return;
    await perform(
      () =>
        request(`/api/jobs/${reviewJob.id}/status`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: "applied", user_confirmed: true }),
        }),
      "Marked applied based on your confirmation.",
    );
  };

  const copyText = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setNotice("Copied to clipboard. No message was sent.");
    } catch {
      setError("Clipboard access is unavailable in this browser.");
    }
  };

  const renderJobCard = (job: Job) => (
    <button
      className={`job-card ${selectedJobId === job.id ? "selected" : ""}`}
      key={job.id}
      onClick={() => setSelectedJobId(job.id)}
    >
      <div className="card-heading">
        <strong>{job.title}</strong>
        <span className={`status-tag ${job.status}`}>{job.status}</span>
      </div>
      <span>{job.company}</span>
      <span className="muted">{[job.location, job.remote].filter(Boolean).join(" · ")}</span>
      <span className="muted">{job.source} · {dateLabel(job.posted_at)}</span>
      {money(job) && <span className="salary">{money(job)}</span>}
      {job.score != null && <span className="muted">Keyword coverage: {job.score}%</span>}
    </button>
  );

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark">JS</div>
          <div>
            <h1>Job Search Portal</h1>
            <p>Private, local-first job search workspace</p>
          </div>
        </div>
        <div className="top-actions">
          <span className="live-indicator"><i /> Local and connected</span>
          <button className="button secondary" onClick={() => void runPoll()} disabled={busy}>
            Refresh sources
          </button>
        </div>
      </header>

      <div className="human-banner">
        <strong>Human-in-the-loop:</strong> jobs are collected locally. Resume and outreach packages require your
        review; applications and messages are never submitted automatically.
      </div>

      <nav className="tabs" aria-label="Main navigation">
        {([
          ["jobs", "Find jobs"],
          ["review", `Review queue${reviewJobs.length ? ` (${reviewJobs.length})` : ""}`],
          ["pipeline", "Pipeline"],
          ["settings", "Settings"],
        ] as const).map(([id, label]) => (
          <button key={id} className={page === id ? "active" : ""} onClick={() => setPage(id)}>
            {label}
          </button>
        ))}
      </nav>

      {(error || notice) && (
        <div className={`notice ${error ? "error" : "success"}`} role={error ? "alert" : "status"}>
          <span>{error || notice}</span>
          <button aria-label="Dismiss" onClick={() => { setError(""); setNotice(""); }}>×</button>
        </div>
      )}

      <main>
        {page === "jobs" && (
          <>
            <section className="stats-grid">
              <Stat label="Jobs tracked" value={stats.total} accent="blue" />
              <Stat label="New" value={stats.statuses.new || 0} accent="violet" />
              <Stat label="Staged for review" value={stats.statuses.staged || 0} accent="amber" />
              <Stat label="Applications today" value={`${stats.applied_today} / ${stats.daily_cap}`} accent="green" />
            </section>
            <section className="page-heading">
              <div>
                <h2>Discover opportunities</h2>
                <p>Filter normalized listings from configured job sources.</p>
              </div>
              <span className="source-count">{sourceStatus.configured.length} source(s) configured</span>
            </section>
            <form
              className="filters"
              onSubmit={(event: FormEvent) => {
                event.preventDefault();
                void refresh(filters).catch((reason: unknown) =>
                  setError(reason instanceof Error ? reason.message : "Could not filter jobs."),
                );
              }}
            >
              <label className="search-field">
                <span>Keyword</span>
                <input value={filters.keyword} onChange={(event) => changeFilter("keyword", event.target.value)} placeholder="Title, company, skill..." />
              </label>
              <label>
                <span>Target role</span>
                <select value={filters.role} onChange={(event) => changeFilter("role", event.target.value)}>
                  <option value="">All roles</option>
                  <option>AI/ML Engineer</option>
                  <option>Data Scientist</option>
                  <option>Machine Learning Engineer</option>
                  <option>Data Center Technician</option>
                </select>
              </label>
              <label>
                <span>Source</span>
                <select value={filters.source} onChange={(event) => changeFilter("source", event.target.value)}>
                  <option value="">All sources</option>
                  {sourceStatus.available.map((source) => <option key={source}>{source}</option>)}
                  <option>sample</option>
                </select>
              </label>
              <label>
                <span>Workplace</span>
                <select value={filters.remote} onChange={(event) => changeFilter("remote", event.target.value)}>
                  <option value="">Any</option>
                  <option value="remote">Remote</option>
                  <option value="hybrid">Hybrid</option>
                  <option value="onsite">On-site</option>
                </select>
              </label>
              <label>
                <span>Posted within</span>
                <select value={filters.posted_within_days} onChange={(event) => changeFilter("posted_within_days", event.target.value)}>
                  <option value="">Any time</option>
                  <option value="1">24 hours</option>
                  <option value="7">7 days</option>
                  <option value="30">30 days</option>
                </select>
              </label>
              <button className="button primary" type="submit">Apply filters</button>
            </form>

            <div className="job-layout">
              <section className="job-list" aria-label="Job listings">
                <div className="list-heading"><strong>{jobs.length} opportunities</strong><span>United States</span></div>
                {jobs.length ? jobs.map(renderJobCard) : (
                  <div className="empty-state">
                    <div className="empty-icon">⌕</div>
                    <h3>No matching jobs yet</h3>
                    <p>Configure a public ATS board or optional provider API key, then refresh sources.</p>
                  </div>
                )}
              </section>
              <section className="job-detail">
                {selectedJob ? (
                  <JobDetails
                    job={selectedJob}
                    resumes={resumes}
                    selectedResumeId={selectedResumeId}
                    onResumeChange={setSelectedResumeId}
                    onSave={() => void saveJob(selectedJob)}
                    onStage={() => stageJob(selectedJob)}
                    onSkip={() => skipJob(selectedJob)}
                    onRecruiterSave={(name, url) =>
                      perform(
                        () =>
                          request(`/api/jobs/${selectedJob.id}/recruiter`, {
                            method: "PATCH",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ recruiter_name: name, recruiter_url: url || null }),
                          }),
                        "Manual recruiter details saved.",
                      )
                    }
                    busy={busy}
                  />
                ) : (
                  <div className="detail-placeholder">
                    <div className="empty-icon">↖</div>
                    <h3>Select a listing</h3>
                    <p>Review job details and prepare a tailored package for manual review.</p>
                  </div>
                )}
              </section>
            </div>
            <ActivityFeed events={stats.recent_events} />
          </>
        )}

        {page === "review" && (
          <ReviewPage
            jobs={reviewJobs}
            selected={reviewJob}
            selectedId={reviewJobId}
            onSelect={setReviewJobId}
            coverNote={coverNote}
            setCoverNote={(value) => { setCoverNote(value); setReviewHasChanges(true); }}
            outreach={outreach}
            setOutreach={(value) => { setOutreach(value); setReviewHasChanges(true); }}
            hasChanges={reviewHasChanges}
            setHasChanges={setReviewHasChanges}
            onSave={saveReview}
            onApprove={approveReview}
            onMarkApplied={markApplied}
            onCopy={copyText}
            onSkip={() => reviewJob && skipJob(reviewJob)}
            onRegenerate={() => reviewJob && stageJob(reviewJob)}
            busy={busy}
          />
        )}

        {page === "pipeline" && (
          <Pipeline
            jobs={allJobs}
            onSelect={(job) => { setSelectedJobId(job.id); setPage("jobs"); }}
            onStatusChange={(job, status) => {
              const confirmed = status !== "applied" ||
                (job.review_approved && window.confirm("Have you personally submitted this application?"));
              if (!confirmed) return;
              void perform(
                () =>
                  request(`/api/jobs/${job.id}/status`, {
                    method: "PATCH",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ status, user_confirmed: status === "applied" }),
                  }),
                `Moved to ${status}.`,
              );
            }}
          />
        )}

        {page === "settings" && (
          <SettingsPage
            settings={settings}
            profile={profile}
            resumes={resumes}
            sourceStatus={sourceStatus}
            onProfileChange={setProfile}
            onSettingsSaved={async () => refresh()}
            onProfileSaved={async () => refresh()}
            onResumeAdded={async () => refresh()}
            onVideoSaved={async () => refresh()}
            onError={setError}
            onNotice={setNotice}
          />
        )}
      </main>
      <footer>
        <span>All job and resume data stays in your local data folder unless you explicitly configure an LLM provider.</span>
        <span>Manual application only · No LinkedIn scraping</span>
      </footer>
    </div>
  );
}

function Stat({ label, value, accent }: { label: string; value: string | number; accent: string }) {
  return (
    <div className={`stat-card ${accent}`}>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function JobDetails({
  job,
  resumes,
  selectedResumeId,
  onResumeChange,
  onSave,
  onStage,
  onSkip,
  onRecruiterSave,
  busy,
}: {
  job: Job;
  resumes: Resume[];
  selectedResumeId: number | null;
  onResumeChange: (id: number) => void;
  onSave: () => void;
  onStage: () => void;
  onSkip: () => void;
  onRecruiterSave: (name: string, url: string) => void;
  busy: boolean;
}) {
  const applyUrl = safeWebUrl(job.apply_url);
  const recruiterUrl = safeWebUrl(job.recruiter_url || undefined);
  const report = job.score_report || job.tailoring?.score_report;
  const [recruiterName, setRecruiterName] = useState(job.recruiter_name || "");
  const [manualRecruiterUrl, setManualRecruiterUrl] = useState(job.recruiter_url || "");
  useEffect(() => {
    setRecruiterName(job.recruiter_name || "");
    setManualRecruiterUrl(job.recruiter_url || "");
  }, [job.id, job.recruiter_name, job.recruiter_url]);
  return (
    <div className="detail-content">
      <div className="detail-topline">
        <span className="source-badge">{job.source}</span>
        <span className={`status-tag ${job.status}`}>{job.status}</span>
      </div>
      <h2>{job.title}</h2>
      <h3>{job.company}</h3>
      <div className="detail-meta">
        <span>⌖ {job.location || "Location not listed"}</span>
        <span>◷ {job.remote}</span>
        <span>▤ {dateLabel(job.posted_at)}</span>
        {money(job) && <span>◉ {money(job)}</span>}
      </div>
      <div className="detail-actions">
        {applyUrl && job.review_approved && <a className="button primary" href={applyUrl} target="_blank" rel="noreferrer">Open application</a>}
        <button className="button secondary" onClick={onSave} disabled={busy}>Save</button>
        <button className="button secondary" onClick={onSkip} disabled={busy}>Skip</button>
      </div>
      {!job.review_approved && <p className="manual-note">Employer links are available after you review and approve a staged package.</p>}
      <div className="stage-box">
        <label>
          <span>Base resume</span>
          <select
            value={selectedResumeId ?? ""}
            onChange={(event) => onResumeChange(Number(event.target.value))}
            disabled={!resumes.length}
          >
            {!resumes.length && <option value="">Add a resume in Settings</option>}
            {resumes.map((resume) => (
              <option value={resume.id} key={resume.id}>{resume.name} · {resume.target_role}</option>
            ))}
          </select>
        </label>
        <button className="button accent-button" onClick={onStage} disabled={busy || !resumes.length}>Prepare for review</button>
      </div>
      <div className="recruiter-editor">
        <div className="form-grid">
          <label><span>Recruiter name (if known)</span><input value={recruiterName} onChange={(event) => setRecruiterName(event.target.value)} placeholder="Enter manually" /></label>
          <label><span>Recruiter profile URL (manual only)</span><input value={manualRecruiterUrl} onChange={(event) => setManualRecruiterUrl(event.target.value)} placeholder="https://..." /></label>
        </div>
        <div className="recruiter-actions">
          <button className="button mini secondary" onClick={() => onRecruiterSave(recruiterName, manualRecruiterUrl)} disabled={busy}>Save recruiter details</button>
          {recruiterUrl && <a href={recruiterUrl} target="_blank" rel="noreferrer">Open recruiter profile</a>}
        </div>
        <small>Enter any recruiter details yourself; this app does not search or scrape LinkedIn.</small>
      </div>
      <section className="detail-section">
        <h4>Job description</h4>
        <p className="job-description">{job.description || "No description was provided by the source."}</p>
      </section>
      {report && (
        <KeywordReport report={report} />
      )}
      {job.tailoring?.diff && (
        <section className="detail-section">
          <h4>Resume change preview</h4>
          <pre className="diff-block">{job.tailoring.diff}</pre>
        </section>
      )}
    </div>
  );
}

function KeywordReport({ report }: { report: ScoreReport }) {
  return (
    <section className="detail-section score-panel">
      <div className="score-head">
        <div><h4>Local keyword coverage</h4><p>Unmatched terms are never inserted automatically.</p></div>
        <strong>{report.score ?? 0}%</strong>
      </div>
      <div className="score-meter"><span style={{ width: `${Math.min(100, report.score ?? 0)}%` }} /></div>
      <div className="keyword-columns">
        <div><b>Matched ({report.matched?.length ?? 0})</b><div>{(report.matched || []).map((word) => <span className="keyword good" key={word}>{word}</span>)}</div></div>
        <div><b>Gaps ({report.gaps?.length ?? 0})</b><div>{(report.gaps || []).map((word) => <span className="keyword gap" key={word}>{word}</span>)}</div></div>
      </div>
    </section>
  );
}

function ActivityFeed({ events }: { events: Stats["recent_events"] }) {
  return (
    <section className="activity-feed">
      <div className="section-title"><h3>Recent activity</h3><span>Live updates</span></div>
      {events.length ? events.slice(0, 6).map((event) => (
        <div className="activity-row" key={event.id}>
          <i className={`event-dot ${event.kind}`} />
          <span>{event.message}</span>
          <time>{new Date(event.created_at + "Z").toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time>
        </div>
      )) : <p className="muted">No activity yet. A sample listing is available to explore the workflow.</p>}
    </section>
  );
}

function ReviewPage({
  jobs,
  selected,
  selectedId,
  onSelect,
  coverNote,
  setCoverNote,
  outreach,
  setOutreach,
  hasChanges,
  setHasChanges,
  onSave,
  onApprove,
  onMarkApplied,
  onCopy,
  onSkip,
  onRegenerate,
  busy,
}: {
  jobs: Job[];
  selected: Job | null;
  selectedId: number | null;
  onSelect: (id: number) => void;
  coverNote: string;
  setCoverNote: (value: string) => void;
  outreach: Outreach;
  setOutreach: (value: Outreach) => void;
  hasChanges: boolean;
  setHasChanges: (value: boolean) => void;
  onSave: () => Promise<void>;
  onApprove: () => Promise<void>;
  onMarkApplied: () => Promise<void>;
  onCopy: (text: string) => void;
  onSkip: () => void;
  onRegenerate: () => void;
  busy: boolean;
}) {
  const email = outreach.email && typeof outreach.email === "object" ? outreach.email : {};
  const updateOutreach = (key: string, value: string) => setOutreach({ ...outreach, [key]: value });
  const updateEmail = (key: "subject" | "body", value: string) =>
    setOutreach({ ...outreach, email: { ...email, [key]: value } });
  const applyUrl = safeWebUrl(selected?.apply_url);
  const approved = !!selected?.review_approved && !hasChanges;

  useEffect(() => {
    setHasChanges(false);
  }, [selected?.id, selected?.review_approved, selected?.tailoring?.cover_note, setHasChanges]);

  return (
    <div className="review-page">
      <section className="page-heading">
        <div><h2>Review queue</h2><p>Check every file and message before manually using it.</p></div>
        <span className="source-count">{jobs.length} staged</span>
      </section>
      {!jobs.length ? (
        <div className="empty-state large">
          <div className="empty-icon">✓</div><h3>Nothing waiting for review</h3>
          <p>Prepare a job from Find jobs to create a resume, cover note, and outreach package.</p>
        </div>
      ) : (
        <div className="review-layout">
          <aside className="review-list">
            {jobs.map((job) => (
              <button
                className={`review-item ${selected?.id === job.id || selectedId === job.id ? "selected" : ""}`}
                key={job.id}
                onClick={() => onSelect(job.id)}
              >
                <strong>{job.title}</strong><span>{job.company}</span><small>{job.location}</small>
                {job.review_approved && <em>Approved for manual use</em>}
              </button>
            ))}
          </aside>
          {selected ? (
            <section className="review-content">
              <div className="review-title">
                <div><span className="eyebrow">PACKAGE REVIEW</span><h2>{selected.title}</h2><p>{selected.company} · {selected.location}</p></div>
                <span className={`approval-pill ${approved ? "approved" : ""}`}>{approved ? "Approved" : "Needs your approval"}</span>
              </div>
              <div className="review-summary">
                <KeywordReport report={selected.tailoring?.score_report || selected.score_report || {}} />
                <div className="files-card">
                  <h3>Tailored files</h3>
                  <div className="file-links">
                    <a href={`/api/jobs/${selected.id}/documents/docx`}>Download DOCX ↗</a>
                    <a href={`/api/jobs/${selected.id}/documents/pdf`}>Download PDF ↗</a>
                  </div>
                  {selected.tailoring?.tailored_path && (
                    <div className="local-paths">
                      <span><b>Original:</b> {selected.tailoring.base_path}</span>
                      <span><b>Tailored:</b> {selected.tailoring.tailored_path}</span>
                    </div>
                  )}
                  <p>Check the resume against the source before applying.</p>
                </div>
              </div>
              <section className="detail-section">
                <div className="section-title"><h3>Resume comparison</h3><span>Base and tailored text</span></div>
                <div className="comparison">
                  <div><h4>Base resume</h4><pre>{selected.tailoring?.base_text || "Source resume text is unavailable."}</pre></div>
                  <div><h4>Tailored resume</h4><pre>{selected.tailoring?.tailored_text || "No rewritten text. Original wording and formatting were preserved."}</pre></div>
                </div>
                {selected.tailoring?.diff && <details className="unified-diff"><summary>Show line diff</summary><pre>{selected.tailoring.diff}</pre></details>}
              </section>
              <label className="editor-field">
                <span>Cover note <small>{coverNote.length}/2000</small></span>
                <textarea maxLength={2000} rows={4} value={coverNote} onChange={(event) => { setCoverNote(event.target.value); setHasChanges(true); }} />
                <button className="button mini secondary" type="button" disabled={!approved || !coverNote} onClick={() => onCopy(coverNote)}>
                  {approved ? "Copy cover note" : "Approve package to copy"}
                </button>
              </label>
              <section className="outreach-section">
                <div className="section-title"><h3>Outreach drafts</h3><span>Copy or open a mail draft; nothing sends automatically.</span></div>
                <DraftEditor
                  label="LinkedIn note"
                  value={String(outreach.linkedin_note || "")}
                  max={590}
                  approved={approved}
                  onChange={(value) => { updateOutreach("linkedin_note", value); setHasChanges(true); }}
                  onCopy={() => onCopy(String(outreach.linkedin_note || ""))}
                />
                <DraftEditor
                  label="InMail"
                  value={String(outreach.inmail || "")}
                  max={590}
                  approved={approved}
                  onChange={(value) => { updateOutreach("inmail", value); setHasChanges(true); }}
                  onCopy={() => onCopy(String(outreach.inmail || ""))}
                />
                <label className="editor-field">
                <span>Email subject</span>
                <input value={String(email.subject || "")} onChange={(event) => { updateEmail("subject", event.target.value); setHasChanges(true); }} />
                </label>
                <DraftEditor
                  label="Email"
                  value={String(email.body || "")}
                  max={590}
                  approved={approved}
                  onChange={(value) => { updateEmail("body", value); setHasChanges(true); }}
                  onCopy={() => onCopy(String(email.body || ""))}
                />
                {approved && (
                  <a
                    className="button secondary mailto-link"
                    href={`mailto:?subject=${encodeURIComponent(String(email.subject || ""))}&body=${encodeURIComponent(String(email.body || ""))}`}
                  >
                    Open email draft
                  </a>
                )}
                {outreach.video_script_60s && (
                  <label className="editor-field">
                    <span>Optional 60-second introduction script</span>
                    <textarea rows={4} readOnly value={String(outreach.video_script_60s)} />
                  </label>
                )}
              </section>
              <div className="review-actions">
                <button className="button secondary" onClick={() => void onSave()} disabled={busy}>Save edits</button>
                <button className="button secondary" onClick={() => { if (!hasChanges || window.confirm("Discard unsaved review edits and regenerate?")) onRegenerate(); }} disabled={busy}>Regenerate from base</button>
                <button className="button secondary danger-text" onClick={onSkip} disabled={busy}>Skip</button>
                {!approved ? (
                  <button className="button primary" onClick={() => void onApprove()} disabled={busy || hasChanges}>Approve for manual use</button>
                ) : (
                  <>
                    {applyUrl && <a className="button primary" href={applyUrl} target="_blank" rel="noreferrer">Open employer application</a>}
                    <button className="button accent-button" onClick={() => void onMarkApplied()} disabled={busy}>Mark applied…</button>
                  </>
                )}
              </div>
              {hasChanges && <p className="approval-reminder">Save your edits first; saving resets approval so you can explicitly approve the updated text.</p>}
              <p className="manual-note">The employer’s site opens in your browser. This app never fills forms or submits applications.</p>
            </section>
          ) : null}
        </div>
      )}
    </div>
  );
}

function DraftEditor({
  label,
  value,
  max,
  approved,
  onChange,
  onCopy,
}: {
  label: string;
  value: string;
  max: number;
  approved: boolean;
  onChange: (value: string) => void;
  onCopy: () => void;
}) {
  return (
    <label className="editor-field">
      <span>{label} <small>{value.length}/{max} characters</small></span>
      <textarea maxLength={max} rows={3} value={value} onChange={(event) => onChange(event.target.value)} />
      <button className="button mini secondary" type="button" disabled={!approved || !value} onClick={onCopy}>
        {approved ? "Copy draft" : "Approve package to copy"}
      </button>
    </label>
  );
}

function Pipeline({
  jobs,
  onSelect,
  onStatusChange,
}: {
  jobs: Job[];
  onSelect: (job: Job) => void;
  onStatusChange: (job: Job, status: Status) => void;
}) {
  const lanes: { status: Status[]; label: string }[] = [
    { status: ["new", "seen", "saved"], label: "Found" },
    { status: ["staged"], label: "Staged" },
    { status: ["applied"], label: "Applied" },
    { status: ["responded"], label: "Responded" },
    { status: ["interview"], label: "Interview" },
    { status: ["offer"], label: "Offer" },
    { status: ["rejected"], label: "Rejected" },
  ];
  return (
    <section className="pipeline-page">
      <div className="page-heading"><div><h2>Application pipeline</h2><p>Track progress without automating any employer-site activity.</p></div></div>
      <div className="kanban">
        {lanes.map((lane) => {
          const items = jobs.filter((job) => lane.status.includes(job.status));
          return (
            <div className="lane" key={lane.label}>
              <div className="lane-title"><strong>{lane.label}</strong><span>{items.length}</span></div>
              {items.map((job) => (
                <div className="pipeline-card" key={job.id}>
                  <button className="pipeline-card-open" onClick={() => onSelect(job)}>
                    <strong>{job.title}</strong><span>{job.company}</span><small>{job.location}</small>
                  </button>
                  {job.review_approved && <em>Approved</em>}
                  <select
                    aria-label={`Move ${job.title} to another pipeline stage`}
                    value={job.status}
                    onChange={(event) => onStatusChange(job, event.target.value as Status)}
                  >
                    {(["new", "seen", "saved", "staged", "applied", "responded", "interview", "offer", "rejected"] as Status[]).map((status) => (
                      <option key={status} value={status} disabled={status === "applied" && !job.review_approved}>
                        {status[0].toUpperCase() + status.slice(1)}
                      </option>
                    ))}
                  </select>
                </div>
              ))}
              {!items.length && <p className="lane-empty">No jobs</p>}
            </div>
          );
        })}
      </div>
    </section>
  );
}

function SettingsPage({
  settings,
  profile,
  resumes,
  sourceStatus,
  onProfileChange,
  onSettingsSaved,
  onProfileSaved,
  onResumeAdded,
  onVideoSaved,
  onError,
  onNotice,
}: {
  settings: Settings | null;
  profile: Profile;
  resumes: Resume[];
  sourceStatus: SourceStatus;
  onProfileChange: (profile: Profile) => void;
  onSettingsSaved: () => Promise<void>;
  onProfileSaved: () => Promise<void>;
  onResumeAdded: () => Promise<void>;
  onVideoSaved: () => Promise<void>;
  onError: (message: string) => void;
  onNotice: (message: string) => void;
}) {
  const [pollMinutes, setPollMinutes] = useState(30);
  const [dailyCap, setDailyCap] = useState(15);
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [apiKeys, setApiKeys] = useState({
    openai_api_key: "",
    anthropic_api_key: "",
    google_jobs_api_key: "",
    adzuna_app_id: "",
    adzuna_app_key: "",
  });
  const [clearKeys, setClearKeys] = useState<string[]>([]);
  const [resumeName, setResumeName] = useState("");
  const [targetRole, setTargetRole] = useState("Machine Learning Engineer");
  const [resumeFile, setResumeFile] = useState<File | null>(null);
  const [localVideo, setLocalVideo] = useState<File | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!settings) return;
    setPollMinutes(settings.poll_interval_minutes);
    setDailyCap(settings.daily_application_cap);
    setProvider(settings.llm_provider);
    setModel(settings.llm_model);
  }, [settings]);

  const setProfileField = <K extends keyof Profile>(key: K, value: Profile[K]) =>
    onProfileChange({ ...profile, [key]: value });

  const saveSettings = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    onError("");
    const body: Record<string, string | number> = {
      poll_interval_minutes: Number(pollMinutes),
      daily_application_cap: Number(dailyCap),
      llm_provider: provider,
      llm_model: model,
    };
    Object.entries(apiKeys).forEach(([key, value]) => {
      if (value) body[key] = value;
      else if (clearKeys.includes(key)) body[key] = "";
    });
    try {
      await request("/api/settings", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      setApiKeys({ openai_api_key: "", anthropic_api_key: "", google_jobs_api_key: "", adzuna_app_id: "", adzuna_app_key: "" });
      setClearKeys([]);
      onNotice("Settings saved locally. Secret values are never returned by the API.");
      await onSettingsSaved();
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : "Could not save settings.");
    } finally {
      setSaving(false);
    }
  };

  const saveProfile = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    onError("");
    try {
      const { video_file_name: _videoFileName, ...savedProfile } = profile;
      await request("/api/profile", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ profile: savedProfile }),
      });
      onNotice("Profile saved to config/profile.yaml.");
      await onProfileSaved();
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : "Could not save profile.");
    } finally {
      setSaving(false);
    }
  };

  const uploadResume = async (event: FormEvent) => {
    event.preventDefault();
    if (!resumeFile) {
      onError("Choose a DOCX resume first.");
      return;
    }
    setSaving(true);
    onError("");
    const form = new FormData();
    form.set("file", resumeFile);
    try {
      const params = new URLSearchParams({ name: resumeName, target_role: targetRole });
      await request(`/api/resumes?${params}`, { method: "POST", body: form });
      setResumeFile(null);
      setResumeName("");
      onNotice("Base resume uploaded and inspected.");
      await onResumeAdded();
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : "Could not upload resume.");
    } finally {
      setSaving(false);
    }
  };

  const uploadVideo = async (event: FormEvent) => {
    event.preventDefault();
    if (!localVideo) {
      onError("Choose an MP4, MOV, or WebM video file.");
      return;
    }
    const form = new FormData();
    form.set("file", localVideo);
    try {
      await request("/api/profile/video", { method: "POST", body: form });
      onNotice("Local video saved. It will not be sent automatically.");
      await onVideoSaved();
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : "Could not save video.");
    }
  };

  const keyField = (label: string, key: keyof typeof apiKeys, configured: boolean) => (
    <label className="settings-field">
      <span>{label}</span>
      <input
        type="password"
        autoComplete="new-password"
        placeholder={configured ? "Configured · enter to replace" : "Not configured"}
        value={apiKeys[key]}
        onChange={(event) => setApiKeys({ ...apiKeys, [key]: event.target.value })}
      />
      {configured && (
        <span className="clear-secret">
          <input
            type="checkbox"
            checked={clearKeys.includes(key)}
            onChange={(event) => setClearKeys(event.target.checked ? [...clearKeys, key] : clearKeys.filter((item) => item !== key))}
          />
          Remove saved key
        </span>
      )}
    </label>
  );

  return (
    <section className="settings-page">
      <div className="page-heading"><div><h2>Settings & profile</h2><p>Control local storage, provider configuration, and your verified background.</p></div></div>
      <div className="settings-grid">
        <form className="settings-card" onSubmit={(event) => void saveSettings(event)}>
          <div className="section-title"><div><h3>Job sources and safety</h3><p>Polling is limited to configured sources.</p></div></div>
          <label className="settings-field"><span>Poll every (minutes)</span><input type="number" min={5} max={1440} value={pollMinutes} onChange={(event) => setPollMinutes(Number(event.target.value))} /></label>
          <label className="settings-field"><span>Daily application cap</span><input type="number" min={1} max={1000} value={dailyCap} onChange={(event) => setDailyCap(Number(event.target.value))} /></label>
          <p className="small-note">This cap applies when you confirm a manually submitted application. The app does not apply on your behalf.</p>
          <div className="provider-settings">
            <h4>Google Jobs (SerpAPI)</h4>
            {keyField("API key", "google_jobs_api_key", !!settings?.google_jobs_api_key_configured)}
            <h4>Adzuna (optional)</h4>
            {keyField("App ID", "adzuna_app_id", !!settings?.adzuna_configured)}
            {keyField("App key", "adzuna_app_key", !!settings?.adzuna_configured)}
          </div>
          <div className="provider-settings">
            <h4>Structured resume tailoring (optional)</h4>
            <label className="settings-field"><span>LLM provider</span><select value={provider} onChange={(event) => setProvider(event.target.value)}><option value="">Local only (no LLM)</option><option value="openai">OpenAI</option><option value="anthropic">Anthropic</option></select></label>
            <label className="settings-field"><span>Model ID</span><input value={model} onChange={(event) => setModel(event.target.value)} placeholder="Provider default" /></label>
            {keyField("OpenAI API key", "openai_api_key", !!settings?.openai_api_key_configured)}
            {keyField("Anthropic API key", "anthropic_api_key", !!settings?.anthropic_api_key_configured)}
            <p className="small-note">Only when configured, resume text and job descriptions are sent to that provider. Calls log provider/model, prompt version, and token counts only.</p>
          </div>
          <div className="provider-settings">
            <h4>Public ATS boards</h4>
            <p className="small-note">Edit <code>config/companies.yaml</code> to add Greenhouse, Lever, or Ashby board slugs. Follow provider terms and rate limits.</p>
            <SourceList configured={sourceStatus.configured} available={sourceStatus.available} />
          </div>
          <button className="button primary" disabled={saving}>Save settings</button>
        </form>

        <div className="settings-stack">
          <form className="settings-card" onSubmit={(event) => void saveProfile(event)}>
            <div className="section-title"><div><h3>Personal profile</h3><p>Used only for truthful, local outreach drafts.</p></div></div>
            <div className="form-grid">
              <label className="settings-field"><span>Name</span><input value={profile.name} onChange={(event) => setProfileField("name", event.target.value)} /></label>
              <label className="settings-field"><span>Email</span><input type="email" value={profile.email} onChange={(event) => setProfileField("email", event.target.value)} /></label>
              <label className="settings-field"><span>Phone</span><input value={profile.phone} onChange={(event) => setProfileField("phone", event.target.value)} /></label>
              <label className="settings-field"><span>Location</span><input value={profile.location} onChange={(event) => setProfileField("location", event.target.value)} /></label>
              <label className="settings-field"><span>Current role</span><input value={profile.current_role} onChange={(event) => setProfileField("current_role", event.target.value)} /></label>
              <label className="settings-field"><span>Years of experience</span><input type="number" min="0" step="0.5" value={profile.years_experience} onChange={(event) => setProfileField("years_experience", Number(event.target.value))} /></label>
              <label className="settings-field"><span>LinkedIn profile URL (manual only)</span><input type="url" value={profile.linkedin_url} onChange={(event) => setProfileField("linkedin_url", event.target.value)} /></label>
              <label className="settings-field"><span>Hosted video URL (optional)</span><input type="url" value={profile.video_url} onChange={(event) => setProfileField("video_url", event.target.value)} /></label>
            </div>
            <label className="settings-field"><span>Target roles (one per line)</span><textarea rows={4} value={profile.target_roles.join("\n")} onChange={(event) => setProfileField("target_roles", event.target.value.split("\n").map((role) => role.trim()).filter(Boolean))} /></label>
            <button className="button primary" disabled={saving}>Save profile</button>
          </form>

          <div className="settings-card">
            <div className="section-title"><div><h3>Base-resume library</h3><p>Upload .docx files to keep original formatting.</p></div><a className="text-link" href="/api/sample-resume">Download sample DOCX</a></div>
            <form onSubmit={(event) => void uploadResume(event)} className="upload-row">
              <label className="settings-field"><span>Resume label</span><input value={resumeName} onChange={(event) => setResumeName(event.target.value)} placeholder="e.g. Data Scientist" /></label>
              <label className="settings-field"><span>Target role</span><input value={targetRole} onChange={(event) => setTargetRole(event.target.value)} /></label>
              <label className="settings-field"><span>DOCX file (12 MiB max)</span><input type="file" accept=".docx" onChange={(event) => setResumeFile(event.target.files?.[0] || null)} /></label>
              <button className="button secondary" disabled={saving || !resumeFile}>Upload and inspect</button>
            </form>
            <div className="resume-list">
              {resumes.length ? resumes.map((resume) => (
                <details className="resume-inspection" key={resume.id}>
                  <summary className="resume-row">
                    <span className="file-icon">DOCX</span><div><strong>{resume.name}</strong><small>{resume.target_role} · {resume.original_filename}</small></div><a href={`/api/resumes/${resume.id}/document`}>Download original</a>
                  </summary>
                  <div className="inspection-details">
                    <span><b>Fonts:</b> {resume.inspection?.font_names?.join(", ") || "Not detected"}</span>
                    <span><b>Sizes:</b> {resume.inspection?.font_sizes_pt?.map((size) => `${size} pt`).join(", ") || "Not detected"}</span>
                    <span><b>Sections:</b> {resume.inspection?.section_order?.join(" → ") || "Not detected"}</span>
                    {resume.inspection?.sections?.[0] && <span><b>Margins (in):</b> top {resume.inspection.sections[0].top_inches}, right {resume.inspection.sections[0].right_inches}, bottom {resume.inspection.sections[0].bottom_inches}, left {resume.inspection.sections[0].left_inches}</span>}
                  </div>
                </details>
              )) : <p className="muted">No base resumes uploaded.</p>}
            </div>
          </div>

          <div className="settings-card">
            <div className="section-title"><div><h3>Video introduction</h3><p>Optional local media or a hosted link; no synthetic video is generated.</p></div></div>
            <form className="upload-row" onSubmit={(event) => void uploadVideo(event)}>
              <label className="settings-field"><span>Upload local video (MP4, MOV, WebM; 100 MiB max)</span><input type="file" accept="video/mp4,video/quicktime,video/webm" onChange={(event) => setLocalVideo(event.target.files?.[0] || null)} /></label>
              <button className="button secondary" disabled={!localVideo}>Save local video</button>
            </form>
            {profile.video_file_name && <div className="local-video"><p>Saved locally: {profile.video_file_name}</p><video controls preload="metadata" src="/api/profile/video" /></div>}
          </div>

          <div className="privacy-card">
            <strong>Local privacy</strong>
            <p>SQLite, uploads, and generated files stay in <code>data/</code>. Optional LLM requests include your selected resume and job description; keys are stored locally and redacted in the UI.</p>
          </div>
        </div>
      </div>
    </section>
  );
}

function SourceList({ configured, available }: { configured: string[]; available: string[] }) {
  return (
    <div className="source-list">
      {available.map((source) => (
        <div key={source}><span className={configured.includes(source) ? "source-state on" : "source-state"} />{source}<small>{configured.includes(source) ? "configured" : "not configured"}</small></div>
      ))}
    </div>
  );
}

export default App;
