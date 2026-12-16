"""LaTeX Renderer, PDF Compiler (tectonic/pdflatex or fpdf2 fallback), and File Manager.

Organizes every tailored application cleanly under:
  {output_dir}/{YYYY-MM}/{Company}/{Job_Title}/
      {Job_Title}_{Candidate_Name}.pdf
      resume.tex
      job_description.txt
      metadata.json
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from fpdf import FPDF
from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = ROOT / "templates"

_TEX_SUBS = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
_TEX_RE = re.compile("|".join(re.escape(k) for k in _TEX_SUBS))


def tex_escape(val: object) -> str:
    s = str(val or "")
    return _TEX_RE.sub(lambda m: _TEX_SUBS[m.group(0)], s)


def sanitize_name(s: str, fallback: str = "Item") -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "", s or "")
    s = re.sub(r"\s+", "_", s.strip())
    s = re.sub(r"_+", "_", s).strip("_.")
    return (s[:70] if s else fallback)


def _latin_safe(s: str) -> str:
    """Replace Unicode dashes/bullets with ASCII/Latin-1 equivalents for core PDF fonts."""
    return (
        str(s or "")
        .replace("\u2014", "-")
        .replace("\u2013", "-")
        .replace("\u2022", "*")
        .replace("\u00b7", "|")
        .encode("latin-1", "replace")
        .decode("latin-1")
    )


def _resolve_projects(tailored: dict, profile: dict) -> list[dict]:
    pmap = {p["id"]: p for p in (profile.get("projects") or [])}
    out = []
    for tp in tailored.get("projects") or []:
        meta = pmap.get(tp.get("project_id"))
        if not meta:
            continue
        out.append({
            "id": meta["id"],
            "name": meta["name"],
            "date": meta.get("date", ""),
            "links": meta.get("links", ""),
            "technologies": meta.get("technologies", []),
            "bullets": tp.get("bullets") or [],
        })
    return out


def render_latex(tailored: dict, profile: dict) -> str:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), autoescape=False)
    env.filters["tex"] = tex_escape
    tpl = env.get_template("resume.tex.j2")

    p = profile.get("personal") or {}
    contact_parts = [x for x in [
        p.get("email"), p.get("phone"), p.get("location"),
        p.get("github"), p.get("linkedin"),
    ] if x]

    return tpl.render(
        personal=p,
        education=profile.get("education") or {},
        tailored=tailored,
        contact_line=" | ".join(contact_parts),
        resolved_projects=_resolve_projects(tailored, profile),
        achievements=profile.get("achievements") or [],
        certifications=profile.get("certifications") or [],
    )


def _compile_tex_binary(tex_source: str, out_pdf: Path) -> bool:
    compiler = shutil.which("tectonic") or shutil.which("pdflatex")
    if not compiler:
        return False
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            tex_file = tmp_dir / "resume.tex"
            tex_file.write_text(tex_source, encoding="utf-8")
            if "tectonic" in compiler.lower():
                cmd = [compiler, str(tex_file), "--outdir", str(tmp_dir)]
            else:
                cmd = [compiler, "-no-shell-escape", "-interaction=nonstopmode",
                       "-output-directory", str(tmp_dir), str(tex_file)]
            proc = subprocess.run(cmd, cwd=tmp, capture_output=True, timeout=25, check=False)
            gen_pdf = tmp_dir / "resume.pdf"
            if proc.returncode == 0 and gen_pdf.exists():
                out_pdf.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(gen_pdf, out_pdf)
                return True
    except Exception:
        return False
    return False


def _render_fpdf(tailored: dict, profile: dict, out_pdf: Path) -> None:
    """Clean, 1-page ATS-readable PDF fallback when LaTeX is not installed."""
    p = profile.get("personal") or {}
    edu = profile.get("education") or {}
    projects = _resolve_projects(tailored, profile)

    pdf = FPDF(format="A4")
    pdf.set_margins(14, 12, 14)
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()

    # Header
    pdf.set_font("Helvetica", "B", 17)
    pdf.cell(0, 7, _latin_safe(p.get("name", "")), ln=1, align="C")
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_text_color(31, 73, 125)
    pdf.cell(0, 5, _latin_safe(tailored.get("headline", "")), ln=1, align="C")
    pdf.set_font("Helvetica", "", 8.5)
    pdf.set_text_color(60, 60, 60)
    contact = " | ".join(x for x in [
        p.get("email"), p.get("phone"), p.get("location"), p.get("github"), p.get("linkedin")
    ] if x)
    if contact:
        pdf.cell(0, 4.5, _latin_safe(contact), ln=1, align="C")
    pdf.ln(2)

    def section(title: str) -> None:
        pdf.set_font("Helvetica", "B", 10.5)
        pdf.set_text_color(31, 73, 125)
        pdf.cell(0, 5.5, _latin_safe(title.upper()), ln=1)
        y = pdf.get_y()
        pdf.set_draw_color(31, 73, 125)
        pdf.line(14, y, 196, y)
        pdf.ln(1.5)
        pdf.set_text_color(20, 20, 20)

    # Summary
    section("Professional Summary")
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "", 9.2)
    pdf.multi_cell(pdf.epw, 4.3, _latin_safe(tailored.get("summary", "")))
    pdf.ln(2)

    # Education
    section("Education")
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "B", 9.5)
    pdf.cell(130, 4.5, _latin_safe(edu.get("college", "")))
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(0, 4.5, _latin_safe(f"{edu.get('start_year', '')} - {edu.get('graduation_year', '')}"), ln=1, align="R")
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "I", 9)
    pdf.cell(0, 4.3, _latin_safe(f"{edu.get('degree', '')} | CGPA: {edu.get('cgpa', '')}"), ln=1)
    pdf.ln(2)

    # Skills
    section("Technical Skills")
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "", 9.2)
    pdf.multi_cell(pdf.epw, 4.3, _latin_safe(", ".join(tailored.get("selected_skills") or [])))
    pdf.ln(2)

    # Projects
    section("Projects")
    for proj in projects:
        pdf.set_x(pdf.l_margin)
        pdf.set_font("Helvetica", "B", 9.5)
        tech_str = ", ".join(proj.get("technologies") or [])
        pdf.cell(145, 4.5, _latin_safe(f"{proj['name']}  ({tech_str})"[:92]))
        pdf.set_font("Helvetica", "I", 8.5)
        pdf.cell(0, 4.5, _latin_safe(proj.get("date", "")), ln=1, align="R")
        pdf.set_font("Helvetica", "", 9)
        for b in proj.get("bullets") or []:
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(pdf.epw, 4.2, _latin_safe(f"  - {b.get('text', '')}"))
        pdf.ln(1.5)

    # Achievements & Certifications
    achs = profile.get("achievements") or []
    certs = profile.get("certifications") or []
    if achs:
        section("Achievements")
        pdf.set_font("Helvetica", "", 8.8)
        for a in achs[:4]:
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(pdf.epw, 4.1, _latin_safe(f"  - {a}"))
        pdf.ln(1.5)
    if certs:
        section("Certifications")
        pdf.set_font("Helvetica", "", 8.8)
        for c in certs[:2]:
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(pdf.epw, 4.1, _latin_safe(f"  - {c}"))

    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(out_pdf))


def build_and_save_resume(job: dict, tailored: dict, profile: dict, analysis: dict, version: int = 1) -> dict:
    """Render .tex, compile .pdf (LaTeX or fpdf2 fallback), and save into structured folder."""
    base_dir = Path((profile.get("settings") or {}).get("output_dir") or (Path.home() / "Documents" / "JobApplications"))
    month_dir = datetime.now(timezone.utc).strftime("%Y-%m")
    company_dir = sanitize_name(job.get("company") or "Company", "Company")
    role_dir = sanitize_name(job.get("title") or "Role", "Role")
    cand_name = sanitize_name((profile.get("personal") or {}).get("name") or "Candidate", "Candidate")

    target_dir = base_dir / month_dir / company_dir / role_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    pdf_filename = f"{role_dir}_{cand_name}.pdf" if version <= 1 else f"{role_dir}_{cand_name}_v{version}.pdf"
    pdf_path = target_dir / pdf_filename
    tex_path = target_dir / "resume.tex"
    jd_path = target_dir / "job_description.txt"
    meta_path = target_dir / "metadata.json"

    tex_source = render_latex(tailored, profile)
    tex_path.write_text(tex_source, encoding="utf-8")
    jd_path.write_text(
        f"Company: {job.get('company', '')}\n"
        f"Title: {job.get('title', '')}\n"
        f"Location: {job.get('location', '')}\n"
        f"URL: {job.get('url', '')}\n\n"
        f"{job.get('description', '')}",
        encoding="utf-8",
    )

    compiled_with = "latex" if _compile_tex_binary(tex_source, pdf_path) else "fpdf2"
    if compiled_with == "fpdf2":
        _render_fpdf(tailored, profile, pdf_path)

    meta = {
        "company": job.get("company"),
        "title": job.get("title"),
        "url": job.get("url"),
        "version": version,
        "compiler": compiled_with,
        "pdf_path": str(pdf_path),
        "tex_path": str(tex_path),
        "eligibility": analysis.get("eligibility"),
        "fit_score": analysis.get("fit_score"),
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    return {
        "pdf_path": str(pdf_path),
        "tex_path": str(tex_path),
        "folder_path": str(target_dir),
        "pdf_filename": pdf_filename,
        "compiler": compiled_with,
        "version": version,
    }
