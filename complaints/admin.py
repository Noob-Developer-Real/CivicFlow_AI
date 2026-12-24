from django.contrib import admin
from django.utils import timezone
from complaints.models import (
	CivicIssue,
	CitizenConfirmation,
	Complaint,
	ComplaintVote,
	Comment,
	Department,
	IssueReport,
	IssueUpdate,
	Resolution,
	ActivistApplication,
	Conversation,
	Message,
	IssueReference,
	ResolutionReaction,
	DepartmentRegistration,
	DepartmentRegistrationStatus,
	recalculate_priority,
)


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
	list_display = ("name", "slug", "city", "state", "coverage_zone", "contact_email", "created_at")
	search_fields = ("name", "slug", "description", "city", "state", "coverage_zone", "service_areas")
	prepopulated_fields = {"slug": ("name",)}


@admin.register(DepartmentRegistration)
class DepartmentRegistrationAdmin(admin.ModelAdmin):
	list_display = ("name", "city", "state", "country", "contact_email", "status", "created_at")
	list_filter = ("status", "country", "state", "city")
	search_fields = ("name", "contact_name", "contact_email", "applicant_username")
	readonly_fields = ("id", "applicant_password_hash", "reviewed_by", "reviewed_at", "created_department", "created_at")
	actions = ("approve_selected_departments", "reject_selected_departments")

	@admin.action(description="Approve selected department registrations")
	def approve_selected_departments(self, request, queryset):
		from complaints.services import DepartmentRegistrationError, approve_department_registration
		approved = 0
		for registration in queryset.filter(status=DepartmentRegistrationStatus.PENDING):
			try:
				approve_department_registration(registration, request.user)
				approved += 1
			except DepartmentRegistrationError:
				continue
		self.message_user(request, f"Approved {approved} department registration(s).")

	@admin.action(description="Reject selected department registrations")
	def reject_selected_departments(self, request, queryset):
		from complaints.services import DepartmentRegistrationError, reject_department_registration
		rejected = 0
		for registration in queryset.filter(status=DepartmentRegistrationStatus.PENDING):
			try:
				reject_department_registration(registration, request.user, "Application rejected by administrator.")
				rejected += 1
			except DepartmentRegistrationError:
				continue
		self.message_user(request, f"Rejected {rejected} department registration(s).")


@admin.register(Complaint)
class ComplaintAdmin(admin.ModelAdmin):
	list_display = (
		"report_number", "title", "issue_type", "department", "status",
		"priority_score", "severity_score", "created_at",
	)
	list_filter = ("status", "issue_type", "department", "routed_automatically")
	search_fields = ("report_number", "title", "description", "location_label")
	readonly_fields = ("id", "report_number", "created_at", "updated_at", "last_priority_update")
	autocomplete_fields = ("submitted_by", "status_updated_by", "department", "duplicate_of")
	date_hierarchy = "created_at"

	def save_model(self, request, obj, form, change):
		super().save_model(request, obj, form, change)
		if {"severity_score", "area_need_score"} & set(form.changed_data):
			recalculate_priority(obj)


@admin.register(CivicIssue)
class CivicIssueAdmin(admin.ModelAdmin):
	list_display = ("title", "category", "department", "status", "priority_score", "created_at")
	list_filter = ("status", "category", "department")
	search_fields = ("title", "location_label")

	def save_model(self, request, obj, form, change):
		super().save_model(request, obj, form, change)
		from complaints.services import calculate_issue_priority
		calculate_issue_priority(obj)


@admin.register(IssueReport)
class IssueReportAdmin(admin.ModelAdmin):
	list_display = ("complaint", "civic_issue", "is_verified", "created_at")
	list_filter = ("is_verified",)


@admin.register(IssueUpdate)
class IssueUpdateAdmin(admin.ModelAdmin):
	list_display = ("civic_issue", "actor", "status", "created_at")
	list_filter = ("status",)


@admin.register(CitizenConfirmation)
class CitizenConfirmationAdmin(admin.ModelAdmin):
	list_display = ("resolution", "citizen", "is_fixed", "created_at")
	list_filter = ("is_fixed",)


@admin.register(ActivistApplication)
class ActivistApplicationAdmin(admin.ModelAdmin):
	list_display = ("applicant", "organization_name", "organization_type", "status", "created_at")
	list_filter = ("status", "organization_type")
	search_fields = ("organization_name", "identity_or_registration_reference", "applicant__username")

	@admin.action(description="Approve selected activist applications")
	def approve_activists(self, request, queryset):
		approved = 0
		for application in queryset.filter(status=ActivistApplication.Status.PENDING):
			application.applicant.set_activist_verified(True)
			application.status = ActivistApplication.Status.APPROVED
			application.reviewed_by = request.user
			application.reviewed_at = timezone.now()
			application.save(update_fields=["status", "reviewed_by", "reviewed_at"])
			approved += 1
		self.message_user(request, f"Approved {approved} activist application(s).")

	@admin.action(description="Reject selected activist applications")
	def reject_activists(self, request, queryset):
		rejected = 0
		for application in queryset.filter(status=ActivistApplication.Status.PENDING):
			application.status = ActivistApplication.Status.REJECTED
			application.reviewed_by = request.user
			application.reviewed_at = timezone.now()
			application.review_note = application.review_note or "Application rejected by administrator."
			application.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])
			application.applicant.set_activist_verified(False)
			rejected += 1
		self.message_user(request, f"Rejected {rejected} activist application(s).")

	actions = ("approve_activists", "reject_activists")


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
	list_display = ("civic_issue", "activist", "authority_officer", "department", "status", "is_escalated", "last_message_at")
	list_filter = ("status", "is_escalated", "department")
	search_fields = ("civic_issue__title", "activist__username", "authority_officer__username")


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
	list_display = ("conversation", "sender", "is_internal_note", "created_at", "read_at")
	list_filter = ("is_internal_note", "created_at")
	search_fields = ("body", "sender__username")


@admin.register(IssueReference)
class IssueReferenceAdmin(admin.ModelAdmin):
	list_display = ("source_complaint", "relation_type", "referenced_complaint", "referenced_civic_issue", "created_by", "created_at")
	list_filter = ("relation_type", "created_at")


@admin.register(ResolutionReaction)
class ResolutionReactionAdmin(admin.ModelAdmin):
	list_display = ("resolution", "user", "reaction", "created_at")
	list_filter = ("reaction", "created_at")


@admin.register(Resolution)
class ResolutionAdmin(admin.ModelAdmin):
	list_display = ("civic_issue", "complaint", "department", "officer", "resolved_at", "turned_out_ineffective", "citizen_confirmed_at")
	list_filter = ("turned_out_ineffective", "department", "resolved_at")
	search_fields = ("complaint__report_number", "action_taken", "citizen_feedback")
	readonly_fields = ("id", "resolved_at", "citizen_confirmed_at")


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
	list_display = ("complaint", "author_type", "author_name", "created_at")
	list_filter = ("author_type", "created_at")
	search_fields = ("message", "author_name", "complaint__report_number")
	readonly_fields = ("created_at",)


@admin.register(ComplaintVote)
class ComplaintVoteAdmin(admin.ModelAdmin):
	list_display = ("complaint", "voter", "vote_type", "created_at")
	list_filter = ("vote_type", "created_at")
	search_fields = ("complaint__report_number", "voter__username")
