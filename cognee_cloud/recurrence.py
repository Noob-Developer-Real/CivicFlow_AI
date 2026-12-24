"""
memory/recurrence.py
======================
Asks Cognee's graph "has something like this happened before nearby?"
and turns the answer into a numeric recurrence_weight that feeds into
complaints.models.recalculate_priority(). This is the piece that makes
priority scoring more than just a popularity contest - recurring,
systemic issues get pushed up even with zero likes.
"""

from complaints.models import Complaint, recalculate_priority
from cognee_cloud.cognee_client import ask_cognee


def compute_recurrence_weight(complaint: Complaint) -> float:
    """
    Simple, explainable scaling - do not over-engineer for the MVP:
      0 similar prior complaints  -> +0
      1-2 similar prior complaints -> +3
      3+ similar prior complaints  -> +6  (flagged as a systemic pattern)
    """
    if complaint.recurrence_count == 0:
        return 0.0
    elif complaint.recurrence_count <= 2:
        return 3.0
    else:
        return 6.0


def refresh_recurrence(complaint: Complaint) -> dict:
    """
    Full pipeline for a single complaint:
      1. Ask Cognee's graph whether this issue/location pattern has
         precedent (this is a real GRAPH_COMPLETION reasoning call,
         not just a Postgres count).
      2. Update complaint.recurrence_count / is_recurring from the answer.
      3. Recalculate priority_score using the new recurrence_weight.

    Call this right after a complaint is created and synced to Cognee
    (see memory/reasoning.py or your view for the sync trigger).
    """
    question = (
        f"How many prior complaints about {complaint.get_issue_type_display()} "
        f"have been reported near {complaint.location_label or f'{complaint.latitude},{complaint.longitude}'}? "
        f"Answer with just a number and a one-sentence reason."
    )
    answer = ask_cognee(question)

    # naive parse - good enough for MVP; tighten this if the LLM's
    # answer format drifts (e.g. force a structured JSON response
    # in the Cognee/LLM prompt instead of freeform text, if time allows)
    recurrence_count = _extract_count(answer)

    complaint.recurrence_count = recurrence_count
    complaint.is_recurring = recurrence_count > 0
    complaint.save(update_fields=["recurrence_count", "is_recurring"])

    weight = compute_recurrence_weight(complaint)
    new_score = recalculate_priority(complaint, recurrence_weight=weight)

    return {
        "recurrence_count": recurrence_count,
        "recurrence_weight": weight,
        "priority_score": new_score,
        "cognee_answer": answer,
    }


def _extract_count(answer_text: str) -> int:
    """Pull the first integer out of Cognee's natural-language answer."""
    import re
    match = re.search(r"\d+", answer_text)
    return int(match.group()) if match else 0