"""A LinkedIn job's function, read by Jev from the job title.

Bright Data stopped collecting job_function on 2026-10-01, because LinkedIn no
longer shows it publicly. The title word list in ats_collector was written for
security vendors and rarely matches dental or healthcare titles: on sunstar,
19 of the 41 postings from the first run after the change got no guess.

Jev picks one of LinkedIn's own function names, so a guess reads and groups
the same way as the labels LinkedIn used to send.

Env:
    TYPESAFE_API_KEY   needed by typesafe_client; without it nothing is guessed
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

USE_CASE = "services.job_function_jev:read_function"
_MAX_WORKERS = 8

# LinkedIn's own job function names, so market_analysis._group_function sorts
# a guess the same way it sorts a real label.
CRITERIA: Dict[str, str] = {
    "Engineering": "Builds or maintains software, hardware or technical systems: developers, engineers, architects, DevOps, SRE",
    "Information Technology": "Runs internal IT, networks, IT support, systems administration or security operations",
    "Research": "Does research: scientists, R&D, clinical or product research, data science",
    "Health Care Provider": "Treats or cares for patients: doctor, nurse, dentist, dietitian, pharmacist, therapist, clinic staff",
    "Sales": "Sells: account executives, account managers, sales engineers, key account and territory managers",
    "Business Development": "Finds partners, channels or new markets, rather than closing individual sales",
    "Marketing": "Marketing, brand, communications, content, PR, demand generation",
    "Product Management": "Owns a product or roadmap: product managers, product owners",
    "Customer Service": "Supports or onboards existing customers: customer success, support, implementation",
    "Manufacturing": "Makes the product: production, plant, quality, packaging",
    "Supply Chain": "Moves or buys goods: logistics, purchasing, procurement, planning, warehouse",
    "Finance": "Finance, accounting, audit, tax, treasury",
    "Human Resources": "People, HR, recruiting, talent",
    "Legal": "Legal, counsel, compliance, regulatory affairs",
    "Management": "General management or leadership with no single function: general manager, managing director, chief of staff",
    "Administrative": "Office administration, assistants, reception",
    "Other": "Fits none of the above, or the title does not say",
}


def read_function(title: str, company: Optional[str] = None) -> Optional[str]:
    """One of CRITERIA's keys for this job title, or None when Jev did not answer."""
    from app.services import typesafe_client
    if not (title or "").strip():
        return None
    state = {"job": {"title": title[:300], "company": (company or "")[:200]}}
    questions = {
        "function": {
            "type": "choice",
            "instructions": "Which job function does `job.title` belong to?",
            "criteria": CRITERIA,
        },
    }
    out = typesafe_client.system_one(state, questions, use_case=USE_CASE)
    if not out:
        return None
    answer = (out.get("answers") or {}).get("function") or {}
    probs = answer.get("probabilities") or {}
    label = max(probs, key=probs.get) if probs else answer.get("answer")
    return label if label in CRITERIA else None


def read_functions(jobs: List[Dict]) -> List[Optional[str]]:
    """read_function for each {title, company}, in order."""
    if not jobs:
        return []
    with ThreadPoolExecutor(max_workers=_MAX_WORKERS) as pool:
        results = list(pool.map(
            lambda j: read_function(j.get("title") or "", j.get("company")), jobs))
    missed = sum(1 for r in results if r is None)
    if missed:
        logger.warning("job_function_jev: no answer for %d of %d jobs", missed, len(jobs))
    return results
