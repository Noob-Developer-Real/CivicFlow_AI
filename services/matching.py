from math import asin, cos, radians, sin, sqrt

from django.conf import settings
from rapidfuzz.fuzz import token_set_ratio

from complaints.models import CivicIssue, CivicIssueStatus, Complaint


def distance_meters(latitude_a, longitude_a, latitude_b, longitude_b):
    earth_radius_meters = 6_371_000
    lat_delta = radians(latitude_b - latitude_a)
    lon_delta = radians(longitude_b - longitude_a)
    haversine = (
        sin(lat_delta / 2) ** 2
        + cos(radians(latitude_a)) * cos(radians(latitude_b)) * sin(lon_delta / 2) ** 2
    )
    return 2 * earth_radius_meters * asin(sqrt(haversine))


def find_duplicate_issue_suggestions(title, description, category, latitude, longitude, limit=5):
    if latitude == 0 and longitude == 0:
        return []
    active_statuses = [CivicIssueStatus.OPEN, CivicIssueStatus.IN_PROGRESS, CivicIssueStatus.REOPENED]
    candidates = CivicIssue.objects.filter(category=category, status__in=active_statuses).prefetch_related("report_links__complaint")
    matches = []
    radius_meters = getattr(settings, "DUPLICATE_MATCH_RADIUS_METERS", 300)
    minimum_similarity = getattr(settings, "DUPLICATE_MIN_TEXT_SIMILARITY", 70)
    source_text = f"{title} {description}".strip()
    for candidate in candidates:
        if candidate.latitude == 0 and candidate.longitude == 0:
            continue
        distance = distance_meters(latitude, longitude, candidate.latitude, candidate.longitude)
        if distance > radius_meters:
            continue
        first_link = candidate.report_links.first()
        candidate_text = f"{candidate.title} {first_link.complaint.description if first_link else ''}".strip()
        similarity = token_set_ratio(source_text, candidate_text)
        if similarity < minimum_similarity:
            continue
        matches.append({
            "id": str(candidate.pk),
            "title": candidate.title,
            "location": candidate.location_label,
            "distance_meters": round(distance),
            "text_similarity": round(similarity),
            "reason": f"Nearby {candidate.get_category_display()} issue; text similarity {round(similarity)}% within {round(distance)} metres.",
        })
    return sorted(matches, key=lambda match: (-match["text_similarity"], match["distance_meters"]))[:limit]


def find_duplicate_suggestions(complaint, limit=5):
    if complaint.latitude == 0 and complaint.longitude == 0:
        return []
    active_statuses = [
        CivicIssueStatus.OPEN,
        CivicIssueStatus.IN_PROGRESS,
        CivicIssueStatus.REOPENED,
    ]
    source_issue = None
    source_link = complaint.issue_links.select_related("civic_issue").first()
    if source_link:
        source_issue = source_link.civic_issue

    candidates = CivicIssue.objects.filter(
        category=complaint.issue_type,
        status__in=active_statuses,
    ).exclude(pk=source_issue.pk if source_issue else None).prefetch_related("report_links__complaint")

    matches = []
    radius_meters = getattr(settings, "DUPLICATE_MATCH_RADIUS_METERS", 300)
    minimum_similarity = getattr(settings, "DUPLICATE_MIN_TEXT_SIMILARITY", 70)
    for candidate in candidates:
        if candidate.latitude == 0 and candidate.longitude == 0:
            continue
        distance = distance_meters(
            complaint.latitude,
            complaint.longitude,
            candidate.latitude,
            candidate.longitude,
        )
        if distance > radius_meters:
            continue

        source_text = f"{complaint.title} {complaint.description}".strip()
        candidate_text = f"{candidate.title} {candidate.report_links.first().complaint.description if candidate.report_links.first() else ''}".strip()
        similarity = token_set_ratio(source_text, candidate_text)
        if similarity < minimum_similarity:
            continue

        matches.append({
            "id": str(candidate.pk),
            "title": candidate.title,
            "description": candidate.report_links.first().complaint.description if candidate.report_links.first() else "",
            "location": candidate.location_label,
            "status": candidate.status,
            "distance_meters": round(distance),
            "text_similarity": round(similarity),
            "reason": f"Nearby {candidate.get_category_display()} issue; text similarity {round(similarity)}% within {round(distance)} metres.",
        })

    return sorted(matches, key=lambda match: (-match["text_similarity"], match["distance_meters"]))[:limit]