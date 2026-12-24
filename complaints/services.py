from django.db import transaction
from django.utils import timezone

from complaints.models import (
    CitizenConfirmation,
    CivicIssue,
    CivicIssueStatus,
    IssueReport,
    IssueUpdate,
    Resolution,
    Department,
    DepartmentRegistration,
    DepartmentRegistrationStatus,
)
from django.contrib.auth import get_user_model
from django.utils.text import slugify


class InvalidIssueTransition(Exception):
    pass


def cap_score(value):
    return max(0, min(100, int(round(value or 0))))


def calculate_priority_components(severity_score, duplicate_score, pending_days_score, area_need_score):
    severity_score = cap_score(severity_score)
    duplicate_score = cap_score(duplicate_score)
    pending_days_score = cap_score(pending_days_score)
    area_need_score = cap_score(area_need_score)
    total = round(
        0.40 * severity_score
        + 0.20 * duplicate_score
        + 0.20 * pending_days_score
        + 0.20 * area_need_score,
        2,
    )
    return total, severity_score, duplicate_score, pending_days_score, area_need_score


def calculate_issue_priority(issue):
    verified_reports = issue.report_links.filter(is_verified=True).count()
    duplicate_score = cap_score(verified_reports * 10)

    age_days = max(0, (timezone.now() - issue.created_at).days)
    pending_days_score = cap_score(age_days * (100 / 30))

    priority_score, severity_score, duplicate_score, pending_days_score, area_need_score = calculate_priority_components(
        issue.severity_score,
        duplicate_score,
        pending_days_score,
        issue.area_need_score,
    )

    issue.duplicate_score = duplicate_score
    issue.pending_days_score = pending_days_score
    issue.priority_score = cap_score(priority_score)
    issue.save(update_fields=[
        "duplicate_score",
        "pending_days_score",
        "priority_score",
        "updated_at",
    ])
    return issue.priority_score


def sync_complaint_priority_from_issue(complaint, issue):
    complaint.priority_score = issue.priority_score
    complaint.severity_score = issue.severity_score
    complaint.area_need_score = issue.area_need_score
    complaint.save(update_fields=["priority_score", "severity_score", "area_need_score"])


def recalculate_linked_issue_priority(complaint):
    link = complaint.issue_links.select_related("civic_issue").first()
    if link:
        score = calculate_issue_priority(link.civic_issue)
        sync_complaint_priority_from_issue(complaint, link.civic_issue)
        return score
    issue = get_or_create_issue_for_complaint(complaint)
    return calculate_issue_priority(issue)


class DepartmentRegistrationError(Exception):
    pass


def jurisdiction_match_score(department, city="", state="", country=""):
    city = (city or "").strip().lower()
    state = (state or "").strip().lower()
    country = (country or "").strip().lower()
    dept_city = (department.city or "").strip().lower()
    dept_state = (department.state or "").strip().lower()
    dept_country = (department.country or "").strip().lower()

    if not any((dept_city, dept_state, dept_country)):
        return 1
    score = 0
    if dept_country and country:
        if dept_country == country:
            score += 1
        else:
            return -1
    if dept_state and state:
        if dept_state == state:
            score += 2
        else:
            return -1
    if dept_city and city:
        if dept_city == city:
            score += 3
        else:
            return -1
    return score or 1


def resolve_department(issue_type, city="", state="", country=""):
    candidates = Department.objects.filter(is_active=True)
    candidates = [dept for dept in candidates if issue_type in dept.handles_issue_types]
    ranked = []
    for department in candidates:
        score = jurisdiction_match_score(department, city, state, country)
        if score >= 0:
            ranked.append((score, department))
    if not ranked:
        return None
    ranked.sort(key=lambda item: item[0], reverse=True)
    return ranked[0][1]


@transaction.atomic
def approve_department_registration(registration, admin_user):
    if not admin_user or not admin_user.is_authenticated or not admin_user.is_staff:
        raise DepartmentRegistrationError("Only an approved administrator can approve departments.")
    if registration.status != DepartmentRegistrationStatus.PENDING:
        raise DepartmentRegistrationError("This department registration has already been reviewed.")

    base_slug = registration.slug or slugify(registration.name)
    slug = base_slug
    suffix = 2
    while Department.objects.filter(slug=slug).exists():
        slug = f"{base_slug}-{suffix}"
        suffix += 1

    department = Department.objects.create(
        name=registration.name,
        slug=slug,
        description=registration.description,
        contact_email=registration.contact_email,
        contact_phone=registration.contact_phone,
        handles_issue_types=registration.handles_issue_types,
        city=registration.city,
        state=registration.state,
        country=registration.country,
        official_website=registration.official_website,
        is_active=True,
        approved_at=timezone.now(),
        approved_by=admin_user,
    )

    User = get_user_model()
    username = registration.applicant_username
    base_username = username
    suffix = 2
    while User.objects.filter(username=username).exists():
        username = f"{base_username}{suffix}"
        suffix += 1

    officer = User.objects.create(
        username=username,
        email=registration.applicant_email,
        password=registration.applicant_password_hash,
        role="officer",
        department=department,
        is_staff=False,
        is_active=True,
    )

    registration.status = DepartmentRegistrationStatus.APPROVED
    registration.reviewed_by = admin_user
    registration.reviewed_at = timezone.now()
    registration.created_department = department
    registration.save(update_fields=["status", "reviewed_by", "reviewed_at", "created_department"])
    return department, officer


@transaction.atomic
def reject_department_registration(registration, admin_user, reason=""):
    if not admin_user or not admin_user.is_authenticated or not admin_user.is_staff:
        raise DepartmentRegistrationError("Only an approved administrator can reject departments.")
    if registration.status != DepartmentRegistrationStatus.PENDING:
        raise DepartmentRegistrationError("This department registration has already been reviewed.")
    registration.status = DepartmentRegistrationStatus.REJECTED
    registration.rejection_reason = reason.strip()
    registration.reviewed_by = admin_user
    registration.reviewed_at = timezone.now()
    registration.save(update_fields=["status", "rejection_reason", "reviewed_by", "reviewed_at"])
    return registration


def get_or_create_issue_for_complaint(complaint):
    link = complaint.issue_links.select_related("civic_issue").first()
    if link:
        return link.civic_issue

    legacy_status = CivicIssueStatus.OPEN
    if complaint.status == "in_progress":
        legacy_status = CivicIssueStatus.IN_PROGRESS
    elif complaint.status in ("awaiting_confirmation", "resolved"):
        legacy_status = CivicIssueStatus.AWAITING_CITIZEN_CONFIRMATION
    elif complaint.status == "closed":
        legacy_status = CivicIssueStatus.CLOSED
    elif complaint.status == "reopened":
        legacy_status = CivicIssueStatus.REOPENED

    issue = CivicIssue.objects.create(
        title=complaint.title or complaint.description[:200],
        category=complaint.issue_type,
        department=complaint.department,
        latitude=complaint.latitude,
        longitude=complaint.longitude,
        location_label=complaint.location_label,
        city=complaint.city,
        state=complaint.state,
        country=complaint.country,
        severity_score=complaint.severity_score,
        area_need_score=complaint.area_need_score,
        priority_score=complaint.priority_score,
        status=legacy_status,
    )
    IssueReport.objects.create(complaint=complaint, civic_issue=issue, is_verified=True)
    return issue


def _require_assigned_officer(issue, officer):
    if not officer or not officer.is_authenticated:
        raise InvalidIssueTransition("Login required.")
    if officer.role != "officer":
        raise InvalidIssueTransition("Only an assigned officer can submit a resolution.")
    if issue.department_id != officer.department_id:
        raise InvalidIssueTransition("Only an officer assigned to this department can update the issue.")


@transaction.atomic
def submit_resolution(issue, officer, action_taken, after_photo):
    _require_assigned_officer(issue, officer)
    action_taken = (action_taken or "").strip()
    if not action_taken:
        raise InvalidIssueTransition("A resolution action_taken note is required.")
    if not after_photo:
        raise InvalidIssueTransition("An after_photo is required to submit a resolution.")
    if issue.status not in (CivicIssueStatus.IN_PROGRESS, CivicIssueStatus.REOPENED):
        raise InvalidIssueTransition("Invalid issue transition.")

    resolution = Resolution.objects.create(
        civic_issue=issue,
        complaint=issue.report_links.select_related("complaint").first().complaint if issue.report_links.exists() else None,
        department=issue.department,
        officer=officer,
        action_taken=action_taken,
        after_photo=after_photo,
    )
    issue.status = CivicIssueStatus.AWAITING_CITIZEN_CONFIRMATION
    issue.updated_at = timezone.now()
    issue.save(update_fields=["status", "updated_at"])
    IssueUpdate.objects.create(
        civic_issue=issue,
        actor=officer,
        message=action_taken,
        status=issue.status,
    )
    return resolution


@transaction.atomic
def confirm_resolution(issue, citizen, is_fixed, feedback=""):
    if not citizen or not citizen.is_authenticated:
        raise InvalidIssueTransition("Login required.")

    reporting_links = issue.report_links.select_related("complaint__submitted_by").order_by("created_at")
    reporting_citizen_ids = {
        link.complaint.submitted_by_id
        for link in reporting_links
        if link.complaint.submitted_by_id
    }
    if citizen.pk not in reporting_citizen_ids:
        raise InvalidIssueTransition("Only a reporting citizen can confirm or reject this resolution.")
    if citizen.role != "citizen":
        raise InvalidIssueTransition("Only a reporting citizen can confirm or reject this resolution.")
    if issue.status != CivicIssueStatus.AWAITING_CITIZEN_CONFIRMATION:
        raise InvalidIssueTransition("Invalid issue transition.")

    resolution = issue.resolutions.order_by("-resolved_at").first()
    if not resolution:
        legacy_link = issue.report_links.select_related("complaint").order_by("created_at").first()
        if legacy_link:
            legacy_resolution = legacy_link.complaint.resolutions.order_by("-resolved_at").first()
            if legacy_resolution:
                legacy_resolution.civic_issue = issue
                legacy_resolution.save(update_fields=["civic_issue"])
                resolution = legacy_resolution
    if not resolution:
        raise InvalidIssueTransition("No proposed resolution was found.")

    confirmation = CitizenConfirmation.objects.create(
        resolution=resolution,
        citizen=citizen,
        is_fixed=is_fixed,
        feedback=(feedback or "").strip(),
    )
    resolution.citizen_confirmed_by = citizen
    resolution.citizen_confirmed_at = timezone.now()
    resolution.citizen_feedback = confirmation.feedback
    resolution.turned_out_ineffective = not is_fixed
    if not is_fixed:
        resolution.ineffective_flagged_at = timezone.now()
        first_link = issue.report_links.select_related("complaint").order_by("created_at").first()
        resolution.reopened_by_complaint = first_link.complaint if first_link else None
    resolution.save(update_fields=[
        "citizen_confirmed_by", "citizen_confirmed_at", "citizen_feedback",
        "turned_out_ineffective", "ineffective_flagged_at", "reopened_by_complaint",
    ])

    issue.status = CivicIssueStatus.CLOSED if is_fixed else CivicIssueStatus.REOPENED
    issue.save(update_fields=["status", "updated_at"])
    IssueUpdate.objects.create(
        civic_issue=issue,
        actor=citizen,
        message=confirmation.feedback or ("Citizen confirmed the resolution." if is_fixed else "Citizen rejected the resolution."),
        status=issue.status,
    )
    return issue, resolution, confirmation


@transaction.atomic
def advance_issue(issue, officer, status):
    _require_assigned_officer(issue, officer)
    if status == CivicIssueStatus.IN_PROGRESS:
        if issue.status not in (CivicIssueStatus.OPEN, CivicIssueStatus.REOPENED):
            raise InvalidIssueTransition("Invalid issue transition.")
        next_status = CivicIssueStatus.IN_PROGRESS
    else:
        raise InvalidIssueTransition("Invalid issue transition.")

    issue.status = next_status
    issue.save(update_fields=["status", "updated_at"])
    IssueUpdate.objects.create(
        civic_issue=issue,
        actor=officer,
        message="Officer moved the issue to in progress.",
        status=next_status,
    )
    return issue
