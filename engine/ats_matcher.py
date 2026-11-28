"""Non-AI, zero-API ATS Resume-to-Job Matching Engine.

Implements the standard open-source Lexical Information Retrieval ATS stack:
  1. Text normalization & stopword filtering (with tech token preservation)
  2. Unigram + Bigram TF-IDF with Cosine Similarity
  3. Okapi BM25 relevance scoring (length-normalized to prevent keyword stuffing)
  4. Exact skill/keyword overlap & missing-keyword extraction

Zero external LLM or paid APIs required; runs 100% locally in milliseconds.
"""
from __future__ import annotations

import math
import re
from collections import Counter

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "he",
    "in", "is", "it", "its", "of", "on", "that", "the", "to", "was", "were",
    "will", "with", "we", "you", "your", "our", "they", "their", "this", "these",
    "those", "or", "but", "not", "if", "can", "all", "any", "more", "about",
    "into", "up", "out", "over", "such", "no", "nor", "only", "own", "same",
    "so", "than", "too", "very", "just", "should", "now", "have", "had", "having",
    "do", "does", "did", "doing", "would", "could", "may", "might", "must",
    # HR / ATS boilerplate noise
    "experience", "team", "work", "working", "using", "ability", "responsibilities",
    "requirements", "required", "preferred", "qualifications", "role", "position",
    "company", "candidate", "strong", "good", "excellent", "skills", "skill",
    "knowledge", "years", "year", "looking", "join", "build", "building",
    "help", "including", "across", "within", "well", "also", "new", "etc",
}

# Preserve short high-signal tech tokens (c, r, go, ai, ml, ui, ux, js, ts, qa, ci, cd)
KEEP_SHORT = {"c", "r", "go", "ai", "ml", "ui", "ux", "js", "ts", "qa", "ci", "cd", "db", "os"}

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9+#./-]*")


def _tokenize(text: str) -> list[str]:
    if not text:
        return []
    raw = _TOKEN_RE.findall(text.lower())
    out: list[str] = []
    for tok in raw:
        tok = tok.strip(".-/")
        if not tok or tok.isdigit():
            continue
        if tok in STOPWORDS:
            continue
        if len(tok) <= 1 and tok not in KEEP_SHORT:
            continue
        if len(tok) == 2 and tok not in KEEP_SHORT and not any(ch.isdigit() for ch in tok):
            continue
        out.append(tok)
    return out


def _ngrams(tokens: list[str]) -> list[str]:
    if len(tokens) < 2:
        return list(tokens)
    bigrams = [f"{tokens[i]} {tokens[i + 1]}" for i in range(len(tokens) - 1)]
    return tokens + bigrams


def score_jobs(resume_text: str, jobs: list[dict]) -> list[dict]:
    """Score and sort `jobs` against `resume_text` using Hybrid TF-IDF + BM25."""
    resume_text = (resume_text or "").strip()
    if not resume_text or not jobs:
        return jobs

    res_tokens = _tokenize(resume_text)
    if not res_tokens:
        return jobs
    res_terms = _ngrams(res_tokens)
    res_set = set(res_tokens)
    res_tf = Counter(res_terms)

    # Build corpus of job documents (title weighted x2 for ATS title relevance)
    job_tokens_list: list[list[str]] = []
    job_terms_list: list[list[str]] = []
    for j in jobs:
        blob = (
            f"{j.get('title', '')} {j.get('title', '')} "
            f"{j.get('job_type', '')} {j.get('description', '')[:4000]}"
        )
        toks = _tokenize(blob)
        job_tokens_list.append(toks)
        job_terms_list.append(_ngrams(toks))

    n_docs = len(jobs) + 1  # +1 for resume in IDF
    df: Counter[str] = Counter(set(res_terms))
    for terms in job_terms_list:
        df.update(set(terms))

    idf = {t: math.log((n_docs + 1) / (freq + 1)) + 1.0 for t, freq in df.items()}

    # Resume TF-IDF vector
    res_vec = {t: (1.0 + math.log(cnt)) * idf[t] for t, cnt in res_tf.items()}
    res_norm = math.sqrt(sum(v * v for v in res_vec.values())) or 1.0

    # BM25 setup over job unigrams (query = resume unique tokens)
    avgdl = (sum(len(t) for t in job_tokens_list) / max(1, len(job_tokens_list))) or 1.0
    k1, b = 1.5, 0.75
    job_df_uni: Counter[str] = Counter()
    for toks in job_tokens_list:
        job_df_uni.update(set(toks))

    bm25_raw: list[float] = []
    cos_raw: list[float] = []

    for toks, terms in zip(job_tokens_list, job_terms_list):
        # 1. TF-IDF Cosine Similarity
        j_tf = Counter(terms)
        j_vec = {t: (1.0 + math.log(cnt)) * idf[t] for t, cnt in j_tf.items()}
        j_norm = math.sqrt(sum(v * v for v in j_vec.values())) or 1.0
        dot = sum(res_vec[t] * j_vec[t] for t in res_vec if t in j_vec)
        cos_raw.append(dot / (res_norm * j_norm))

        # 2. Okapi BM25
        dl = len(toks) or 1
        u_tf = Counter(toks)
        score = 0.0
        for qt in res_set:
            f = u_tf.get(qt, 0)
            if f == 0:
                continue
            df_q = job_df_uni.get(qt, 0)
            bm_idf = math.log((len(jobs) - df_q + 0.5) / (df_q + 0.5) + 1.0)
            denom = f + k1 * (1.0 - b + b * dl / avgdl)
            score += bm_idf * (f * (k1 + 1.0)) / denom
        bm25_raw.append(score)

    max_bm25 = max(bm25_raw) if bm25_raw and max(bm25_raw) > 0 else 1.0
    max_cos = max(cos_raw) if cos_raw and max(cos_raw) > 0 else 1.0

    scored: list[dict] = []
    for j, cos_s, bm_s, toks in zip(jobs, cos_raw, bm25_raw, job_tokens_list):
        norm_cos = cos_s / max_cos if max_cos > 0 else 0.0
        norm_bm = bm_s / max_bm25 if max_bm25 > 0 else 0.0

        # Exact unigram overlap ratio against job's unique tokens
        j_set = set(toks)
        matched = sorted(
            [t for t in (res_set & j_set)],
            key=lambda t: idf.get(t, 1.0),
            reverse=True,
        )
        missing = sorted(
            [t for t in (j_set - res_set)],
            key=lambda t: idf.get(t, 1.0),
            reverse=True,
        )
        overlap = len(matched) / max(1, min(len(j_set), 25))

        # Hybrid ATS Score: 45% TF-IDF Cosine + 35% BM25 + 20% Keyword Overlap
        pct = round((0.45 * norm_cos + 0.35 * norm_bm + 0.20 * min(1.0, overlap)) * 100, 1)

        j = dict(j)
        j["ats_score"] = pct
        j["ats_matched"] = matched[:8]
        j["ats_missing"] = missing[:5]
        scored.append(j)

    scored.sort(key=lambda x: x.get("ats_score", 0.0), reverse=True)
    return scored
