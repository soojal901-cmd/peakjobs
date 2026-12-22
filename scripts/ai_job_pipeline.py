#!/usr/bin/env python3
"""PEAKJOBS AI Automation Pipeline.

1. Researches live job openings across Pakistan using Gemini with Google Search grounding.
2. Verifies every candidate job programmatically (schema, Pakistan relevance, live URL check,
   deduplication) and via a second-pass Gemini verification step before publishing.
3. Updates data/jobs.json atomically for automatic deployment.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT_DIR / "data" / "jobs.json"

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
GEMINI_ENDPOINT = (
    f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
)

ALLOWED_CATEGORIES = ("Engineering", "Design", "Product", "Operations")
ALLOWED_WORKPLACES = ("Remote", "Hybrid", "On-site")

PAKISTAN_MARKERS = (
    "pakistan",
    "karachi",
    "lahore",
    "islamabad",
    "rawalpindi",
    "faisalabad",
    "multan",
    "peshawar",
    "quetta",
    "sialkot",
    "gujranwala",
    "hyderabad",
    "abbottabad",
    "bahawalpur",
    "sargodha",
    "sukkur",
    "pk",
)

BLOCKED_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "test.com",
    "localhost",
    "127.0.0.1",
    "placeholder.com",
}

MAX_JOBS_STORED = 100
MAX_AGE_DAYS = 30
REQUEST_TIMEOUT = 25


def log(message: str) -> None:
    """Print structured pipeline logs without ever touching secrets."""
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{timestamp}] {message}", flush=True)


def extract_json_payload(text: str) -> Any:
    """Parse JSON from a raw response or Markdown fenced code block."""
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned, re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Fallback: extract outermost JSON object or array
        for start_char, end_char in (("{", "}"), ("[", "]")):
            start = cleaned.find(start_char)
            end = cleaned.rfind(end_char)
            if start != -1 and end > start:
                return json.loads(cleaned[start : end + 1])
        raise


def call_gemini(api_key: str, prompt: str, use_search: bool = False) -> tuple[str, list[str]]:
    """Call Gemini generateContent API and return (text, grounding_urls)."""
    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 4096,
        },
    }
    if use_search:
        payload["tools"] = [{"google_search": {}}]

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        GEMINI_ENDPOINT,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"Gemini API HTTP {exc.code}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Gemini API connection error: {exc.reason}") from exc

    data = json.loads(raw)
    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini API returned no candidates.")

    candidate = candidates[0]
    parts = (candidate.get("content") or {}).get("parts") or []
    text_chunks = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text")]
    text = "\n".join(text_chunks).strip()

    grounding_urls: list[str] = []
    grounding_meta = candidate.get("groundingMetadata") or {}
    for chunk in grounding_meta.get("groundingChunks") or []:
        web = chunk.get("web") if isinstance(chunk, dict) else None
        if isinstance(web, dict) and web.get("uri"):
            grounding_urls.append(str(web["uri"]))

    return text, grounding_urls


def normalize_category(value: str) -> str:
    lowered = value.strip().lower()
    for cat in ALLOWED_CATEGORIES:
        if cat.lower() == lowered:
            return cat
    if any(k in lowered for k in ("dev", "engineer", "software", "data", "qa", "devops", "tech", "ai", "ml")):
        return "Engineering"
    if any(k in lowered for k in ("design", "ux", "ui", "brand", "creative")):
        return "Design"
    if any(k in lowered for k in ("product", "pm", "growth")):
        return "Product"
    return "Operations"


def normalize_workplace(value: str) -> str:
    lowered = value.strip().lower()
    if "remote" in lowered:
        return "Remote"
    if "hybrid" in lowered:
        return "Hybrid"
    return "On-site"


def is_pakistan_relevant(job: dict[str, Any]) -> bool:
    combined = " ".join(
        str(job.get(field, "")) for field in ("location", "title", "description", "company")
    ).lower()
    return any(re.search(rf"\b{re.escape(marker)}\b", combined) for marker in PAKISTAN_MARKERS)


def normalize_apply_href(raw: str) -> str | None:
    trimmed = raw.strip()
    if not trimmed:
        return None
    if re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", trimmed):
        domain = trimmed.split("@", 1)[1].lower()
        if domain in BLOCKED_DOMAINS:
            return None
        return f"mailto:{trimmed}"

    candidate = trimmed if re.match(r"^https?://", trimmed, re.IGNORECASE) else f"https://{trimmed}"
    parsed = urllib.parse.urlparse(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    host = parsed.hostname.lower() if parsed.hostname else ""
    if not host or host in BLOCKED_DOMAINS or "." not in host:
        return None
    return parsed.geturl()


def check_url_reachability(url: str) -> dict[str, Any]:
    """Verify URL is live and extract a short page title/snippet when possible."""
    if url.startswith("mailto:"):
        return {"reachable": True, "status": "mailto", "title": "", "snippet": ""}

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    ctx = ssl.create_default_context()

    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT, context=ctx) as resp:
                status = getattr(resp, "status", 200)
                if method == "HEAD" and status < 400:
                    # Fetch a small GET slice to inspect page title/content
                    continue
                raw = resp.read(32768).decode("utf-8", errors="replace")
                title_match = re.search(r"<title[^>]*>(.*?)</title>", raw, re.IGNORECASE | re.DOTALL)
                page_title = html.unescape(re.sub(r"\s+", " ", title_match.group(1)).strip()) if title_match else ""
                text_only = html.unescape(re.sub(r"<[^>]+>", " ", raw))
                snippet = re.sub(r"\s+", " ", text_only).strip()[:400]
                return {
                    "reachable": 200 <= status < 400,
                    "status": status,
                    "title": page_title[:160],
                    "snippet": snippet,
                }
        except urllib.error.HTTPError as exc:
            # 404/410/5xx are definite failures; 403/405/429 on GET may be bot protection on real job boards
            if method == "HEAD" and exc.code in (403, 405, 429):
                continue
            if exc.code in (404, 410) or exc.code >= 500:
                return {"reachable": False, "status": exc.code, "title": "", "snippet": ""}
            if exc.code in (403, 429):
                return {"reachable": True, "status": exc.code, "title": "", "snippet": "Protected by anti-bot header"}
            return {"reachable": False, "status": exc.code, "title": "", "snippet": ""}
        except (urllib.error.URLError, TimeoutError, ValueError, ssl.SSLError):
            return {"reachable": False, "status": "network_error", "title": "", "snippet": ""}

    return {"reachable": False, "status": "unknown", "title": "", "snippet": ""}


def make_fingerprint(job: dict[str, Any]) -> tuple[str, str]:
    company_title = f"{job.get('company', '').strip().lower()}::{job.get('title', '').strip().lower()}"
    apply_href = job.get("applyHref", "").strip().lower().rstrip("/")
    return company_title, apply_href


def make_job_id(company: str, title: str, apply_href: str) -> str:
    digest = hashlib.sha256(f"{company}|{title}|{apply_href}".encode("utf-8")).hexdigest()[:12]
    return f"pk_{digest}"


def research_pakistan_jobs(api_key: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Step 1: Ask Gemini with Google Search grounding to find recent jobs across Pakistan."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    prompt = f"""You are an autonomous recruitment researcher for PEAKJOBS.
Today's date is {today}.

Use Google Search to research up to 8 REAL, CURRENTLY OPEN job vacancies across Pakistan
(including Lahore, Karachi, Islamabad, Rawalpindi, Faisalabad, Peshawar, Multan, or Remote roles open to Pakistan).
Cover a mix of Engineering, Design, Product, and Operations roles from real companies or official career portals
(e.g., company career pages, Lever, Greenhouse, Ashby, Workable, Rozee.pk, Mustakbil, LinkedIn Jobs).

Strict rules:
- ONLY include real roles found in search results. NEVER invent or fabricate jobs, companies, or URLs.
- Every role must have a direct, working URL to the job posting or official company careers page (or hiring email).
- Keep all text in clean English.
- Return ONLY a valid JSON object matching this exact schema (no extra commentary):
{{
  "jobs": [
    {{
      "title": "Role title (max 80 chars)",
      "company": "Company name (max 60 chars)",
      "category": "Engineering | Design | Product | Operations",
      "workplace": "Remote | Hybrid | On-site",
      "location": "City, Pakistan or Remote (Pakistan)",
      "compensation": "Salary/range if explicitly listed, otherwise empty string",
      "applyHref": "Direct application URL or hiring email",
      "sourceUrl": "Source URL where the listing was found",
      "description": "Concise 2-4 sentence summary of responsibilities and key requirements."
    }}
  ]
}}"""

    raw_text, grounding_urls = call_gemini(api_key, prompt, use_search=True)
    parsed = extract_json_payload(raw_text)
    if isinstance(parsed, dict):
        candidates = parsed.get("jobs") or []
    elif isinstance(parsed, list):
        candidates = parsed
    else:
        candidates = []

    return [c for c in candidates if isinstance(c, dict)], grounding_urls


def verify_with_gemini(
    api_key: str,
    candidate: dict[str, Any],
    link_check: dict[str, Any],
    grounding_urls: list[str],
) -> tuple[bool, str]:
    """Step 2b: Independent Gemini verification gate before publishing a job."""
    prompt = f"""You are a strict job-board quality & fraud verification reviewer for PEAKJOBS.
Verify whether this candidate job listing should be published.

Candidate job:
{json.dumps(candidate, ensure_ascii=False, indent=2)}

Live URL verification check:
{json.dumps(link_check, ensure_ascii=False)}

Search grounding URLs observed during research:
{json.dumps(grounding_urls[:15], ensure_ascii=False)}

Approve ("verified": true) ONLY if ALL of these hold:
1. It represents a genuine, non-spam, non-placeholder job role relevant to Pakistan.
2. Title, company, location, and description are consistent, clear, and written in English.
3. The application link is plausible and not clearly dead/expired/404 (note: HTTP 403/429 on major job portals can occur from bot protection; verify the page title/URL slug doesn't say expired, closed, or page not found).

Return ONLY valid JSON:
{{
  "verified": true,
  "confidence": 0.0,
  "reason": "Short one-sentence verification note"
}}"""

    raw_text, _ = call_gemini(api_key, prompt, use_search=False)
    result = extract_json_payload(raw_text)
    if not isinstance(result, dict):
        return False, "Invalid verifier response"

    verified = bool(result.get("verified"))
    confidence = float(result.get("confidence", 0.0) or 0.0)
    reason = str(result.get("reason") or "").strip()[:180]
    return verified and confidence >= 0.7, reason


def load_existing_feed() -> dict[str, Any]:
    if not DATA_FILE.exists():
        return {"updatedAt": None, "jobs": []}
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("jobs"), list):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"updatedAt": None, "jobs": []}


def prune_stale_jobs(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cutoff_ms = int((time.time() - MAX_AGE_DAYS * 86400) * 1000)
    fresh: list[dict[str, Any]] = []
    for job in jobs:
        if not isinstance(job, dict):
            continue
        created_at = int(job.get("createdAt") or 0)
        if created_at >= cutoff_ms:
            fresh.append(job)
    return fresh


def run_pipeline() -> int:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        log("ERROR: GEMINI_API_KEY environment variable is not set.")
        return 1

    feed = load_existing_feed()
    existing_jobs = prune_stale_jobs(feed.get("jobs", []))
    seen_pairs: set[str] = set()
    seen_urls: set[str] = set()
    for job in existing_jobs:
        pair, href = make_fingerprint(job)
        seen_pairs.add(pair)
        seen_urls.add(href)

    log(f"Loaded {len(existing_jobs)} active job(s) from {DATA_FILE.relative_to(ROOT_DIR)}.")
    log("Phase 1: Researching new jobs across Pakistan with Gemini...")

    try:
        candidates, grounding_urls = research_pakistan_jobs(api_key)
    except Exception as exc:
        log(f"Research phase failed: {exc}")
        return 1

    log(f"Discovered {len(candidates)} candidate job(s). Starting Phase 2 verification...")

    verified_new_jobs: list[dict[str, Any]] = []
    now_ms = int(time.time() * 1000)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    for idx, raw in enumerate(candidates, start=1):
        title = str(raw.get("title") or "").strip()[:80]
        company = str(raw.get("company") or "").strip()[:60]
        location = str(raw.get("location") or "").strip()[:60]
        description = str(raw.get("description") or "").strip()[:1200]
        compensation = str(raw.get("compensation") or "").strip()[:40]
        category = normalize_category(str(raw.get("category") or "Engineering"))
        workplace = normalize_workplace(str(raw.get("workplace") or "On-site"))
        apply_href = normalize_apply_href(str(raw.get("applyHref") or raw.get("sourceUrl") or ""))

        if not (title and company and location and description and apply_href):
            log(f"  [{idx}] Rejected '{title or 'Unknown'}': incomplete required fields or invalid link.")
            continue

        normalized = {
            "id": make_job_id(company, title, apply_href),
            "title": title,
            "company": company,
            "category": category,
            "workplace": workplace,
            "location": location,
            "compensation": compensation,
            "applyHref": apply_href,
            "description": description,
            "createdAt": now_ms - idx,
            "verified": True,
            "verifiedAt": now_iso,
            "source": "ai-pipeline",
        }

        if not is_pakistan_relevant(normalized):
            log(f"  [{idx}] Rejected '{title}' @ '{company}': not clearly Pakistan-relevant ({location}).")
            continue

        pair, href = make_fingerprint(normalized)
        if pair in seen_pairs or href in seen_urls:
            log(f"  [{idx}] Skipped '{title}' @ '{company}': duplicate listing.")
            continue

        link_check = check_url_reachability(apply_href)
        if not link_check.get("reachable"):
            log(f"  [{idx}] Rejected '{title}' @ '{company}': URL unreachable ({link_check.get('status')}).")
            continue

        try:
            is_ok, note = verify_with_gemini(api_key, normalized, link_check, grounding_urls)
        except Exception as exc:
            log(f"  [{idx}] Rejected '{title}' @ '{company}': AI verifier error ({exc}).")
            continue

        if not is_ok:
            log(f"  [{idx}] Rejected '{title}' @ '{company}' by AI verifier: {note}")
            continue

        normalized["verificationNote"] = note
        seen_pairs.add(pair)
        seen_urls.add(href)
        verified_new_jobs.append(normalized)
        log(f"  [{idx}] Verified '{title}' @ '{company}' ({location}) — {note}")

    combined_jobs = (verified_new_jobs + existing_jobs)[:MAX_JOBS_STORED]
    changed = len(verified_new_jobs) > 0 or len(existing_jobs) != len(feed.get("jobs", []))

    if not changed:
        log("No new verified jobs added and no stale jobs pruned. Leaving data/jobs.json unchanged.")
        return 0

    output = {
        "updatedAt": now_iso,
        "jobs": combined_jobs,
    }
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = DATA_FILE.with_suffix(".json.tmp")
    tmp_file.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_file.replace(DATA_FILE)

    log(f"Phase 3: Published {len(verified_new_jobs)} new verified job(s). Total active: {len(combined_jobs)}.")
    return 0


if __name__ == "__main__":
    sys.exit(run_pipeline())
