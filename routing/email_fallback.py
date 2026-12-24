"""
routing/email_fallback.py
============================
Called when route_complaint() returns method="unmatched" - no
department in our dataset confidently covers this complaint. Instead
of dropping the complaint, we draft a ready-to-send email so the
citizen can email the right (unlisted) authority themselves, or an
admin can review and forward it.

This keeps the "AI polishes your complaint" value even when auto-
routing to a known department fails - the complaint doesn't just
disappear into a rejected state.
"""

from services.gemini_client import call_gemini


def draft_fallback_email(complaint_text: str, location_label: str, issue_type: str) -> dict:
    """
    Returns a subject + body the frontend can show in an editable
    textarea before the citizen sends it (via mailto: link, or your
    own SMTP integration if you build one).
    """
    prompt = f"""
Write a short, polite, formal complaint email to a local civic authority.
The exact department is unknown, so address it generically to "The Concerned Authority".

Issue type: {issue_type}
Location: {location_label}
Citizen's original complaint: "{complaint_text}"

Respond ONLY with JSON in this exact format, nothing else:
{{"subject": "<short subject line>", "body": "<formal email body, 3-5 sentences, ends with a polite request for action>"}}
"""
    raw_response = call_gemini(prompt)

    import json
    try:
        parsed = json.loads(raw_response.strip().strip("```json").strip("```"))
        return {
            "subject": parsed.get("subject", f"Civic complaint - {issue_type} at {location_label}"),
            "body": parsed.get("body", complaint_text),
        }
    except json.JSONDecodeError:
        # graceful fallback if the LLM response isn't clean JSON -
        # still give the user something usable rather than an error
        return {
            "subject": f"Civic complaint - {issue_type} at {location_label}",
            "body": (
                f"Dear Sir/Madam,\n\nI would like to report the following issue at "
                f"{location_label}:\n\n{complaint_text}\n\n"
                f"Kindly look into this at the earliest.\n\nRegards"
            ),
        }