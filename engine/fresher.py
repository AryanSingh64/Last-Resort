"""Fresher / internship classification.

Companies label early-career roles many different ways. This module recognises
the full spread and rejects senior roles that merely share a word.
"""
from __future__ import annotations

import re

# Explicit internship / trainee signals (highest confidence).
INTERN_RE = re.compile(
    r"\b(intern|interns|internship|internships|internee|apprentice|apprenticeship|"
    r"trainee|traineeship|trainees)\b", re.I)

# Other early-career phrasings.
FRESHER_RE = re.compile(r"""(
    \bfreshers?\b | \bfresher\s+hire\b |
    \bnew\s?grad(uate)?s?\b | \brecent\s+grad(uate)?s?\b | \buniversity\s+grad(uate)?s?\b |
    \bgraduate\s+(engineer\s+)?trainee\b | \bgraduate\s+trainee\b |
    \bentry[\s-]?level\b | \bjunior\b | \bjr\.?\b | \bearly[\s-]?career\b |
    \boff[\s-]?campus\b | \bcampus\s+hire\b | \bcampus\s+placement\b |
    \bGET\b | \bSDE[\s-]?0?1\b | \bSDE[\s-]?I\b |
    \b(software\s+|sr\.?\s+)?engineer\s+(i|1)\b | \bdeveloper\s+(i|1)\b |
    \banalyst\s+(i|1)\b |
    \bassociate\s+(analyst|engineer|software|developer|consultant|product\s+manager)\b |
    \bmanagement\s+trainee\b | \bprobationary\s+officer\b | \barticle\s+assistant\b |
    \bgraduate\s+engineer\b | \bgraduate\s+developer\b |
    \b(0|zero)\s*[-–—to]+\s*[12]\s*(years?|yrs?)\b |
    \bno\s+(prior\s+|previous\s+)?experience\b |
    \buniversity\s+graduate\b | \bcampus\b
)""", re.I | re.X)

# Seniority markers that disqualify a title unless it is clearly an internship.
EXCLUDE_RE = re.compile(
    r"\b(senior|sr\.?|principal|staff|lead|leader|head|director|vp|"
    r"vice\s+president|chief|architect|distinguished|expert|manager|"
    r"experienced|specialist|consultant\s+ii|engineer\s+(ii|iii|iv|2|3|4)|"
    r"analyst\s+(ii|iii|2|3)|[2-9]\+?\s*years?)\b", re.I)

# Experience clues found in the description body.
DESC_EXP_RE = re.compile(
    r"(\b0\s*[-–—to]+\s*[12]\s*(years?|yrs?)\b|"
    r"\bfreshers?\b|\bno\s+(prior\s+|previous\s+)?experience\b|"
    r"\b0\s*years?\s+(of\s+)?experience\b|\brecent\s+graduate\b)", re.I)

# Pay-to-apply / classic fake-job markers. These are strong, concrete signals:
# a genuine employer never asks a candidate for money.
SCAM_FLAGS = [
    "registration fee", "registration fees", "pay a fee", "pay the fee",
    "security deposit", "refundable deposit", "training fee", "training fees",
    "application fee", "processing fee", "pay for training", "buy a laptop",
    "purchase laptop", "pay to apply", "investment required", "joining fee",
    "document verification fee", "visa fee", "send money", "send the money",
    "pay via upi", "payment via upi", "gpay", "google pay", "phonepe",
    "paytm number", "bank details", "share your bank", "earn daily",
    "earn money online", "earn from home", "daily payout", "no interview",
    "direct joining", "guaranteed job", "100% job guarantee",
    "work from home data entry", "typing job", "form filling job",
    "captcha job", "ad posting job", "copy paste job", "part time typing",
]

# Titles that are almost always scam / junk listings.
TITLE_SCAM_RE = re.compile(
    r"(\bdata\s*entry\b|\btyping\s+(job|work)\b|\bform\s+filling\b|"
    r"\bcaptcha\b|\bad\s+posting\b|\bcopy\s*paste\b|\bearn\s+(money|daily|from home)\b|"
    r"\bwork\s+from\s+home\b.*\b(earn|daily|typing)\b)", re.I)


def classify(title: str, description: str = "", job_type: str = "") -> dict | None:
    """Return {'level': 'internship'|'fresher', 'reason': ...} or None."""
    t = title if isinstance(title, str) else str(title or "")
    d = description if isinstance(description, str) else str(description or "")
    d = d[:6000]
    jt = job_type if isinstance(job_type, str) else str(job_type or "")
    jt = jt.lower()

    if "intern" in jt or "trainee" in jt:
        return {"level": "internship", "reason": f"job type '{jt}'"}

    if INTERN_RE.search(t):
        return {"level": "internship", "reason": "intern/trainee title"}

    senior = bool(EXCLUDE_RE.search(t))
    if "off-campus" in jt and not senior:
        return {"level": "fresher", "reason": "off-campus / mass hire"}

    if FRESHER_RE.search(t) and not senior:
        return {"level": "fresher", "reason": "fresher title"}

    # Description-based: only when the title is not explicitly senior.
    if not senior and d and DESC_EXP_RE.search(d):
        return {"level": "fresher", "reason": "description: 0-1/0-2 yrs"}

    return None


def scam_signals(text: str, title: str = "") -> list[str]:
    """Return concrete scam markers found in the posting text/title."""
    t = (text or "").lower()
    hits = [f for f in SCAM_FLAGS if f in t]
    m = TITLE_SCAM_RE.search(title or "")
    if m:
        hits.append(f"title: '{m.group(0).strip()}'")
    return list(dict.fromkeys(hits))
