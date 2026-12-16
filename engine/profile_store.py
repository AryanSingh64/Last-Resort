"""Master Profile & Workstation Settings store.

Stores verified personal info, education, skills, projects (with fact IDs),
achievements, certifications, and workstation preferences (output_dir, AI provider).
Never fabricates facts; serves as the single source of truth for resume tailoring.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def _resolve_profile_path() -> Path:
    if os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return Path(tempfile.gettempdir()) / "master_profile.json"
    return DATA / "master_profile.json"


def _default_output_dir() -> str:
    if os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return str(Path(tempfile.gettempdir()) / "JobApplications")
    return str(Path.home() / "Documents" / "JobApplications")


DEFAULT_PROFILE = {
    "personal": {
        "name": "Aryan Pratap Singh",
        "headline": "Software Developer | Web Development & GenAI",
        "location": "Kanpur, India",
        "email": "",
        "phone": "",
        "linkedin": "https://www.linkedin.com/in/aryan64/",
        "github": "https://github.com/AryanSingh64",
        "portfolio": "https://aryans-portfolio-pi.vercel.app/",
    },
    "education": {
        "degree": "B.Tech in Information Technology",
        "short_degree": "B.Tech IT",
        "college": "Pranveer Singh Institute of Technology",
        "location": "Kanpur, India",
        "start_year": 2023,
        "graduation_year": 2027,
        "cgpa": 6.3,
        "class_12": 62.83,
        "class_10": 88.0,
    },
    "skills": {
        "Languages": ["Java", "Python", "TypeScript", "JavaScript", "C++", "SQL"],
        "Frontend": ["React", "Next.js 15", "Tailwind CSS", "HTML", "CSS", "D3.js"],
        "Backend & APIs": ["Node.js", "Express.js", "FastAPI", "REST APIs", "WebSockets", "Server-Sent Events", "JWT", "OAuth 2.0"],
        "Testing & QA": ["Playwright", "pytest", "Postman", "API Testing", "E2E Testing"],
        "AI & ML": ["RAG Pipelines", "ChromaDB", "Sentence Transformers", "OpenAI API", "Gemini API", "Groq", "Ollama"],
        "Databases": ["PostgreSQL", "MongoDB", "MySQL", "Supabase", "SQLite"],
        "Tools & DevOps": ["Docker", "Git", "GitHub Actions", "Linux", "Vercel"],
    },
    "projects": [
        {
            "id": "mirag",
            "name": "Mi:RAG",
            "links": "mirag.me | GitHub",
            "date": "Aug 2026",
            "technologies": ["Python", "FastAPI", "ChromaDB", "Sentence-Transformers", "PyMuPDF", "RapidOCR", "Ollama", "Docker"],
            "tagline": "Ask questions about any PDF document and get accurate AI-generated answers, fully offline",
            "facts": [
                {"id": "mirag_01", "text": "Built a pipeline that reads PDFs (including scanned images via RapidOCR), splits content into chunks, and stores vector embeddings in ChromaDB for grounded local LLM retrieval."},
                {"id": "mirag_02", "text": "Implemented multi-turn conversational retrieval that remembers earlier session questions and rewrites follow-up queries for higher search accuracy."},
                {"id": "mirag_03", "text": "Added citation guardrails so answers are strictly grounded in source text, flagging the user when no confident answer exists."},
                {"id": "mirag_04", "text": "Containerized the full stack with Docker and wrote an automated pytest suite across 6 modules covering ingestion, vector search, API responses, and edge cases."},
            ],
        },
        {
            "id": "gitfixai",
            "name": "GitFixAI",
            "links": "gitfixai.vercel.app | GitHub",
            "date": "Feb 2026",
            "technologies": ["React", "TypeScript", "FastAPI", "WebSockets", "Supabase", "PostgreSQL", "GitHub API", "OpenAI", "Gemini API"],
            "tagline": "Reads a GitHub issue and automatically suggests a ready-to-merge code patch",
            "facts": [
                {"id": "gitfix_01", "text": "Built a full-stack web app where developers paste a GitHub issue link and the system analyzes the codebase to generate a code patch in under 45 seconds."},
                {"id": "gitfix_02", "text": "Used WebSockets for real-time defect analysis progress and GitHub OAuth so users can open pull requests directly."},
                {"id": "gitfix_03", "text": "Earned National Semifinalist at Rift Hackathon 2026 among 700+ teams across 4 cities."},
            ],
        },
        {
            "id": "threadline",
            "name": "ThreadLine",
            "links": "thread-line-five.vercel.app | GitHub",
            "date": "Apr 2026",
            "technologies": ["Next.js 15", "TypeScript", "Node.js", "Server-Sent Events", "Groq API", "D3.js", "Playwright", "Tailwind CSS"],
            "tagline": "Search a username across 150+ websites concurrently and stream results live",
            "facts": [
                {"id": "thread_01", "text": "Built a concurrent backend checking 150+ platforms simultaneously and streaming live responses to the browser via Server-Sent Events (SSE)."},
                {"id": "thread_02", "text": "Added an interactive D3.js relationship graph, Groq AI profile summary, and Playwright end-to-end tests covering major search and failure scenarios."},
            ],
        },
    ],
    "achievements": [
        "National Semifinalist, Rift Hackathon 2026 (Physics Wallah): Top finisher among 700+ teams across 4 cities for GitFixAI.",
        "Top 5%, IntrusionX Hackathon 2026 (GLA University): Ranked 17th out of 354 teams.",
        "Competitive Programming: Solved 150+ problems on LeetCode and GeeksforGeeks.",
        "Chess Event Coordinator: Managed a 600+ participant inter-college tournament end to end.",
    ],
    "certifications": [
        "DeepLearning.AI: Generative AI for Software Development, Agentic AI, Retrieval Augmented Generation (RAG)",
    ],
    "settings": {
        "output_dir": _default_output_dir(),
        "ai_provider": "local",  # local | gemini | openai | ollama
        "ai_model": "",
        "ai_api_key": "",
        "ollama_url": "http://127.0.0.1:11434",
    },
}


def load_profile() -> dict:
    p = _resolve_profile_path()
    if p.exists():
        try:
            saved = json.loads(p.read_text(encoding="utf-8"))
            merged = json.loads(json.dumps(DEFAULT_PROFILE))
            for k in ("personal", "education", "skills", "projects", "achievements", "certifications", "settings"):
                if k in saved and saved[k] is not None:
                    if isinstance(merged[k], dict) and isinstance(saved[k], dict):
                        merged[k].update(saved[k])
                    else:
                        merged[k] = saved[k]
            return merged
        except Exception:
            pass
    return json.loads(json.dumps(DEFAULT_PROFILE))


def save_profile(data: dict) -> dict:
    cur = load_profile()
    for k in ("personal", "education", "skills", "projects", "achievements", "certifications", "settings"):
        if k in data and data[k] is not None:
            if isinstance(cur[k], dict) and isinstance(data[k], dict):
                cur[k].update(data[k])
            else:
                cur[k] = data[k]
    p = _resolve_profile_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cur, indent=2), encoding="utf-8")
    return cur


def all_verified_skills(profile: dict) -> list[str]:
    out: list[str] = []
    for items in (profile.get("skills") or {}).values():
        if isinstance(items, list):
            out.extend(items)
    for proj in profile.get("projects") or []:
        out.extend(proj.get("technologies") or [])
    seen = set()
    uniq = []
    for s in out:
        k = s.strip().lower()
        if k and k not in seen:
            seen.add(k)
            uniq.append(s.strip())
    return uniq
