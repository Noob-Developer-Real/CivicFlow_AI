"""
complaint/serializers.py
==========================
All imports come from complaint.models now - single app, no cross-app
references needed.
"""

from rest_framework import serializers
from complaints.models import CivicIssue, Complaint, ComplaintStatus, Comment, IssueType


STATUS_TO_FRONTEND = {
    ComplaintStatus.OPEN: "OPEN",
    ComplaintStatus.IN_PROGRESS: "IN_REVIEW",
    ComplaintStatus.AWAITING_CONFIRMATION: "AWAITING_CONFIRMATION",
    ComplaintStatus.CLOSED: "CLOSED",
    ComplaintStatus.RESOLVED: "AWAITING_CONFIRMATION",
    ComplaintStatus.REJECTED: "REJECTED",
    ComplaintStatus.REOPENED: "REOPENED",
}
STATUS_FROM_FRONTEND = {
    "OPEN": ComplaintStatus.OPEN,
    "IN_REVIEW": ComplaintStatus.IN_PROGRESS,
    "INVESTIGATING": ComplaintStatus.IN_PROGRESS,
    "RESOLVED": ComplaintStatus.AWAITING_CONFIRMATION,
    "AWAITING_CONFIRMATION": ComplaintStatus.AWAITING_CONFIRMATION,
    "REJECTED": ComplaintStatus.REJECTED,
}


class ComplaintSerializer(serializers.ModelSerializer):
    location = serializers.CharField(source="location_label")
    city = serializers.CharField(read_only=True)
    state = serializers.CharField(read_only=True)
    country = serializers.CharField(read_only=True)
    status = serializers.SerializerMethodField()
    category = serializers.CharField(source="get_issue_type_display")
    upvotes = serializers.SerializerMethodField()
    downvotes = serializers.SerializerMethodField()
    comments_count = serializers.SerializerMethodField()
    assigned_to = serializers.SerializerMethodField()
    progress = serializers.IntegerField(read_only=True)
    resolution_text = serializers.CharField(source="officer_note", allow_null=True)
    confidence = serializers.SerializerMethodField()
    department = serializers.SerializerMethodField()
    priority_score = serializers.SerializerMethodField()
    severity_score = serializers.SerializerMethodField()
    area_need_score = serializers.SerializerMethodField()
    duplicate_score = serializers.SerializerMethodField()
    pending_days_score = serializers.SerializerMethodField()
    canonical_report_id = serializers.SerializerMethodField()
    linked_report_count = serializers.SerializerMethodField()

    class Meta:
        model = Complaint
        fields = [
            "id", "title", "description", "location", "status", "category",
            "created_at", "upvotes", "downvotes", "comments_count",
            "assigned_to", "progress", "resolution_text", "confidence",
            "department", "priority_score", "severity_score", "area_need_score",
            "duplicate_score", "pending_days_score",
            "canonical_report_id", "linked_report_count", "image_url", "report_number",
            "city", "state", "country",
        ]

    def get_status(self, obj):
        return STATUS_TO_FRONTEND.get(obj.status, "OPEN")

    def get_upvotes(self, obj):
        return obj.like_count

    def get_downvotes(self, obj):
        return obj.dislike_count

    def get_comments_count(self, obj):
        return obj.comments.count()

    def get_assigned_to(self, obj):
        return obj.department.name if obj.department else None

    def get_confidence(self, obj):
        return int(round(obj.routing_confidence)) if obj.routing_confidence is not None else None

    def get_department(self, obj):
        return obj.department.name if obj.department else None

    def _issue_for(self, obj):
        link = obj.issue_links.select_related("civic_issue").first()
        return link.civic_issue if link else None

    def get_priority_score(self, obj):
        issue = self._issue_for(obj)
        return issue.priority_score if issue else obj.priority_score

    def get_severity_score(self, obj):
        issue = self._issue_for(obj)
        return issue.severity_score if issue else obj.severity_score

    def get_area_need_score(self, obj):
        issue = self._issue_for(obj)
        return issue.area_need_score if issue else obj.area_need_score

    def get_duplicate_score(self, obj):
        issue = self._issue_for(obj)
        if not issue:
            return 0
        return issue.duplicate_score

    def get_pending_days_score(self, obj):
        issue = self._issue_for(obj)
        if not issue:
            return 0
        return issue.pending_days_score

    def get_canonical_report_id(self, obj):
        return str(obj.duplicate_of_id or obj.pk)

    def get_linked_report_count(self, obj):
        canonical = obj.duplicate_of or obj
        return canonical.duplicates.count()


class ComplaintCreateSerializer(serializers.ModelSerializer):
    category = serializers.CharField(write_only=True)
    location = serializers.CharField(source="location_label", required=False, allow_blank=True, max_length=255)
    latitude = serializers.FloatField(required=False, default=0, min_value=-90, max_value=90)
    longitude = serializers.FloatField(required=False, default=0, min_value=-180, max_value=180)
    city = serializers.CharField(required=False, allow_blank=True, max_length=100)
    state = serializers.CharField(required=False, allow_blank=True, max_length=100)
    country = serializers.CharField(required=False, allow_blank=True, max_length=100)
    department_id = serializers.UUIDField(required=False)

    class Meta:
        model = Complaint
        fields = ["title", "description", "category", "location", "latitude", "longitude", "city", "state", "country", "department_id"]

    def validate(self, attrs):
        latitude = attrs.get("latitude", 0)
        longitude = attrs.get("longitude", 0)
        if latitude == 0 and longitude == 0:
            raise serializers.ValidationError({"coordinates": "A real map pin or current location is required; 0,0 is not accepted."})
        return attrs

    def validate_description(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Description cannot be blank.")
        if len(value) > 5000:
            raise serializers.ValidationError("Description must be at most 5000 characters.")
        return value

    def validate_title(self, value):
        return value.strip()

    def validate_category(self, value):
        normalized = value.strip().lower().replace(" ", "_")
        for choice_value, display in IssueType.choices:
            if display.lower() == value.strip().lower() or choice_value == normalized:
                return choice_value
        return IssueType.OTHER


class CivicIssueSerializer(serializers.ModelSerializer):
    category = serializers.CharField(source="get_category_display")
    department = serializers.CharField(source="department.name", allow_null=True)

    class Meta:
        model = CivicIssue
        fields = [
            "id", "title", "category", "department", "latitude", "longitude",
            "location_label", "severity_score", "duplicate_score",
            "pending_days_score", "area_need_score", "priority_score", "status",
            "created_at", "updated_at",
        ]


class CommentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Comment
        fields = ["id", "message", "author_type", "author_name", "created_at"]


class InsightSerializer(serializers.Serializer):
    pattern_explanation = serializers.CharField()
    confidence_level = serializers.CharField()
    recurring_count = serializers.IntegerField()
    failed_repairs_count = serializers.IntegerField()