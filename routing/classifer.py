"""
routing/classifier.py
=======================
Two-stage auto-routing:

  Stage 1 (fast, free, always runs first): RapidFuzz fuzzy-matches the
  complaint text against each department's keyword list. This is a
  local, in-memory string comparison - no API call, near-instant even
  for hundreds of complaints.

  Stage 2 (fallback, only when Stage 1 confidence is low): asks the LLM
  (Gemini) to classify the complaint against the same fixed department
  list. Only fires below CONFIDENCE_THRESHOLD, so most complaints never
  need an LLM call at all - fast AND cheap.

  If even the LLM can't confidently match a known department, the
  system falls back to routing/email_fallback.py, which drafts an email
  to send manually to an unlisted authority.

Install:
    pip install rapidfuzz
"""

import json
import re
from pathlib import Path
from rapidfuzz import fuzz, process
from services.gemini_client import call_gemini

DATASET_PATH = Path(__file__).resolve().parent.parent / "data" / "departments_dataset.json"
CONFIDENCE_THRESHOLD = 70  # 0-100 scale. Below this, fall back to the LLM.

with open(DATASET_PATH, "r", encoding="utf-8") as f:
    DEPARTMENTS = json.load(f)


def _flatten_keywords():
    """
    Build a flat (keyword, department_id) list once at import time so
    RapidFuzz has a single list to search against, instead of looping
    departments manually.
    """
    flat = []
    for dept in DEPARTMENTS:
        for kw in dept["keywords"]:
            flat.append((kw, dept["id"]))
        # also let the department's own name be matchable, in case the
        # citizen names the authority directly ("PWD is not fixing this road")
        flat.append((dept["name"], dept["id"]))
    return flat


KEYWORD_INDEX = _flatten_keywords()
KEYWORD_STRINGS = [kw for kw, _ in KEYWORD_INDEX]


def _normalise_location(value: str) -> str:
    """Make locality matching insensitive to case and punctuation."""
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def route_delhi_authority(issue_type: str, location_label: str, city: str = "", state: str = "", country: str = "") -> dict | None:
    """Return a Delhi authority only when the jurisdiction is explainable.

    This is intentionally a deterministic, explainable routing rule.  A
    A locality must be present for agencies that share a category.  City-wide
    Delhi Jal Board routing is allowed for water, sewerage, and drainage.
    Electricity complaints with an unknown locality go to manual assignment.
    """
    is_delhi = any("delhi" in _normalise_location(value) for value in (location_label, city, state))
    if not is_delhi:
        return None

    citywide_authorities = {
        "water_leak": "dept_delhi_jal_board",
        "drainage": "dept_delhi_jal_board",
    }
    citywide_id = citywide_authorities.get(issue_type)
    if citywide_id:
        department = next((item for item in DEPARTMENTS if item["id"] == citywide_id), None)
        if department:
            return {
                "department_id": department["id"],
                "confidence": 95.0,
                "matched_keyword": "Delhi-wide statutory jurisdiction",
                "method": "delhi_citywide_authority",
                "reason": "This service is handled city-wide by the Delhi Jal Board.",
            }

    haystack = _normalise_location(" ".join((location_label, city, state, country)))
    matches = []
    for department in DEPARTMENTS:
        if issue_type not in department.get("issue_types", []):
            continue
        for locality in department.get("service_localities", []):
            normalised_locality = _normalise_location(locality)
            if normalised_locality and normalised_locality in haystack:
                # Prefer the most specific locality when names overlap.
                matches.append((len(normalised_locality), department, locality))

    if matches:
        _, department, locality = max(matches, key=lambda item: item[0])
        return {
            "department_id": department["id"],
            "confidence": 95.0,
            "matched_keyword": locality,
            "method": "delhi_service_area",
            "reason": f"{locality.title()} is configured in this authority's service area.",
        }

    if issue_type == "garbage":
        fallback = next((department for department in DEPARTMENTS if department["id"] == "dept_sanitation"), None)
        if fallback:
            return {
                "department_id": fallback["id"],
                "confidence": 75.0,
                "matched_keyword": None,
                "method": "delhi_municipal_default",
                "reason": "Defaulted to MCD sanitation because no NDMC or Cantonment locality matched.",
            }

    if issue_type == "electricity":
        fallback = next((department for department in DEPARTMENTS if department["id"] == "dept_electricity"), None)
        if fallback:
            return {
                "department_id": fallback["id"],
                "confidence": 45.0,
                "matched_keyword": None,
                "method": "delhi_electricity_manual_review",
                "reason": "Delhi electricity issue, but no configured DISCOM locality matched.",
            }
    return None


def classify_with_rapidfuzz(complaint_text: str) -> dict:
    """
    Fast local match. Returns the best-matching department, a 0-100
    confidence score, and which keyword triggered the match (useful
    to show the user "matched because you mentioned 'pothole'").
    """
    matches = process.extract(
        complaint_text,
        KEYWORD_STRINGS,
        scorer=fuzz.partial_ratio,
        limit=5,
    )
    # matches: list of (matched_string, score, index_in_KEYWORD_STRINGS)
    if not matches:
        return {"department_id": None, "confidence": 0, "matched_keyword": None, "method": "rapidfuzz"}

    best_string, best_score, best_index = matches[0]
    department_id = KEYWORD_INDEX[best_index][1]

    return {
        "department_id": department_id,
        "confidence": round(best_score, 1),
        "matched_keyword": best_string,
        "method": "rapidfuzz",
    }


def classify_with_llm(complaint_text: str) -> dict:
    """
    Fallback for when RapidFuzz confidence is below threshold. Asks
    Gemini to pick from the SAME fixed department list (never lets the
    LLM invent a department that doesn't exist in the dataset) and
    return a confidence score + reasoning.

    Gemini is optional. Invalid responses and network/configuration errors
    produce no suggestion; the deterministic RapidFuzz result remains usable.
    """
    department_options = [
        {"id": d["id"], "name": d["name"], "handles": d["issue_types"]}
        for d in DEPARTMENTS
    ]

    prompt = f"""
You are routing a civic complaint to the correct government department.

Complaint text: "{complaint_text}"

Available departments (choose ONLY from this list, never invent a new one):
{json.dumps(department_options, indent=2)}

Respond ONLY with JSON in this exact format, nothing else:
{{"department_id": "<id from the list, or null if none fit>", "confidence": <0-100 integer>, "reason": "<one short sentence>"}}
"""
    try:
        raw_response = call_gemini(prompt)
        parsed = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_response.strip(), flags=re.IGNORECASE))
        valid_ids = {department["id"] for department in DEPARTMENTS}
        department_id = parsed.get("department_id")
        confidence = float(parsed.get("confidence", 0))
        if department_id not in valid_ids or not 0 <= confidence <= 100:
            raise ValueError("Gemini returned an invalid department or confidence")
        return {
            "department_id": department_id,
            "confidence": confidence,
            "matched_keyword": None,
            "method": "llm",
            "reason": parsed.get("reason"),
        }
    except Exception:
        return {"department_id": None, "confidence": 0, "matched_keyword": None, "method": "gemini_unavailable"}


def route_complaint(
    complaint_text: str,
    *,
    issue_type: str = "",
    location_label: str = "",
    city: str = "",
    state: str = "",
    country: str = "",
) -> dict:
    """
    Main entry point - call this from views.py right after a complaint
    is submitted.

    Returns:
        {
            "department_id": "dept_roads" | None,
            "department_name": "Roads & Infrastructure Department" | None,
            "confidence": 92.5,
            "method": "rapidfuzz" | "llm" | "unmatched",
            "matched_keyword": "pothole" | None,
        }
    """
    # Service-area routing comes first for electricity: generic text such as
    # "power cut" cannot choose between BSES Rajdhani, BSES Yamuna, TPDDL,
    # NDMC, and MES.  The user's selected issue type is the reliable signal.
    if issue_type:
        location_result = route_delhi_authority(issue_type, location_label, city, state, country)
        if location_result:
            result = location_result
        else:
            result = classify_with_rapidfuzz(complaint_text)
    else:
        result = classify_with_rapidfuzz(complaint_text)

    if result["confidence"] < CONFIDENCE_THRESHOLD:
        llm_result = classify_with_llm(complaint_text)
        # trust the LLM result if it found something, even if its
        # confidence is lower than the threshold - it's still better
        # than a weak keyword match
        if llm_result["department_id"]:
            result = llm_result

    if result["department_id"]:
        dept = next((d for d in DEPARTMENTS if d["id"] == result["department_id"]), None)
        result["department_name"] = dept["name"] if dept else None
        result["department_email"] = dept["email"] if dept else None
    else:
        result["department_name"] = None
        result["department_email"] = None
        result["method"] = "unmatched"

    return result
