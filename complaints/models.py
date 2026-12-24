"""
complaint/models.py
=====================
Everything lives in ONE app called `complaint`: auth User, Department,
Complaint, ComplaintVote, Resolution, Comment. No cross-app references -
every FK below points to a model defined in this same file.

settings.py needs:
    AUTH_USER_MODEL = 'complaint.User'
    INSTALLED_APPS += ['complaint']
"""

import uuid
import datetime
from django.conf import settings
from django.db import models
from django.core.validators import MaxValueValidator, MinValueValidator
from django.utils import timezone

# ─────────────────────────────────────────────────────────────
# DEPARTMENT
# ─────────────────────────────────────────────────────────────

class Department(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    slug = models.SlugField(unique=True)
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    contact_email = models.EmailField(blank=True, null=True)
    contact_phone = models.CharField(max_length=20, blank=True, null=True)

    handles_issue_types = models.JSONField(
        default=list,
        help_text='e.g. ["pothole", "streetlight"] - matches IssueType values, used by the routing classifier',
    )
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=100, blank=True)
    official_website = models.URLField(blank=True)
    coverage_zone = models.CharField(max_length=120, blank=True)
    service_areas = models.JSONField(default=list, blank=True)
    routing_note = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_departments",
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def open_complaints_count(self):
        return self.complaints.filter(status__in=["open", "in_progress", "awaiting_confirmation", "reopened"]).count()

    @property
    def resolved_complaints_count(self):
        return self.complaints.filter(status__in=["closed", "resolved"]).count()

    @property
    def ineffective_resolution_count(self):
        return self.resolutions.filter(turned_out_ineffective=True).count()

    @property
    def accountability_score(self):
        total = self.resolutions.count()
        if total == 0:
            return None
        return round((total - self.ineffective_resolution_count) / total, 2)


class DepartmentRegistrationStatus(models.TextChoices):
    PENDING = "pending", "Pending review"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"


class DepartmentRegistration(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    slug = models.SlugField(blank=True)
    description = models.TextField()
    contact_name = models.CharField(max_length=150)
    contact_email = models.EmailField()
    contact_phone = models.CharField(max_length=20, blank=True)
    official_website = models.URLField(blank=True)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    country = models.CharField(max_length=100)
    handles_issue_types = models.JSONField(default=list)
    applicant_username = models.CharField(max_length=150)
    applicant_email = models.EmailField(default="")
    applicant_password_hash = models.CharField(max_length=128)
    supporting_document = models.FileField(upload_to="department-registrations/", blank=True)
    status = models.CharField(max_length=10, choices=DepartmentRegistrationStatus.choices, default=DepartmentRegistrationStatus.PENDING)
    rejection_reason = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_department_registrations")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_department = models.OneToOneField("Department", on_delete=models.SET_NULL, null=True, blank=True, related_name="registration")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} ({self.get_status_display()})"


# ─────────────────────────────────────────────────────────────
# CHOICES for Complaint
# ─────────────────────────────────────────────────────────────

class IssueType(models.TextChoices):
    POTHOLE = "pothole", "Pothole"
    STREETLIGHT = "streetlight", "Streetlight"
    GARBAGE = "garbage", "Sanitation"
    WATER_LEAK = "water_leak", "Water Utility"
    DRAINAGE = "drainage", "Drainage"
    ELECTRICITY = "electricity", "Electricity"
    OTHER = "other", "Other"


class ComplaintStatus(models.TextChoices):
    OPEN = "open", "Open"
    IN_PROGRESS = "in_progress", "In Progress"   # "IN_REVIEW" in the API
    AWAITING_CONFIRMATION = "awaiting_confirmation", "Awaiting Citizen Confirmation"
    CLOSED = "closed", "Closed"
    RESOLVED = "resolved", "Resolved"
    REJECTED = "rejected", "Rejected"
    REOPENED = "reopened", "Reopened"


class VoteType(models.TextChoices):
    LIKE = "like", "Like"        # frontend sends/receives as "up"
    DISLIKE = "dislike", "Dislike"  # frontend sends/receives as "down"


class SubmissionSource(models.TextChoices):
    TEXT = "text", "Text"
    VOICE = "voice", "Voice (Whisper)"


# ─────────────────────────────────────────────────────────────
# COMPLAINT
# ─────────────────────────────────────────────────────────────

class Complaint(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    title = models.CharField(max_length=200, blank=True)
    report_number = models.CharField(max_length=50, unique=True, blank=True, null=True)
    issue_type = models.CharField(max_length=30, choices=IssueType.choices)
    description = models.TextField()
    latitude = models.FloatField()
    longitude = models.FloatField()
    location_label = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=100, blank=True)

    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL , on_delete=models.CASCADE, related_name="complaints"
    )

    department = models.ForeignKey(
        Department, on_delete=models.SET_NULL, null=True, blank=True, related_name="complaints"
    )
    routed_automatically = models.BooleanField(default=False)
    routing_confidence = models.FloatField(null=True, blank=True)

    status = models.CharField(max_length=24, choices=ComplaintStatus.choices, default=ComplaintStatus.OPEN)

    officer_note = models.TextField(
        blank=True, null=True,
        help_text="Shown publicly as `resolution_text` in the API. Required when status=rejected.",
    )

    status_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="status_changes_made"
    )
    status_updated_at = models.DateTimeField(null=True, blank=True)

    priority_score = models.FloatField(default=0)
    severity_score = models.PositiveSmallIntegerField(default=50, validators=[MinValueValidator(0), MaxValueValidator(100)])
    area_need_score = models.PositiveSmallIntegerField(default=0, validators=[MinValueValidator(0), MaxValueValidator(100)])
    last_priority_update = models.DateTimeField(auto_now_add=True)

    is_recurring = models.BooleanField(default=False)
    recurrence_count = models.PositiveIntegerField(default=0)
    linked_original_complaint = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="recurrences"
    )

    cognee_synced = models.BooleanField(default=False)
    cognee_last_synced_at = models.DateTimeField(null=True, blank=True)

    submission_source = models.CharField(max_length=10, choices=SubmissionSource.choices, default=SubmissionSource.TEXT)
    raw_transcript = models.TextField(blank=True, null=True)

    image_url = models.URLField(blank=True, null=True)
    image_public_id = models.CharField(max_length=255, blank=True, null=True)
    image_phash = models.CharField(max_length=32, blank=True, null=True, db_index=True)
    duplicate_of = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="duplicates"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["latitude", "longitude"]),
            models.Index(fields=["issue_type", "status"]),
            models.Index(fields=["department", "priority_score"]),
            models.Index(fields=["created_at"]),
        ]
        ordering = ["-priority_score", "-created_at"]

    def __str__(self):
        return f"{self.get_issue_type_display()} @ {self.location_label or 'unknown'}"

    @property
    def like_count(self):
        return self.votes.filter(vote_type=VoteType.LIKE).count()

    @property
    def dislike_count(self):
        return self.votes.filter(vote_type=VoteType.DISLIKE).count()

    @property
    def progress(self) -> int:
        return {
            ComplaintStatus.OPEN: 10,
            ComplaintStatus.IN_PROGRESS: 50,
            ComplaintStatus.AWAITING_CONFIRMATION: 90,
            ComplaintStatus.CLOSED: 100,
            ComplaintStatus.RESOLVED: 100,
            ComplaintStatus.REJECTED: 0,
            ComplaintStatus.REOPENED: 25,
        }.get(self.status, 10)

    def set_status(self, new_status: str, officer, reason: str = None):
        transitions = {
            ComplaintStatus.OPEN: {ComplaintStatus.IN_PROGRESS, ComplaintStatus.REJECTED},
            ComplaintStatus.REOPENED: {ComplaintStatus.IN_PROGRESS, ComplaintStatus.REJECTED},
            ComplaintStatus.IN_PROGRESS: {ComplaintStatus.AWAITING_CONFIRMATION, ComplaintStatus.REJECTED},
        }
        if new_status not in transitions.get(self.status, set()):
            raise ValueError(f"Cannot change complaint from {self.status} to {new_status}")
        if new_status in (ComplaintStatus.REJECTED, ComplaintStatus.AWAITING_CONFIRMATION) and not reason:
            raise ValueError("A note is required for this status change")

        self.status = new_status
        self.status_updated_by = officer
        self.status_updated_at = timezone.now()
        if reason is not None:
            self.officer_note = reason

        self.save(update_fields=["status", "status_updated_by", "status_updated_at", "officer_note"])
        if new_status == ComplaintStatus.AWAITING_CONFIRMATION:
            Resolution.objects.create(
                complaint=self,
                department=self.department,
                officer=officer,
                action_taken=reason,
            )

    def save(self, *args, **kwargs):
        if not self.title:
            self.title = (self.description[:60] + "...") if len(self.description) > 60 else self.description
        super().save(*args, **kwargs)
        if not self.report_number:
            self.report_number = self._generate_report_number()
            super().save(update_fields=["report_number"])

    def _generate_report_number(self) -> str:
        dept_code = (self.department.slug[:5].upper() if self.department_id else "GEN")
        year = datetime.datetime.now().year
        short_id = str(self.id).split("-")[0].upper()[:4]
        return f"REF-CP-{dept_code}-{year}-{short_id}"


class CivicIssueStatus(models.TextChoices):
    OPEN = "open", "Open"
    IN_PROGRESS = "in_progress", "In Progress"
    AWAITING_CITIZEN_CONFIRMATION = "awaiting_citizen_confirmation", "Awaiting Citizen Confirmation"
    CLOSED = "closed", "Closed"
    REOPENED = "reopened", "Reopened"


class CivicIssue(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=200)
    category = models.CharField(max_length=30, choices=IssueType.choices)
    department = models.ForeignKey(Department, on_delete=models.SET_NULL, null=True, blank=True, related_name="civic_issues")
    latitude = models.FloatField()
    longitude = models.FloatField()
    location_label = models.CharField(max_length=255, blank=True)
    ward = models.CharField(max_length=100, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=100, blank=True)
    severity_score = models.PositiveSmallIntegerField(default=50, validators=[MinValueValidator(0), MaxValueValidator(100)])
    duplicate_score = models.PositiveSmallIntegerField(default=0, validators=[MinValueValidator(0), MaxValueValidator(100)])
    pending_days_score = models.PositiveSmallIntegerField(default=0, validators=[MinValueValidator(0), MaxValueValidator(100)])
    area_need_score = models.PositiveSmallIntegerField(default=0, validators=[MinValueValidator(0), MaxValueValidator(100)])
    priority_score = models.FloatField(default=0)
    status = models.CharField(max_length=32, choices=CivicIssueStatus.choices, default=CivicIssueStatus.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-priority_score", "-created_at"]

    def __str__(self):
        return self.title


class IssueReport(models.Model):
    complaint = models.ForeignKey(Complaint, on_delete=models.CASCADE, related_name="issue_links")
    civic_issue = models.ForeignKey(CivicIssue, on_delete=models.CASCADE, related_name="report_links")
    is_verified = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["complaint", "civic_issue"], name="unique_complaint_civic_issue"),
        ]
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from complaints.services import calculate_issue_priority
        calculate_issue_priority(self.civic_issue)

    def delete(self, *args, **kwargs):
        issue = self.civic_issue
        super().delete(*args, **kwargs)
        from complaints.services import calculate_issue_priority
        calculate_issue_priority(issue)


class IssueUpdate(models.Model):
    civic_issue = models.ForeignKey(CivicIssue, on_delete=models.CASCADE, related_name="updates")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="civic_issue_updates")
    message = models.TextField()
    status = models.CharField(max_length=32, choices=CivicIssueStatus.choices)
    created_at = models.DateTimeField(auto_now_add=True)


class CitizenConfirmation(models.Model):
    resolution = models.OneToOneField("Resolution", on_delete=models.CASCADE, related_name="citizen_confirmation")
    citizen = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="civic_confirmations")
    is_fixed = models.BooleanField()
    feedback = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


# ─────────────────────────────────────────────────────────────
# VOTES
# ─────────────────────────────────────────────────────────────

class ComplaintVote(models.Model):
    complaint = models.ForeignKey(Complaint, on_delete=models.CASCADE, related_name="votes")
    voter = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="votes")
    vote_type = models.CharField(max_length=10, choices=VoteType.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("complaint", "voter")
        indexes = [models.Index(fields=["complaint", "vote_type"])]

    def __str__(self):
        return f"{self.vote_type} on {self.complaint_id} by {self.voter_id}"


# ─────────────────────────────────────────────────────────────
# RESOLUTION LOG - officer accountability
# ─────────────────────────────────────────────────────────────

class Resolution(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    complaint = models.ForeignKey(Complaint, on_delete=models.SET_NULL, null=True, blank=True, related_name="resolutions")
    civic_issue = models.ForeignKey(CivicIssue, on_delete=models.SET_NULL, null=True, blank=True, related_name="resolutions")
    after_photo = models.ImageField(upload_to="resolution-after/", null=True, blank=True)
    department = models.ForeignKey(Department, on_delete=models.SET_NULL, null=True, related_name="resolutions")
    officer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="resolutions_logged")
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="submitted_resolutions")

    action_taken = models.TextField()
    submitted_at = models.DateTimeField(default=timezone.now)
    resolved_at = models.DateTimeField(auto_now_add=True)

    turned_out_ineffective = models.BooleanField(default=False)
    ineffective_flagged_at = models.DateTimeField(null=True, blank=True)
    citizen_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="confirmed_resolutions",
    )
    citizen_confirmed_at = models.DateTimeField(null=True, blank=True)
    citizen_feedback = models.TextField(blank=True)
    reopened_by_complaint = models.ForeignKey(
        Complaint, on_delete=models.SET_NULL, null=True, blank=True, related_name="reopens_resolution"
    )

    class Meta:
        ordering = ["-resolved_at"]

    def __str__(self):
        return f"Resolution for {self.civic_issue_id or self.complaint_id} by {self.department}"


class ActivistApplication(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    applicant = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="activist_applications")
    organization_name = models.CharField(max_length=200)
    organization_type = models.CharField(max_length=100)
    identity_or_registration_reference = models.CharField(max_length=200)
    operating_area = models.CharField(max_length=255)
    motivation = models.TextField()
    supporting_document = models.FileField(upload_to="activist-applications/", blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_activist_applications")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class Conversation(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"

    civic_issue = models.ForeignKey(CivicIssue, on_delete=models.CASCADE, related_name="conversations")
    activist = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="activist_conversations")
    authority_officer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="authority_conversations")
    department = models.ForeignKey(Department, on_delete=models.CASCADE, related_name="conversations")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    is_escalated = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    last_message_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["civic_issue", "activist", "authority_officer"], condition=models.Q(status="open"), name="unique_active_issue_activist_officer_conversation"),
        ]
        ordering = ["-last_message_at"]


class Message(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="civic_messages")
    body = models.TextField()
    attachment = models.FileField(upload_to="conversation-attachments/", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)
    is_internal_note = models.BooleanField(default=False)

    class Meta:
        ordering = ["created_at"]


class IssueReference(models.Model):
    class RelationType(models.TextChoices):
        RELATED = "related", "Related"
        DUPLICATE_CANDIDATE = "duplicate_candidate", "Duplicate candidate"
        EVIDENCE = "evidence", "Evidence"
        FOLLOW_UP = "follow_up", "Follow-up"

    source_complaint = models.ForeignKey(Complaint, on_delete=models.CASCADE, related_name="issue_references_from")
    referenced_complaint = models.ForeignKey(Complaint, on_delete=models.CASCADE, null=True, blank=True, related_name="issue_references_to_complaints")
    referenced_civic_issue = models.ForeignKey(CivicIssue, on_delete=models.CASCADE, null=True, blank=True, related_name="issue_references_to")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="issue_references_created")
    relation_type = models.CharField(max_length=20, choices=RelationType.choices)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=(models.Q(referenced_complaint__isnull=False, referenced_civic_issue__isnull=True) | models.Q(referenced_complaint__isnull=True, referenced_civic_issue__isnull=False)), name="issue_reference_exactly_one_target"),
        ]


class ResolutionReaction(models.Model):
    class Reaction(models.TextChoices):
        LIKE = "like", "Like"
        DISLIKE = "dislike", "Dislike"

    resolution = models.ForeignKey(Resolution, on_delete=models.CASCADE, related_name="reactions")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="resolution_reactions")
    reaction = models.CharField(max_length=7, choices=Reaction.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["resolution", "user"], name="unique_resolution_user_reaction"),
        ]


# ─────────────────────────────────────────────────────────────
# COMMENT - citizen/officer thread, matches frontend contract exactly
# (author_type: RESIDENT | OFFICER | SYSTEM, author_name: free text)
# ─────────────────────────────────────────────────────────────

class AuthorType(models.TextChoices):
    RESIDENT = "RESIDENT", "Resident"
    OFFICER = "OFFICER", "Officer"
    ACTIVIST = "ACTIVIST", "Verified Activist"
    SYSTEM = "SYSTEM", "System"


class Comment(models.Model):
    id = models.AutoField(primary_key=True)  # simple incrementing id, matches frontend's mock ids (101, 102...)
    complaint = models.ForeignKey(Complaint, on_delete=models.CASCADE, related_name="comments")
    message = models.TextField()
    author_type = models.CharField(max_length=10, choices=AuthorType.choices)
    author_name = models.CharField(max_length=150)
    author_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.author_type} comment on {self.complaint_id}"


# ─────────────────────────────────────────────────────────────
# PRIORITY CALCULATION
# ─────────────────────────────────────────────────────────────

def recalculate_priority(complaint: Complaint, recurrence_weight: float = 0.0) -> float:
    canonical = complaint
    while canonical.duplicate_of_id:
        canonical = canonical.duplicate_of

    linked_reports = canonical.duplicates.count()
    likes = canonical.votes.filter(vote_type=VoteType.LIKE).count()
    dislikes = canonical.votes.filter(vote_type=VoteType.DISLIKE).count()
    age_days = max(0, (timezone.now() - canonical.created_at).days)
    report_support = min(100, linked_reports * 10 + max(0, likes - dislikes) * 5)
    pending_age = min(100, age_days * (100 / 30))
    score = (
        canonical.severity_score * 0.40
        + report_support * 0.20
        + pending_age * 0.20
        + canonical.area_need_score * 0.20
        + recurrence_weight
    )
    canonical.priority_score = round(min(100, max(0, score)), 2)
    canonical.last_priority_update = timezone.now()
    canonical.save(update_fields=["priority_score", "last_priority_update"])
    return canonical.priority_score


def refresh_priority_if_stale(complaint: Complaint) -> float:
    if timezone.now() - complaint.last_priority_update >= datetime.timedelta(days=1):
        canonical = complaint
        while canonical.duplicate_of_id:
            canonical = canonical.duplicate_of
        recurrence_weight = 0 if canonical.recurrence_count == 0 else (3 if canonical.recurrence_count <= 2 else 6)
        return recalculate_priority(canonical, recurrence_weight=recurrence_weight)
    return complaint.priority_score


# ─────────────────────────────────────────────────────────────
# IMAGE DUPLICATE DETECTION (Cloudinary pHash)
# ─────────────────────────────────────────────────────────────

def hamming_distance(hash1: str, hash2: str) -> int:
    return bin(int(hash1, 16) ^ int(hash2, 16)).count("1")


def find_duplicate_complaint(new_phash: str, latitude: float, longitude: float,
                              radius_meters: float = 300, threshold: int = 10):
    if not new_phash or (latitude == 0 and longitude == 0):
        return None
    from math import asin, cos, radians, sin, sqrt

    earth_radius_meters = 6_371_000
    candidates = Complaint.objects.exclude(image_phash__isnull=True).exclude(image_phash="")
    for candidate in candidates:
        if candidate.latitude == 0 and candidate.longitude == 0:
            continue
        lat_delta = radians(candidate.latitude - latitude)
        lon_delta = radians(candidate.longitude - longitude)
        haversine = (
            sin(lat_delta / 2) ** 2
            + cos(radians(latitude)) * cos(radians(candidate.latitude)) * sin(lon_delta / 2) ** 2
        )
        distance = 2 * earth_radius_meters * asin(sqrt(haversine))
        if distance <= radius_meters and hamming_distance(new_phash, candidate.image_phash) <= threshold:
            return candidate
    return None
