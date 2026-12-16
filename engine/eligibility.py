"""Deterministic JD Parser & Eligibility Checker.

Extracts graduation batch, experience range, CGPA/percentage cutoffs, and
required/preferred skills from a job description, then evaluates eligibility
deterministically against the candidate's Master Profile.
"""
from __future__ import annotations

import re

from .profile_store import all_verified_skills

SKILL_LEXICON = [
    "Python", "Java", "JavaScript", "TypeScript", "C++", "C#", "Go", "Rust", "SQL",
    "React", "Next.js", "Angular", "Vue", "HTML", "CSS", "Tailwind CSS", "D3.js",
    "Node.js", "Express.js", "FastAPI", "Django", "Flask", "Spring Boot", "REST APIs",
    "GraphQL", "WebSockets", "Server-Sent Events", "JWT", "OAuth 2.0",
    "Playwright", "Selenium", "Cypress", "pytest", "Postman", "API Testing",
    "Unit Testing", "E2E Testing", "Automated Testing", "Manual Testing", "Sanity Testing",
    "Application Monitoring", "SLA", "Debugging",
    "PostgreSQL", "MySQL", "MongoDB", "SQLite", "Supabase", "Redis",
    "Docker", "Kubernetes", "AWS", "Azure", "GCP", "Git", "GitHub Actions", "Linux", "CI/CD",
    "RAG", "ChromaDB", "LangChain", "LLM", "OpenAI", "Gemini", "Ollama", "PyTorch", "TensorFlow",
    "Machine Learning", "Deep Learning", "NLP", "Computer Vision", "Data Analysis", "Power BI", "Excel",
]

_EXP_RANGE_RE = re.compile(r"\b(\d{1,2})\s*[-–—to]+\s*(\d{1,2})\s*(years?|yrs?)\b", re.I)
_EXP_MIN_RE = re.compile(r"\b(\d{1,2})\+?\s*(years?|yrs?)\s+(of\s+)?experience\b", re.I)
_BATCH_RE = re.compile(r"\b(202[2-9])\b")
_CGPA_RE = re.compile(r"(?:cgpa|gpa)\s*(?:of|>=|>|:|minimum|min)?\s*(\d(?:\.\d{1,2})?)", re.I)
_PCT_RE = re.compile(r"(?:10th|12th|class\s*x+|aggregate|minimum|min|percentage)\D{0,18}(\d{2}(?:\.\d{1,2})?)\s*%", re.I)
_DEGREE_RE = re.compile(r"\b(b\.?tech|b\.?e\.?|bachelor|m\.?tech|mca|bca|computer science|information technology|cs|it)\b", re.I)


def extract_jd_info(company: str, title: str, description: str) -> dict:
    text = f"{title or ''}\n{description or ''}"
    low = text.lower()

    # Skills
    found_skills: list[str] = []
    for sk in SKILL_LEXICON:
        pat = rf"\b{re.escape(sk.lower())}\b" if len(sk) <= 4 else re.escape(sk.lower())
        if re.search(pat, low):
            found_skills.append(sk)

    # Experience in months
    exp_min_m = 0
    exp_max_m = 12
    m_range = _EXP_RANGE_RE.search(text)
    if m_range:
        exp_min_m = int(m_range.group(1)) * 12
        exp_max_m = int(m_range.group(2)) * 12
    else:
        m_min = _EXP_MIN_RE.search(text)
        if m_min:
            exp_min_m = int(m_min.group(1)) * 12
            exp_max_m = max(exp_min_m, 12)

    # Graduation years mentioned
    years = sorted({int(y) for y in _BATCH_RE.findall(text) if 2022 <= int(y) <= 2029})

    # CGPA & percentage
    m_cgpa = _CGPA_RE.search(text)
    min_cgpa = float(m_cgpa.group(1)) if m_cgpa else None

    m_pct = _PCT_RE.search(text)
    min_pct = float(m_pct.group(1)) if m_pct else None

    return {
        "company": company or "",
        "job_title": title or "",
        "required_skills": found_skills[:14],
        "preferred_skills": found_skills[14:20],
        "experience_min_months": exp_min_m,
        "experience_max_months": exp_max_m,
        "minimum_cgpa": min_cgpa,
        "minimum_percentage": min_pct,
        "graduation_years": years or None,
        "mentions_degree": bool(_DEGREE_RE.search(text)),
    }


def check_eligibility(jd_info: dict, profile: dict) -> dict:
    edu = profile.get("education") or {}
    grad_year = edu.get("graduation_year")
    cgpa = edu.get("cgpa")
    c12 = edu.get("class_12")
    c10 = edu.get("class_10")

    checks: list[dict] = []
    status = "eligible"  # eligible | needs_verification | ineligible

    # 1. Degree
    deg = edu.get("degree") or "B.Tech IT"
    checks.append({"status": "pass", "label": deg})

    # 2. Experience
    exp_min = jd_info.get("experience_min_months") or 0
    if exp_min >= 24:
        status = "ineligible"
        checks.append({"status": "fail", "label": f"Requires {exp_min // 12}+ years experience"})
    elif exp_min > 0:
        if status == "eligible":
            status = "needs_verification"
        checks.append({"status": "warn", "label": f"Mentions {exp_min // 12}+ yr experience"})
    else:
        checks.append({"status": "pass", "label": "Fresher / 0–1 yrs"})

    # 3. Graduation batch
    years = jd_info.get("graduation_years")
    if years and grad_year:
        if grad_year in years:
            checks.append({"status": "pass", "label": f"{grad_year} batch accepted"})
        else:
            status = "ineligible"
            checks.append({"status": "fail", "label": f"Requires batch {', '.join(map(str, years))} (yours: {grad_year})"})
    else:
        if status == "eligible":
            status = "needs_verification"
        checks.append({"status": "warn", "label": "Graduation batch unspecified"})

    # 4. CGPA cutoff
    min_cgpa = jd_info.get("minimum_cgpa")
    if min_cgpa is not None and cgpa is not None:
        if cgpa >= min_cgpa:
            checks.append({"status": "pass", "label": f"CGPA {cgpa} >= {min_cgpa}"})
        else:
            status = "ineligible"
            checks.append({"status": "fail", "label": f"Requires CGPA {min_cgpa} (yours: {cgpa})"})

    # 5. Percentage cutoff (Class XII / X)
    min_pct = jd_info.get("minimum_percentage")
    if min_pct is not None and c12 is not None:
        if c12 >= min_pct:
            checks.append({"status": "pass", "label": f"Class XII {c12}% >= {min_pct}%"})
        else:
            status = "ineligible"
            checks.append({"status": "fail", "label": f"Requires {min_pct}% (Class XII: {c12}%)"})

    # 6. Skill-fit & gaps against Master Profile
    verified = all_verified_skills(profile)
    verified_low = {s.lower() for s in verified}
    req = jd_info.get("required_skills") or []
    matched = [s for s in req if s.lower() in verified_low or any(s.lower() in v or v in s.lower() for v in verified_low)]
    gaps = [s for s in req if s not in matched]

    if req:
        fit_score = round((len(matched) / len(req)) * 100)
    else:
        fit_score = 75  # General fresher role without explicit tech stack

    return {
        "eligibility": status,
        "checks": checks,
        "fit_score": fit_score,
        "matched_skills": matched,
        "skill_gaps": gaps,
        "jd_info": jd_info,
    }
