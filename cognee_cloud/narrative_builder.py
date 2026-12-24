"""
memory/narrative_builder.py
=============================
Converts your actual Django model instances (Complaint, Resolution)
into narrative-style text. This is what makes Cognee's entity/relationship
extraction rich - a raw row like {lat, lng, issue_type} gives Cognee
almost nothing to connect; a sentence describing WHAT happened, WHERE,
and HOW IT RELATES to prior events gives it real structure to build a
graph from.

Rule of thumb: every narrative should answer "what, where, when, and
how many times has this happened before" - that's what makes recurrence
detection and department accountability actually work.
"""

from complaints.models import Complaint


def build_complaint_narrative(complaint: Complaint, nearby_count: int = 0) -> str:
    """
    Called right after a complaint is created (or its status changes).
    `nearby_count` comes from your existing 1km-radius Postgres query -
    pass it in here instead of recomputing it inside Cognee.
    """
    location = complaint.location_label or f"({complaint.latitude:.4f}, {complaint.longitude:.4f})"
    dept_name = complaint.department.name if complaint.department else "unassigned"

    recurrence_clause = ""
    if nearby_count > 0:
        recurrence_clause = (
            f" This is complaint number {nearby_count + 1} of the same type "
            f"reported within 1km of this location."
        )

    narrative = (
        f"A {complaint.get_issue_type_display()} complaint was reported at {location} "
        f"on {complaint.created_at.strftime('%Y-%m-%d')}. "
        f"Description: {complaint.description}. "
        f"This complaint was routed to the {dept_name} department"
        f"{' automatically' if complaint.routed_automatically else ''}."
        f"{recurrence_clause}"
    )
    return narrative


def build_status_change_narrative(complaint: Complaint) -> str:
    """
    Called whenever complaint.set_status(...) is used. Status changes are
    exactly the kind of event that makes department accountability
    queryable later ("how often does this department's 'resolved' status
    actually hold up?").
    """
    location = complaint.location_label or f"({complaint.latitude:.4f}, {complaint.longitude:.4f})"
    dept_name = complaint.department.name if complaint.department else "unassigned"

    if complaint.status == "rejected":
        return (
            f"The {complaint.get_issue_type_display()} complaint at {location} "
            f"was rejected by the {dept_name} department. "
            f"Reason given: {complaint.officer_note or 'No reason provided'}."
        )

    if complaint.status == "in_progress":
        return (
            f"The {complaint.get_issue_type_display()} complaint at {location} "
            f"is now under review by the {dept_name} department."
        )

    if complaint.status == "resolved":
        return (
            f"The {complaint.get_issue_type_display()} complaint at {location} "
            f"was marked resolved by the {dept_name} department "
            f"on {complaint.status_updated_at.strftime('%Y-%m-%d') if complaint.status_updated_at else 'unknown date'}."
        )

    if complaint.status == "reopened":
        return (
            f"A new complaint at {location} shows the {dept_name} department's "
            f"earlier resolution for this issue did not hold - the same "
            f"{complaint.get_issue_type_display()} problem has recurred."
        )

    return build_complaint_narrative(complaint)


def build_resolution_narrative(resolution) -> str:
    """
    resolution: departments.Resolution instance.
    This is the memory that later lets Cognee answer "what fixed this
    kind of issue before?" for a brand new, similar complaint.
    """
    complaint = resolution.complaint
    location = complaint.location_label or f"({complaint.latitude:.4f}, {complaint.longitude:.4f})"
    dept_name = resolution.department.name if resolution.department else "unassigned"

    return (
        f"The {dept_name} department resolved a {complaint.get_issue_type_display()} "
        f"issue at {location} by taking this action: {resolution.action_taken}. "
        f"Resolved on {resolution.resolved_at.strftime('%Y-%m-%d')}."
    )