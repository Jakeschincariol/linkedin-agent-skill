import difflib
import json
import re
import uuid
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import httpx
import yaml
from docx import Document
from docx.document import Document as DocumentType
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph as PdfParagraph
from reportlab.platypus import SimpleDocTemplate, Spacer

from . import config
from .schemas import NormalizedJob


PROMPT_VERSION = "resume-tailoring-v1"
ROLE_KEYWORDS = {
    "AI/ML Engineer": ("ai/ml", "ai engineer", "artificial intelligence"),
    "Data Scientist": ("data scientist", "data science", "applied scientist"),
    "Machine Learning Engineer": ("machine learning engineer", "ml engineer", "machine learning"),
    "Data Center Technician": ("data center technician", "datacenter technician", "data centre technician"),
}
TECH_TERMS = {
    "python", "pytorch", "tensorflow", "scikit-learn", "keras", "sql", "spark", "hadoop",
    "aws", "azure", "gcp", "docker", "kubernetes", "linux", "terraform", "airflow",
    "snowflake", "databricks", "pandas", "numpy", "opencv", "transformers", "llm",
    "llms", "rag", "cuda", "git", "tableau", "powerbi", "power bi", "machine learning",
    "deep learning", "data engineering", "etl", "fastapi", "react", "typescript",
}
STOP_WORDS = {
    "about", "across", "after", "also", "and", "are", "as", "at", "be", "because",
    "been", "before", "being", "but", "by", "can", "candidate", "could", "day",
    "development", "do", "each", "engineering", "experience", "for", "from", "great",
    "have", "help", "in", "including", "into", "is", "it", "job", "join", "level",
    "may", "more", "must", "new", "of", "on", "or", "our", "position", "preferred",
    "role", "should", "skill", "skills", "team", "that", "the", "their", "this",
    "to", "use", "using", "we", "what", "will", "with", "you", "your",
}
SECTION_NAMES = {
    "summary", "profile", "experience", "work experience", "employment", "skills",
    "technical skills", "core skills", "education", "projects", "certifications", "publications",
    "awards", "volunteer experience",
}


def _iter_paragraphs(container: DocumentType | _Cell):
    for child in container._element.body.iterchildren() if isinstance(container, DocumentType) else container._tc.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, container)
        elif isinstance(child, CT_Tbl):
            table = Table(child, container)
            for row in table.rows:
                for cell in row.cells:
                    yield from _iter_paragraphs(cell)


def _is_heading(paragraph: Paragraph) -> bool:
    text = paragraph.text.strip().rstrip(":").casefold()
    style = (paragraph.style.name if paragraph.style else "").casefold()
    return style.startswith("heading") or text in SECTION_NAMES


def inspect_docx(path: str | Path) -> dict[str, Any]:
    document = Document(str(path))
    lines = []
    headings = []
    section_order = []
    for index, paragraph in enumerate(_iter_paragraphs(document)):
        text = paragraph.text.strip()
        if not text:
            continue
        is_heading = _is_heading(paragraph)
        if is_heading:
            heading = text.rstrip(":")
            headings.append(heading)
            section_order.append(heading)
        fonts = []
        for run in paragraph.runs:
            if run.text.strip():
                fonts.append(
                    {
                        "name": run.font.name,
                        "size_pt": float(run.font.size.pt) if run.font.size else None,
                        "bold": run.bold,
                        "italic": run.italic,
                    }
                )
        lines.append(
            {
                "line_id": f"line-{index}",
                "text": text,
                "style": paragraph.style.name if paragraph.style else "Normal",
                "is_heading": is_heading,
                "fonts": fonts,
            }
        )
    sections = []
    for section in document.sections:
        sections.append(
            {
                "top_inches": round(section.top_margin.inches, 3),
                "bottom_inches": round(section.bottom_margin.inches, 3),
                "left_inches": round(section.left_margin.inches, 3),
                "right_inches": round(section.right_margin.inches, 3),
            }
        )
    return {
        "lines": lines,
        "headings": headings,
        "section_order": section_order,
        "sections": sections,
        "font_names": sorted(
            {font["name"] for line in lines for font in line["fonts"] if font["name"]}
        ),
        "font_sizes_pt": sorted(
            {font["size_pt"] for line in lines for font in line["fonts"] if font["size_pt"]}
        ),
    }


def classify_role(
    title: str,
    description: str = "",
    configured_roles: list[str] | None = None,
    use_llm_fallback: bool = True,
) -> str | None:
    text = f"{title}\n{description}".casefold()
    roles = configured_roles or list(ROLE_KEYWORDS)
    for role in roles:
        terms = ROLE_KEYWORDS.get(role, (role.casefold(),))
        if any(term in text for term in terms):
            return role
    has_key = (
        config.LLM_PROVIDER == "openai" and bool(config.OPENAI_API_KEY)
    ) or (
        config.LLM_PROVIDER == "anthropic" and bool(config.ANTHROPIC_API_KEY)
    )
    if use_llm_fallback and has_key:
        prompt = json.dumps(
            {
                "task": "Classify the job into exactly one allowed target role, or null if none fit.",
                "allowed_roles": roles,
                "title": title,
                "description": description[:6000],
                "response_schema": {"role": "one allowed role or null"},
            },
            ensure_ascii=False,
        )
        try:
            result, provider, model, input_tokens, output_tokens = _llm_request(
                prompt,
                "Classify a job title and description into one listed role. Return JSON with role as an allowed role or null.",
            )
        except httpx.HTTPError as error:
            raise RuntimeError(f"Configured LLM classification failed ({type(error).__name__}).") from None
        _record_llm_call(provider, model, input_tokens, output_tokens)
        candidate = result.get("role")
        return candidate if candidate in roles else None
    return None


def keyword_report(job_description: str, resume_text: str) -> dict[str, Any]:
    description = job_description.casefold()
    resume = resume_text.casefold()
    # Prefer recognizable technical skills and multiword terms; do not generate or insert them.
    keywords = sorted(
        {
            term for term in TECH_TERMS
            if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", description)
        }
        | {
            word for word in re.findall(r"[a-z][a-z0-9+#.-]{2,}", description)
            if word not in STOP_WORDS
        }
    )
    matched = [
        word for word in keywords
        if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", resume)
    ]
    missing = [word for word in keywords if word not in resume]
    coverage = round(100 * len(matched) / len(keywords), 1) if keywords else 0.0
    return {
        "score": coverage,
        "keywords": keywords,
        "matched": matched,
        "gaps": missing,
        "notice": "Gaps are not added to your resume automatically.",
    }


def _resume_text(inspection: dict[str, Any]) -> str:
    return "\n".join(line["text"] for line in inspection["lines"])


def _validate_llm_edits(payload: dict[str, Any], inspection: dict[str, Any]) -> list[dict[str, str]]:
    if not isinstance(payload, dict):
        raise ValueError("The tailoring response must be a JSON object.")
    source_by_id = {line["line_id"]: line["text"] for line in inspection["lines"]}
    original = _resume_text(inspection).casefold()
    edits = payload.get("edits", [])
    if not isinstance(edits, list):
        raise ValueError("The tailoring response did not contain a valid edits list.")
    valid_edits = []
    used = set()
    for edit in edits:
        if not isinstance(edit, dict):
            raise ValueError("The tailoring response contained an invalid resume edit.")
        line_id = edit.get("source_line_id")
        new_text = str(edit.get("new_text") or "").strip()
        if line_id not in source_by_id or line_id in used or not new_text:
            raise ValueError("The tailoring response referenced an invalid resume line.")
        source_text = source_by_id[line_id]
        old_numbers = set(re.findall(r"\b\d+(?:[.,]\d+)*%?\b", source_text))
        new_numbers = set(re.findall(r"\b\d+(?:[.,]\d+)*%?\b", new_text))
        if not new_numbers.issubset(old_numbers):
            raise ValueError("A proposed bullet added a numeric claim not found in the source resume.")
        for term in TECH_TERMS:
            if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", new_text.casefold()) and not re.search(
                rf"(?<!\w){re.escape(term)}(?!\w)", original
            ):
                raise ValueError("A proposed bullet added a technical skill not found in the source resume.")
        valid_edits.append({"source_line_id": line_id, "old_text": source_text, "new_text": new_text})
        used.add(line_id)
    return valid_edits


def _skill_line_ids(inspection: dict[str, Any]) -> list[str]:
    in_skills = False
    result = []
    for line in inspection["lines"]:
        heading = line["text"].strip().rstrip(":").casefold()
        if line["is_heading"]:
            if in_skills:
                break
            in_skills = heading in {"skills", "technical skills", "core skills"}
            continue
        if in_skills:
            result.append(line["line_id"])
    return result


def _validate_skill_order(payload: dict[str, Any], inspection: dict[str, Any]) -> list[str]:
    requested = payload.get("skills_order", [])
    if not requested:
        return []
    if not isinstance(requested, list) or not all(isinstance(item, str) for item in requested):
        raise ValueError("The tailoring response contained an invalid skill order.")
    existing = _skill_line_ids(inspection)
    if len(existing) < 2 or len(requested) != len(existing) or set(requested) != set(existing):
        raise ValueError("Skill reordering must use every existing skills-section line exactly once.")
    return requested


def _llm_request(
    prompt: str,
    instruction: str = "Return JSON only. Do not invent facts, skills, employers, dates, or metrics. Edit only supplied resume lines.",
) -> tuple[dict[str, Any], str, str, int | None, int | None]:
    provider = config.LLM_PROVIDER
    model = config.LLM_MODEL
    if provider == "openai" and config.OPENAI_API_KEY:
        response = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {config.OPENAI_API_KEY}"},
            json={
                "model": model or "gpt-4o-mini",
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": instruction},
                    {"role": "user", "content": prompt},
                ],
            },
            timeout=60,
        )
        response.raise_for_status()
        data = response.json()
        usage = data.get("usage", {})
        return (
            json.loads(data["choices"][0]["message"]["content"]),
            provider,
            model or "gpt-4o-mini",
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
        )
    if provider == "anthropic" and config.ANTHROPIC_API_KEY:
        model = model or "claude-3-5-haiku-latest"
        response = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": config.ANTHROPIC_API_KEY,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": 3000,
                "system": instruction,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=60,
        )
        response.raise_for_status()
        data = response.json()
        text = "".join(part.get("text", "") for part in data.get("content", []))
        return (
            json.loads(text),
            provider,
            model,
            data.get("usage", {}).get("input_tokens"),
            data.get("usage", {}).get("output_tokens"),
        )
    raise RuntimeError("Resume tailoring is local-only until a supported LLM provider and API key are configured.")


def _record_llm_call(provider: str, model: str, input_tokens: int | None, output_tokens: int | None) -> None:
    from .database import transaction

    with transaction() as connection:
        connection.execute(
            "INSERT INTO llm_call_log(provider, model, prompt_version, input_tokens, output_tokens) VALUES (?, ?, ?, ?, ?)",
            (provider, model, PROMPT_VERSION, input_tokens, output_tokens),
        )


def generate_tailoring(job: NormalizedJob, resume_path: str | Path, target_role: str | None = None):
    config.ensure_directories()
    source_path = Path(resume_path)
    inspection = inspect_docx(source_path)
    original_text = _resume_text(inspection)
    report = keyword_report(job.description, original_text)
    edits: list[dict[str, str]] = []
    skills_order: list[str] = []
    if config.LLM_PROVIDER in {"openai", "anthropic"}:
        prompt = json.dumps(
            {
                "task": "Tailor the supplied resume by rephrasing existing lines and optionally reordering existing lines in the Skills section. Return {edits:[{source_line_id,new_text}],skills_order:[source_line_id,...]}. skills_order must be a permutation of all supplied lines within the existing Skills section, or an empty array. Never add, remove, or alter skills. Do not add job-description keywords or unverified claims. Keep line IDs unchanged. Return no edit if no safe improvement exists.",
                "target_role": target_role or job.title,
                "job_description": job.description,
                "resume_lines": inspection["lines"],
                "keyword_coverage": report,
            },
            ensure_ascii=False,
        )
        try:
            payload, provider, model, input_tokens, output_tokens = _llm_request(prompt)
        except httpx.HTTPError as error:
            raise RuntimeError(f"Configured LLM request failed ({type(error).__name__}); no document was generated.") from None
        _record_llm_call(provider, model, input_tokens, output_tokens)
        edits = _validate_llm_edits(payload, inspection)
        skills_order = _validate_skill_order(payload, inspection)

    destination = config.GENERATED_DIR / f"{_safe_stem(target_role or job.title, job.company)}-{uuid.uuid4().hex[:8]}.docx"
    document = Document(str(source_path))
    paragraphs = list(_iter_paragraphs(document))
    paragraphs_by_id = {}
    for index, paragraph in enumerate(paragraphs):
        if paragraph.text.strip():
            paragraphs_by_id[f"line-{index}"] = paragraph
    for edit in edits:
        paragraph = paragraphs_by_id[edit["source_line_id"]]
        if paragraph.runs:
            paragraph.runs[0].text = edit["new_text"]
            for run in paragraph.runs[1:]:
                run.text = ""
        else:
            paragraph.add_run(edit["new_text"])
    if skills_order:
        skill_paragraphs = [paragraphs_by_id[line_id]._p for line_id in skills_order]
        parents = {id(paragraph.getparent()) for paragraph in skill_paragraphs}
        if len(parents) != 1:
            raise ValueError("Skills cannot be reordered across separate document containers.")
        parent = skill_paragraphs[0].getparent()
        start = min(parent.index(paragraph) for paragraph in skill_paragraphs)
        for paragraph in skill_paragraphs:
            parent.remove(paragraph)
        for offset, paragraph in enumerate(skill_paragraphs):
            parent.insert(start + offset, paragraph)
        edits.append(
            {
                "action": "reorder_skills",
                "source_line_id": ",".join(skills_order),
                "old_text": " | ".join(
                    next(line["text"] for line in inspection["lines"] if line["line_id"] == line_id)
                    for line_id in _skill_line_ids(inspection)
                ),
                "new_text": " | ".join(
                    next(line["text"] for line in inspection["lines"] if line["line_id"] == line_id)
                    for line_id in skills_order
                ),
            }
        )
    document.save(destination)
    pdf_path = destination.with_suffix(".pdf")
    _create_pdf(document, pdf_path)
    after = inspect_docx(destination)
    return {
        "docx_path": str(destination),
        "pdf_path": str(pdf_path),
        "score_report": report,
        "edit_log": edits,
        "diff": "\n".join(
            difflib.unified_diff(
                original_text.splitlines(),
                _resume_text(after).splitlines(),
                fromfile="base resume",
                tofile="tailored resume",
                lineterm="",
            )
        ),
        "inspection": after,
    }


def _safe_stem(role: str, company: str) -> str:
    raw = f"{role}-{company}".casefold()
    return re.sub(r"[^a-z0-9]+", "-", raw).strip("-")[:80] or "tailored-resume"


def _create_pdf(document: DocumentType, destination: Path) -> None:
    styles = getSampleStyleSheet()
    normal = styles["BodyText"]
    normal.fontName = "Helvetica"
    normal.fontSize = 9
    normal.leading = 12
    story = []
    for paragraph in _iter_paragraphs(document):
        text = paragraph.text.strip()
        if not text:
            continue
        style = styles["Heading2"] if _is_heading(paragraph) else normal
        story.append(PdfParagraph(escape(text), style))
        story.append(Spacer(1, 4))
    SimpleDocTemplate(str(destination), pagesize=letter, title="Tailored resume").build(story)


def load_profile(path: str | Path | None = None) -> dict[str, Any]:
    profile_path = Path(path) if path else config.CONFIG_DIR / "profile.yaml"
    if not profile_path.exists():
        return {}
    return yaml.safe_load(profile_path.read_text(encoding="utf-8")) or {}


def outreach_drafts(profile: dict[str, Any], job: NormalizedJob, resume_text: str) -> dict[str, Any]:
    name = str(profile.get("name") or "").strip()
    role = str(profile.get("current_role") or "").strip()
    years = profile.get("years_experience")
    identity = role
    if years:
        identity = f"{years} years of experience"
    if not identity:
        identity = "a professional"
    achievement = next(
        (line.strip() for line in resume_text.splitlines() if re.search(r"\d", line) and len(line.strip()) < 220),
        "",
    )
    proof = f" My relevant work includes: {achievement}" if achievement else ""
    greeting = f"Hi, I'm {name}, {identity} interested in the {job.title} role at {job.company}." if name else (
        f"Hi, I'm {identity} interested in the {job.title} role at {job.company}."
    )
    call = " Would you be open to a brief conversation?"
    variants = {
        "linkedin_note": greeting + proof + call,
        "inmail": greeting + proof + call,
        "email": greeting + proof + call,
    }
    video_url = str(profile.get("video_url") or "").strip()
    if video_url:
        variants = {key: f"{message} Video: {video_url}" for key, message in variants.items()}
    variants = {key: message[:590] for key, message in variants.items()}
    subject = f"{job.title} opportunity at {job.company}"[:120]
    script = (
        f"Hi, I'm {name or 'your name'}. I'm interested in the {job.title} role at {job.company}. "
        "One relevant achievement from my experience is: [briefly describe a verified resume achievement]. "
        "I'd welcome a conversation about the role."
    )
    return {
        "linkedin_note": variants["linkedin_note"],
        "inmail": variants["inmail"],
        "email": {"subject": subject, "body": variants["email"]},
        "video_script_60s": script,
        "video_url": video_url,
    }
