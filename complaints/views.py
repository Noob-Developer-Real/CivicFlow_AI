"""
complaint/views.py
=====================
All 10 endpoints from the frontend spec, single app - imports all come
from complaint.models / complaint.serializers now.

memory/ and routing/ can stay as separate top-level packages (not Django
apps, just plain Python modules) since they don't define models - only
Complaint, Comment, Department, Resolution, User need to live inside the
single `complaint` app for Django's migration system.
"""

from django.conf import settings
from django.core.files.storage import default_storage
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework import status as http_status
from django.shortcuts import get_object_or_404

from complaints.models import (
    Complaint, ComplaintVote, VoteType, Comment, Department, Resolution, ComplaintStatus,
    CivicIssue, CivicIssueStatus, IssueReport, IssueUpdate, Conversation, Message, IssueReference, ResolutionReaction,
    recalculate_priority, refresh_priority_if_stale,
)
from complaints.serializers import (
    ComplaintSerializer, ComplaintCreateSerializer,
    STATUS_FROM_FRONTEND, STATUS_TO_FRONTEND, CommentSerializer, InsightSerializer,
)
from services.classification import classify_report
from routing.classifer import DEPARTMENTS
from services.permissions import can_submit_complaint, can_resolve_complaint, can_view_department_dashboard
from complaints.services import (
    InvalidIssueTransition,
    resolve_department,
    advance_issue,
    confirm_resolution as confirm_issue_resolution,
    get_or_create_issue_for_complaint,
    submit_resolution,
)
from services.matching import find_duplicate_suggestions, find_duplicate_issue_suggestions
from django.utils import timezone
from django.db import transaction
from django.db.models import Q
from PIL import Image
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import json


def _calculate_image_dhash(uploaded_file):
    try:
        uploaded_file.seek(0)
        with Image.open(uploaded_file) as image:
            image = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
            pixels = list(image.getdata())
            value = 0
            for row in range(8):
                for column in range(8):
                    value = (value << 1) | (1 if pixels[row * 9 + column] > pixels[row * 9 + column + 1] else 0)
            return f"{value:016x}"
    except Exception:
        return None


# ── 1. Health check ─────────────────────────────────────────────
@api_view(["GET"])
def available_departments(request):
    category = str(request.query_params.get("category", "")).strip()
    city = str(request.query_params.get("city", "")).strip()
    state = str(request.query_params.get("state", "")).strip()
    country = str(request.query_params.get("country", "")).strip()
    departments = Department.objects.filter(is_active=True)
    if category:
        departments = [department for department in departments if category in department.handles_issue_types]
    else:
        departments = list(departments)

    matches = []
    for department in departments:
        jurisdiction_ok = True
        if department.city and city and department.city.lower() != city.lower():
            jurisdiction_ok = False
        if department.state and state and department.state.lower() != state.lower():
            jurisdiction_ok = False
        if department.country and country and department.country.lower() != country.lower():
            jurisdiction_ok = False
        if jurisdiction_ok:
            matches.append({
                "id": str(department.pk),
                "name": department.name,
                "city": department.city,
                "state": department.state,
                "country": department.country,
            })
    return Response({"departments": matches})


@api_view(["POST"])
def start_activist_conversation(request, pk):
    civic_issue = get_object_or_404(CivicIssue, pk=pk)
    if not request.user.is_authenticated:
        return Response({"error": "Login required."}, status=401)
    from complaints.models import ActivistApplication
    approved_application = ActivistApplication.objects.filter(applicant=request.user, status=ActivistApplication.Status.APPROVED).exists()
    if approved_application and not request.user.is_activist:
        request.user.set_activist_verified(True)
    if not request.user.is_activist:
        return Response({"error": "Only verified activists can start authority conversations."}, status=403)
    if not civic_issue.department_id:
        return Response({"error": "This issue has no responsible authority."}, status=400)
    officer = request.data.get("authority_officer_id")
    from authentication.models import User
    if officer:
        authority = User.objects.filter(pk=officer, role="officer", department=civic_issue.department, is_active=True).first()
    else:
        authority = User.objects.filter(role="officer", department=civic_issue.department, is_active=True).first()
    if not authority:
        return Response({"error": "No active officer is assigned to this authority."}, status=400)
    conversation, created = Conversation.objects.get_or_create(
        civic_issue=civic_issue,
        activist=request.user,
        authority_officer=authority,
        defaults={"department": civic_issue.department, "is_escalated": True},
    )
    if conversation.status == Conversation.Status.CLOSED:
        conversation.status = Conversation.Status.OPEN
    conversation.is_escalated = True
    conversation.save(update_fields=["status", "is_escalated"])
    if created:
        IssueUpdate.objects.create(
            civic_issue=civic_issue,
            actor=request.user,
            message="Verified activist took direct follow-up with the responsible authority.",
            status=civic_issue.status,
        )
    return Response({"conversation_id": str(conversation.pk), "created": created}, status=201 if created else 200)


@api_view(["POST"])
def send_conversation_message(request, pk):
    conversation = get_object_or_404(Conversation, pk=pk)
    if not request.user.is_authenticated:
        return Response({"error": "Login required."}, status=401)
    if request.user not in (conversation.activist, conversation.authority_officer) and not request.user.is_staff:
        return Response({"error": "You do not have access to this conversation."}, status=403)
    body = str(request.data.get("body", "")).strip()
    if not body:
        return Response({"error": "Message body is required."}, status=400)
    if "is_internal_note" in request.data and not (request.user.is_staff or request.user == conversation.authority_officer):
        return Response({"error": "Only authority staff or admins can create internal notes."}, status=403)
    message = Message.objects.create(
        conversation=conversation,
        sender=request.user,
        body=body,
        attachment=request.FILES.get("attachment"),
        is_internal_note=bool(request.data.get("is_internal_note") is True),
    )
    conversation.last_message_at = timezone.now()
    conversation.save(update_fields=["last_message_at"])
    return Response({"message_id": str(message.pk)}, status=201)


@api_view(["POST"])
def react_to_resolution(request, pk):
    resolution = get_object_or_404(Resolution, pk=pk)
    if not request.user.is_authenticated:
        return Response({"error": "Login required."}, status=401)
    reaction = str(request.data.get("reaction", "")).lower()
    if reaction not in ("like", "dislike"):
        return Response({"error": "Reaction must be like or dislike."}, status=400)
    ResolutionReaction.objects.update_or_create(
        resolution=resolution,
        user=request.user,
        defaults={"reaction": reaction},
    )
    return Response({
        "like_count": resolution.reactions.filter(reaction="like").count(),
        "dislike_count": resolution.reactions.filter(reaction="dislike").count(),
    })


@api_view(["POST"])
def create_issue_reference(request, pk):
    source_complaint = get_object_or_404(Complaint, pk=pk)
    if not request.user.is_authenticated:
        return Response({"error": "Login required."}, status=401)
    if request.user != source_complaint.submitted_by and not request.user.is_activist and not request.user.is_staff:
        return Response({"error": "You cannot reference this complaint."}, status=403)
    relation_type = str(request.data.get("relation_type", "")).lower()
    if relation_type not in {choice for choice, _ in IssueReference.RelationType.choices}:
        return Response({"error": "Invalid relation type."}, status=400)
    referenced_complaint_id = request.data.get("referenced_complaint")
    referenced_issue_id = request.data.get("referenced_civic_issue")
    if bool(referenced_complaint_id) == bool(referenced_issue_id):
        return Response({"error": "Exactly one reference target is required."}, status=400)
    target_complaint = get_object_or_404(Complaint, pk=referenced_complaint_id) if referenced_complaint_id else None
    target_issue = get_object_or_404(CivicIssue, pk=referenced_issue_id) if referenced_issue_id else None
    reference = IssueReference.objects.create(
        source_complaint=source_complaint,
        referenced_complaint=target_complaint,
        referenced_civic_issue=target_issue,
        created_by=request.user,
        relation_type=relation_type,
        note=str(request.data.get("note", "")).strip(),
    )
    return Response({"reference_id": reference.pk}, status=201)


@api_view(["POST"])
def duplicate_preview(request):
    try:
        latitude = float(request.data.get("latitude", 0))
        longitude = float(request.data.get("longitude", 0))
    except (TypeError, ValueError):
        return Response({"error": "Valid coordinates are required."}, status=400)
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180) or (latitude == 0 and longitude == 0):
        return Response({"suggestions": []})
    title = str(request.data.get("title", "")).strip()
    description = str(request.data.get("description", "")).strip()
    category = str(request.data.get("category", "")).strip()
    if not description or not category:
        return Response({"suggestions": []})
    matches = find_duplicate_issue_suggestions(title, description, category, latitude, longitude)
    return Response({"suggestions": matches})


@api_view(["GET"])
def health_check(request):
    return Response({"status": "ok"})


@api_view(["GET", "POST"])
def routing_preview(request):
    if request.method == "GET":
        try:
            latitude = float(request.query_params.get("latitude", 0))
            longitude = float(request.query_params.get("longitude", 0))
        except (TypeError, ValueError):
            return Response({"error": "Valid coordinates are required."}, status=400)
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180) or (latitude == 0 and longitude == 0):
            return Response({"error": "Valid coordinates are required."}, status=400)
        params = urlencode({"lat": latitude, "lon": longitude, "format": "jsonv2", "addressdetails": 1})
        try:
            remote = Request(f"https://nominatim.openstreetmap.org/reverse?{params}", headers={"User-Agent": "CivicFlowAI/1.0"})
            with urlopen(remote, timeout=8) as response:
                result = json.loads(response.read().decode("utf-8"))
            address = result.get("address", {})
            city = address.get("city") or address.get("town") or address.get("village") or address.get("municipality") or ""
            state = address.get("state") or address.get("state_district") or ""
            country = address.get("country") or ""
            location_label = result.get("display_name") or ""
            if city or state or country:
                return Response({"location": location_label, "city": city, "state": state, "country": country})
        except Exception:
            pass

        try:
            fallback_url = f"https://api.bigdatacloud.net/data/reverse-geocode-client?latitude={latitude}&longitude={longitude}&localityLanguage=en"
            with urlopen(fallback_url, timeout=8) as response:
                fallback = json.loads(response.read().decode("utf-8"))
            city = fallback.get("city") or fallback.get("locality") or fallback.get("principalSubdivision") or ""
            state = fallback.get("principalSubdivision") or fallback.get("administrativeArea") or ""
            country = fallback.get("countryName") or ""
            location_label = fallback.get("locality") or fallback.get("city") or ""
            if country:
                location_label = ", ".join(part for part in (location_label, city, state, country) if part)
                return Response({"location": location_label, "city": city, "state": state, "country": country})
        except Exception:
            pass

        return Response({"location": "", "city": "", "state": "", "country": "", "error": "Location lookup is unavailable. Coordinates were saved; enter the place details manually."}, status=200)

    description = str(request.data.get("description", "")).strip()
    category = str(request.data.get("category", "other")).strip()
    city = str(request.data.get("city", "")).strip()
    state = str(request.data.get("state", "")).strip()
    country = str(request.data.get("country", "")).strip()
    result = classify_report(
        description,
        category,
        location_label=str(request.data.get("location_label", request.data.get("location", ""))).strip(),
        city=city,
        state=state,
        country=country,
    )
    department_name = result.get("department_name")
    routed_slug = str(result.get("department_id") or "").removeprefix("dept_")
    dept = Department.objects.filter(slug=routed_slug, is_active=True).first() if routed_slug else None
    if dept and result["issue_type"] not in dept.handles_issue_types:
        dept = None
    if not dept:
        dept = resolve_department(result["issue_type"], city=city, state=state, country=country)
    if dept:
        department_name = dept.name
    return Response({
        "department": department_name,
        "department_id": str(dept.pk) if dept else result.get("department_id"),
        "confidence": round(result["confidence"]),
        "issue_type": result["issue_type"],
        "method": result["method"],
        "reason": result.get("routing_reason", result.get("reason", "")),
    })


# ── 2 & 4. Feed (GET) + Submit (POST) - same path ────────────────
@api_view(["GET", "POST"])
def complaints_collection(request):
    if request.method == "GET":
        return _feed(request)
    return _submit(request)


def _feed(request):
    qs = Complaint.objects.select_related("department").all()

    search = request.GET.get("search")
    category = request.GET.get("category")
    status_param = request.GET.get("status")
    location = request.GET.get("location")

    if search:
        qs = qs.filter(description__icontains=search) | qs.filter(title__icontains=search)
    if category:
        qs = qs.filter(issue_type__iexact=_category_to_issue_type(category))
    if status_param and status_param in STATUS_FROM_FRONTEND:
        qs = qs.filter(status=STATUS_FROM_FRONTEND[status_param])
    if location:
        qs = qs.filter(location_label__icontains=location)

    reports = list(qs.order_by("-priority_score", "-created_at"))
    for report in reports:
        refresh_priority_if_stale(report)
    reports.sort(key=lambda report: (report.priority_score, report.created_at), reverse=True)
    return Response(ComplaintSerializer(reports, many=True).data)


def _category_to_issue_type(category_display: str) -> str:
    from complaints.models import IssueType
    for value, display in IssueType.choices:
        if display.lower() == category_display.strip().lower():
            return value
    return category_display


def _submit(request):
    if not can_submit_complaint(request.user):
        return Response({"error": "A citizen or activist account is required to submit a complaint."}, status=http_status.HTTP_403_FORBIDDEN)

    create_serializer = ComplaintCreateSerializer(data=request.data)
    create_serializer.is_valid(raise_exception=True)

    classification = classify_report(
        create_serializer.validated_data["description"],
        create_serializer.validated_data["category"],
        location_label=create_serializer.validated_data.get("location_label", ""),
        city=create_serializer.validated_data.get("city", ""),
        state=create_serializer.validated_data.get("state", ""),
        country=create_serializer.validated_data.get("country", ""),
    )

    image = request.FILES.get("image")
    if image:
        allowed_types = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}
        if image.content_type not in allowed_types:
            return Response({"error": "Only JPEG, PNG, WebP, or GIF images can be attached."}, status=http_status.HTTP_400_BAD_REQUEST)
        if image.size > 5 * 1024 * 1024:
            return Response({"error": "The image must be 5 MB or smaller."}, status=http_status.HTTP_400_BAD_REQUEST)

    complaint = Complaint.objects.create(
        title=create_serializer.validated_data.get("title", "") or classification["summary"],
        description=create_serializer.validated_data["description"],
        location_label=create_serializer.validated_data.get("location_label", ""),
        city=create_serializer.validated_data.get("city", ""),
        state=create_serializer.validated_data.get("state", ""),
        country=create_serializer.validated_data.get("country", ""),
        issue_type=classification["issue_type"],
        latitude=create_serializer.validated_data["latitude"],
        longitude=create_serializer.validated_data["longitude"],
        severity_score=classification["severity_score"],
        submitted_by=request.user,
    )

    if image:
        extension = allowed_types[image.content_type]
        stored_name = default_storage.save(f"complaints/{complaint.pk}.{extension}", image)
        complaint.image_url = default_storage.url(stored_name)
        complaint.image_phash = _calculate_image_dhash(image)
        complaint.save(update_fields=["image_url", "image_phash"])

    routing_result = classification
    requested_department_id = create_serializer.validated_data.get("department_id")
    dept = None
    if requested_department_id:
        dept = Department.objects.filter(pk=requested_department_id, is_active=True).first()
        if not dept:
            return Response({"error": "The selected department is unavailable."}, status=http_status.HTTP_400_BAD_REQUEST)
        if complaint.issue_type not in dept.handles_issue_types:
            return Response({"error": "The selected department does not handle this issue type."}, status=http_status.HTTP_400_BAD_REQUEST)
        if dept.city and complaint.city and dept.city.lower() != complaint.city.lower():
            return Response({"error": "The selected department is outside this report's city."}, status=http_status.HTTP_400_BAD_REQUEST)
        if dept.state and complaint.state and dept.state.lower() != complaint.state.lower():
            return Response({"error": "The selected department is outside this report's state."}, status=http_status.HTTP_400_BAD_REQUEST)
        if dept.country and complaint.country and dept.country.lower() != complaint.country.lower():
            return Response({"error": "The selected department is outside this report's country."}, status=http_status.HTTP_400_BAD_REQUEST)
    else:
        # Prefer a deterministic service-area classification (for example,
        # a Delhi electricity DISCOM) before falling back to city/state scope.
        routed_slug = str(routing_result.get("department_id") or "").removeprefix("dept_")
        dept = Department.objects.filter(slug=routed_slug, is_active=True).first()
        if dept and complaint.issue_type not in dept.handles_issue_types:
            dept = None
        if not dept:
            dept = resolve_department(
                complaint.issue_type,
                city=complaint.city,
                state=complaint.state,
                country=complaint.country,
            )
    if dept:
        if dept:
            complaint.department = dept
            complaint.routed_automatically = True
            complaint.routing_confidence = routing_result["confidence"]
            complaint.report_number = None
            complaint.save(update_fields=["department", "routed_automatically", "routing_confidence", "report_number"])

    issue = get_or_create_issue_for_complaint(complaint)
    from complaints.services import calculate_issue_priority, sync_complaint_priority_from_issue
    calculate_issue_priority(issue)
    sync_complaint_priority_from_issue(complaint, issue)
    complaint.refresh_from_db()
    data = ComplaintSerializer(complaint).data
    data["match_confidence"] = data["confidence"]
    data["classification_method"] = classification["method"]
    data["classification_summary"] = classification["summary"]
    data["duplicate_suggestions"] = find_duplicate_suggestions(complaint)
    data["civic_issue_id"] = str(issue.pk)
    return Response(data, status=http_status.HTTP_201_CREATED)


# ── 3. Single complaint ─────────────────────────────────────────
@api_view(["GET"])
def complaint_detail(request, pk):
    complaint = get_object_or_404(Complaint, pk=pk)
    return Response(ComplaintSerializer(complaint).data)


# ── 5. Vote ──────────────────────────────────────────────────────
@api_view(["POST"])
def vote_complaint(request, pk):
    complaint = get_object_or_404(Complaint, pk=pk)
    if not request.user.is_authenticated:
        return Response({"error": "Login required to vote"}, status=http_status.HTTP_401_UNAUTHORIZED)
    if not request.user.is_active or request.user.role == "officer":
        return Response({"error": "This account cannot vote on complaints."}, status=http_status.HTTP_403_FORBIDDEN)

    requested_vote = request.data.get("vote_type")
    if requested_vote not in ("up", "down"):
        return Response({"error": "vote_type must be 'up' or 'down'."}, status=http_status.HTTP_400_BAD_REQUEST)
    vote_type = VoteType.LIKE if requested_vote == "up" else VoteType.DISLIKE

    ComplaintVote.objects.update_or_create(
        complaint=complaint, voter=request.user, defaults={"vote_type": vote_type},
    )

    return Response({"success": True, "upvotes": complaint.like_count, "downvotes": complaint.dislike_count})


# ── 6. Update status ─────────────────────────────────────────────
@api_view(["POST"])
def update_status(request, pk):
    complaint = get_object_or_404(Complaint, pk=pk)
    if not can_resolve_complaint(request.user, complaint):
        return Response({"error": "Only an officer assigned to this department can update the complaint."}, status=http_status.HTTP_403_FORBIDDEN)
    new_status_frontend = request.data.get("status")
    reason = request.data.get("reason")

    if new_status_frontend not in STATUS_FROM_FRONTEND:
        return Response({"error": f"Unknown status '{new_status_frontend}'"}, status=400)

    internal_status = STATUS_FROM_FRONTEND[new_status_frontend]
    issue = get_or_create_issue_for_complaint(complaint)

    if internal_status == ComplaintStatus.CLOSED:
        return Response({"error": "Officers cannot close a complaint directly. A reporting citizen must confirm the resolution."}, status=400)

    if internal_status == ComplaintStatus.AWAITING_CONFIRMATION:
        if not (reason or "").strip():
            return Response({"error": "A resolution note is required."}, status=400)
        if not request.FILES.get("after_photo"):
            return Response({"error": "An after-photo is required to propose a resolution."}, status=400)

    try:
        with transaction.atomic():
            if internal_status == ComplaintStatus.IN_PROGRESS:
                advance_issue(issue, request.user, "in_progress")
                complaint.status = ComplaintStatus.IN_PROGRESS
                complaint.status_updated_by = request.user
                complaint.status_updated_at = timezone.now()
                complaint.save(update_fields=["status", "status_updated_by", "status_updated_at"])
            elif internal_status == ComplaintStatus.AWAITING_CONFIRMATION:
                if issue.status == CivicIssueStatus.OPEN:
                    advance_issue(issue, request.user, "in_progress")
                after_photo = request.FILES.get("after_photo")
                submit_resolution(issue, request.user, reason, after_photo)
                complaint.status = ComplaintStatus.AWAITING_CONFIRMATION
                complaint.officer_note = reason
                complaint.status_updated_by = request.user
                complaint.status_updated_at = timezone.now()
                complaint.save(update_fields=["status", "officer_note", "status_updated_by", "status_updated_at"])
            elif internal_status == ComplaintStatus.REJECTED:
                if not reason or not reason.strip():
                    return Response({"error": "A rejection reason is required."}, status=400)
                complaint.status = ComplaintStatus.REJECTED
                issue.status = CivicIssueStatus.REOPENED
                complaint.officer_note = reason.strip()
                complaint.status_updated_by = request.user
                complaint.status_updated_at = timezone.now()
                complaint.save(update_fields=["status", "officer_note", "status_updated_by", "status_updated_at"])
                issue.save(update_fields=["status", "updated_at"])
                IssueUpdate.objects.create(
                    civic_issue=issue,
                    actor=request.user,
                    message=reason.strip(),
                    status=issue.status,
                )
            else:
                return Response({"error": "Invalid status transition."}, status=400)
    except InvalidIssueTransition as error:
        return Response({"error": str(error)}, status=400)

    issue_status = {
        "open": "OPEN",
        "in_progress": "IN_REVIEW",
        "awaiting_citizen_confirmation": "AWAITING_CONFIRMATION",
        "closed": "CLOSED",
        "reopened": "REOPENED",
    }.get(issue.status, "OPEN")
    issue_progress = {"open": 10, "in_progress": 50, "awaiting_citizen_confirmation": 90, "closed": 100, "reopened": 25}.get(issue.status, 10)
    return Response({
        "id": complaint.id,
        "title": complaint.title,
        "status": issue_status,
        "civic_issue_id": str(issue.pk),
        "resolution_text": complaint.officer_note,
        "progress": issue_progress,
        "category": complaint.get_issue_type_display(),
        "location": complaint.location_label,
    })


@api_view(["POST"])
def confirm_resolution(request, pk):
    complaint = get_object_or_404(Complaint, pk=pk)
    if not request.user.is_authenticated:
        return Response({"error": "Login required."}, status=http_status.HTTP_401_UNAUTHORIZED)

    is_fixed = request.data.get("is_fixed")
    if not isinstance(is_fixed, bool):
        return Response({"error": "is_fixed must be a boolean."}, status=http_status.HTTP_400_BAD_REQUEST)
    feedback = str(request.data.get("feedback", "")).strip()
    if len(feedback) > 2000:
        return Response({"error": "Feedback must be at most 2000 characters."}, status=http_status.HTTP_400_BAD_REQUEST)

    issue = get_or_create_issue_for_complaint(complaint)
    try:
        issue, resolution, confirmation = confirm_issue_resolution(issue, request.user, is_fixed, feedback)
    except InvalidIssueTransition as error:
        if "reporting citizen" in str(error):
            return Response({"error": str(error)}, status=403)
        return Response({"error": str(error)}, status=400)

    complaint.status = ComplaintStatus.CLOSED if is_fixed else ComplaintStatus.REOPENED
    complaint.status_updated_by = request.user
    complaint.status_updated_at = timezone.now()
    complaint.save(update_fields=["status", "status_updated_by", "status_updated_at"])
    issue_status = "CLOSED" if is_fixed else "REOPENED"
    issue_progress = 100 if is_fixed else 25
    return Response({
        "id": str(complaint.pk),
        "civic_issue_id": str(issue.pk),
        "status": issue_status,
        "progress": issue_progress,
        "resolution_text": resolution.action_taken,
    })


@api_view(["GET"])
def duplicate_suggestions(request, pk):
    complaint = get_object_or_404(Complaint, pk=pk)
    return Response({"suggestions": find_duplicate_suggestions(complaint)})


@api_view(["POST"])
def link_duplicate(request, pk):
    complaint = get_object_or_404(Complaint, pk=pk)
    if not request.user.is_authenticated:
        return Response({"error": "Login required."}, status=http_status.HTTP_401_UNAUTHORIZED)
    if complaint.submitted_by_id != request.user.pk or request.user.role != "citizen":
        return Response({"error": "Only the reporting citizen can link a suggested duplicate."}, status=http_status.HTTP_403_FORBIDDEN)
    if complaint.status not in (ComplaintStatus.OPEN, ComplaintStatus.REOPENED):
        return Response({"error": "This complaint cannot be linked as a duplicate."}, status=http_status.HTTP_409_CONFLICT)

    target_id = request.data.get("duplicate_of")
    if not target_id:
        return Response({"error": "duplicate_of is required."}, status=http_status.HTTP_400_BAD_REQUEST)
    target_issue = get_object_or_404(CivicIssue, pk=target_id)
    suggested_ids = {item["id"] for item in find_duplicate_suggestions(complaint)}
    if str(target_issue.pk) not in suggested_ids:
        return Response({"error": "The selected issue is not a valid duplicate suggestion."}, status=http_status.HTTP_400_BAD_REQUEST)

    source_issue = get_or_create_issue_for_complaint(complaint)
    if source_issue.pk != target_issue.pk:
        IssueReport.objects.filter(complaint=complaint, civic_issue=source_issue).delete()
        IssueReport.objects.update_or_create(
            complaint=complaint,
            civic_issue=target_issue,
            defaults={"is_verified": True},
        )
    from complaints.services import calculate_issue_priority
    score = calculate_issue_priority(target_issue)
    return Response({"success": True, "canonical_issue_id": str(target_issue.pk), "priority_score": score})


@api_view(["POST"])
def unlink_duplicate(request, pk):
    complaint = get_object_or_404(Complaint, pk=pk)
    if not request.user.is_authenticated:
        return Response({"error": "Login required."}, status=401)
    if request.user.pk != complaint.submitted_by_id and not request.user.is_staff:
        return Response({"error": "Only the reporting citizen or an administrator can unlink this report."}, status=403)

    issue_links = list(complaint.issue_links.select_related("civic_issue"))
    if not issue_links:
        return Response({"error": "This report is not linked to a CivicIssue."}, status=400)

    from complaints.services import calculate_issue_priority
    for link in issue_links:
        issue = link.civic_issue
        link.delete()
        calculate_issue_priority(issue)

    new_issue = get_or_create_issue_for_complaint(complaint)
    return Response({"success": True, "civic_issue_id": str(new_issue.pk)})


# ── 7. Department dashboard ──────────────────────────────────────
@api_view(["GET"])
def department_dashboard(request, slug):
    department = get_object_or_404(Department, slug=slug)
    if not can_view_department_dashboard(request.user, department):
        return Response({"error": "You are not allowed to view this department queue."}, status=http_status.HTTP_403_FORBIDDEN)
    complaint_filters = Q(department=department, duplicate_of__isnull=True)
    if department.city:
        complaint_filters &= Q(city__iexact=department.city)
    if department.state:
        complaint_filters &= Q(state__iexact=department.state)
    if department.country:
        complaint_filters &= Q(country__iexact=department.country)
    complaints = list(
        Complaint.objects.filter(complaint_filters)
        .order_by("-priority_score", "-created_at")
    )
    for complaint in complaints:
        refresh_priority_if_stale(complaint)
    complaints.sort(key=lambda complaint: (complaint.priority_score, complaint.created_at), reverse=True)
    return Response(ComplaintSerializer(complaints, many=True).data)


# ── 8. AI pattern insight ────────────────────────────────────────
@api_view(["GET"])
def complaint_insight(request, pk):
    complaint = get_object_or_404(Complaint, pk=pk)

    try:
        if not settings.COGNEE_SYNC_ENABLED or not settings.COGNEE_API_KEY:
            raise RuntimeError("Cognee is not configured")
        result = refresh_recurrence(complaint)
        recurring_count = result["recurrence_count"]
        answer_text = result["cognee_answer"]
    except Exception:
        recurring_count = complaint.recurrence_count
        answer_text = "Pattern data is temporarily unavailable."

    failed_repairs = complaint.department.ineffective_resolution_count if complaint.department else 0

    if recurring_count >= 3:
        confidence_level = "HIGH"
    elif recurring_count >= 1:
        confidence_level = "MEDIUM"
    else:
        confidence_level = "LOW"

    data = {
        "pattern_explanation": answer_text or f"This complaint has {recurring_count} similar prior reports nearby.",
        "confidence_level": confidence_level,
        "recurring_count": recurring_count,
        "failed_repairs_count": failed_repairs,
    }
    return Response(InsightSerializer(data).data)


# ── 9 & 10. Comments ──────────────────────────────────────────────
@api_view(["GET", "POST"])
def complaint_comments(request, pk):
    complaint = get_object_or_404(Complaint, pk=pk)

    if request.method == "GET":
        return Response(CommentSerializer(complaint.comments.all(), many=True).data)

    if not request.user.is_authenticated:
        return Response({"error": "Login required to comment."}, status=http_status.HTTP_401_UNAUTHORIZED)
    is_reporter = complaint.submitted_by_id == request.user.pk
    is_assigned_officer = request.user.role == "officer" and complaint.department_id == request.user.department_id
    is_verified_activist = request.user.role == "activist" and request.user.is_verified_activist
    if not request.user.is_active:
        return Response({"error": "Inactive accounts cannot comment."}, status=http_status.HTTP_403_FORBIDDEN)

    message = str(request.data.get("message", "")).strip()
    if not message or len(message) > 4000:
        return Response({"error": "A message of 1 to 4000 characters is required."}, status=http_status.HTTP_400_BAD_REQUEST)
    if is_assigned_officer:
        author_type = "OFFICER"
    elif is_verified_activist:
        author_type = "ACTIVIST"
    else:
        author_type = "RESIDENT"
    comment = Comment.objects.create(
        complaint=complaint,
        message=message,
        author_type=author_type,
        author_name=request.user.get_full_name() or request.user.username,
        author_user=request.user,
    )
    return Response(CommentSerializer(comment).data, status=http_status.HTTP_201_CREATED)