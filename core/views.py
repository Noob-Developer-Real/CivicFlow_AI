from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.hashers import make_password
from django.utils.text import slugify
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db.models import Count, Q
from django.db import IntegrityError, transaction
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST
from rest_framework.decorators import api_view
from rest_framework.response import Response
from complaints.models import (
	Complaint,
	ComplaintStatus,
	Department,
	DepartmentRegistration,
	DepartmentRegistrationStatus,
	IssueType,
	CivicIssue,
	CivicIssueStatus,
	ActivistApplication,
	Conversation,
	Message,
	IssueReference,
	ResolutionReaction,
	refresh_priority_if_stale,
)
from services.permissions import can_submit_complaint, can_view_department_dashboard

User = get_user_model()


def _department_jurisdiction(queryset, department):
	"""Keep department queues scoped without rejecting sub-city names such as West Delhi."""
	if department.country:
		queryset = queryset.filter(Q(country__iexact=department.country) | Q(country=""))
	if department.state:
		queryset = queryset.filter(Q(state__iexact=department.state) | Q(state=""))
	if department.city:
		queryset = queryset.filter(
			Q(city__iexact=department.city)
			| Q(city__icontains=department.city)
			| Q(city="")
		)
	return queryset


def home(request):
	reports = Complaint.objects.select_related("department").filter(
		duplicate_of__isnull=True
	)
	search = request.GET.get("search", "").strip()
	if search:
		reports = reports.filter(
			Q(title__icontains=search) | Q(description__icontains=search) | Q(location_label__icontains=search)
		)
	report_list = list(reports.order_by("-priority_score", "-created_at")[:30])
	from complaints.services import calculate_issue_priority, sync_complaint_priority_from_issue
	for report in report_list:
		link = report.issue_links.select_related("civic_issue").first()
		if link:
			calculate_issue_priority(link.civic_issue)
			sync_complaint_priority_from_issue(report, link.civic_issue)
	for report in report_list:
		refresh_priority_if_stale(report)
	report_list.sort(key=lambda report: (report.priority_score, report.created_at), reverse=True)
	context = {
		"reports": report_list,
		"total_reports": Complaint.objects.count(),
		"active_reports": Complaint.objects.filter(status__in=[
			ComplaintStatus.OPEN, ComplaintStatus.IN_PROGRESS,
			ComplaintStatus.AWAITING_CONFIRMATION, ComplaintStatus.REOPENED,
		]).count(),
		"closed_reports": Complaint.objects.filter(status=ComplaintStatus.CLOSED).count(),
		"awaiting_confirmation": Complaint.objects.filter(status=ComplaintStatus.AWAITING_CONFIRMATION).count(),
		"departments": Department.objects.annotate(report_count=Count("complaints")),
	}
	return render(request, "home.html", context)


def about_page(request):
	return render(request, "about.html")


def reports_page(request):
	reports = Complaint.objects.select_related("department", "submitted_by").filter(duplicate_of__isnull=True)
	search = request.GET.get("search", "").strip()
	category = request.GET.get("category", "").strip()
	status_filter = request.GET.get("status", "").strip()
	if search:
		reports = reports.filter(Q(title__icontains=search) | Q(description__icontains=search) | Q(location_label__icontains=search) | Q(city__icontains=search))
	if category in dict(IssueType.choices):
		reports = reports.filter(issue_type=category)
	if status_filter in dict(ComplaintStatus.choices):
		reports = reports.filter(status=status_filter)
	group_by = request.GET.get("group_by", "state")
	if group_by not in {"country", "state", "city"}:
		group_by = "state"
	location_rows = list(
		reports.values(group_by).annotate(total=Count("id")).order_by("-total", group_by)[:6]
	)
	location_maximum = max((row["total"] for row in location_rows), default=1)
	for row in location_rows:
		row["label"] = row.get(group_by) or "Location not specified"
		row["width"] = max(8, round(row["total"] * 100 / location_maximum))
	page_obj = Paginator(reports.order_by("-created_at"), 15).get_page(request.GET.get("page"))
	from complaints.services import calculate_issue_priority, sync_complaint_priority_from_issue
	for report in page_obj.object_list:
		link = report.issue_links.select_related("civic_issue").first()
		if link:
			calculate_issue_priority(link.civic_issue)
			sync_complaint_priority_from_issue(report, link.civic_issue)
	return render(request, "reports.html", {
		"page_obj": page_obj,
		"issue_types": IssueType.choices,
		"issue_statuses": ComplaintStatus.choices,
		"selected_category": category,
		"selected_status": status_filter,
		"search": search,
		"group_by": group_by,
		"location_rows": location_rows,
		"departments": Department.objects.filter(is_active=True).order_by("state", "city", "name"),
	})


def report_page(request):
	if not request.user.is_authenticated:
		return redirect("login-page")
	if not can_submit_complaint(request.user):
		return render(request, "forbidden.html", status=403)
	from complaints.models import IssueType
	return render(request, "report.html", {"issue_types": IssueType.choices})


def complaint_page(request, pk):
	complaint = get_object_or_404(
		Complaint.objects.select_related("department", "submitted_by"), pk=pk
	)
	issue = None
	issue_link = complaint.issue_links.select_related("civic_issue").first()
	if issue_link:
		issue = issue_link.civic_issue
		from complaints.services import calculate_issue_priority, sync_complaint_priority_from_issue
		calculate_issue_priority(issue)
		sync_complaint_priority_from_issue(complaint, issue)
	issue_updates = issue.updates.select_related("actor").order_by("created_at") if issue else []
	resolutions = issue.resolutions.select_related("officer", "department", "citizen_confirmed_by").prefetch_related("reactions").order_by("-resolved_at") if issue else []
	for resolution in resolutions:
		reactions = list(resolution.reactions.all())
		resolution.helpful_count = sum(reaction.reaction == "like" for reaction in reactions)
		resolution.not_convincing_count = sum(reaction.reaction == "dislike" for reaction in reactions)
	public_messages = Message.objects.filter(
		conversation__civic_issue=issue,
		is_internal_note=False,
	).select_related("conversation", "sender").order_by("created_at") if issue else Message.objects.none()
	active_conversation = None
	if request.user.is_authenticated and request.user.is_activist and issue:
		active_conversation = Conversation.objects.filter(civic_issue=issue, activist=request.user).exclude(status=Conversation.Status.CLOSED).first()
	return render(request, "complaint.html", {
		"complaint": complaint,
		"issue": issue,
		"issue_updates": issue_updates,
		"resolutions": resolutions,
		"public_messages": public_messages,
		"active_conversation": active_conversation,
	})


def department_page(request):
	if not request.user.is_authenticated or not request.user.department_id:
		return render(request, "forbidden.html", status=403)
	if not can_view_department_dashboard(request.user, request.user.department):
		return render(request, "forbidden.html", status=403)
	if not request.user.department.is_active:
		return render(request, "forbidden.html", status=403)

	status_filter = request.GET.get("status", "active")
	search = request.GET.get("search", "").strip()
	category = request.GET.get("category", "").strip()
	issues = CivicIssue.objects.filter(department=request.user.department)
	department = request.user.department
	issues = _department_jurisdiction(issues, department)
	if status_filter == "active":
		issues = issues.filter(status__in=[CivicIssueStatus.OPEN, CivicIssueStatus.IN_PROGRESS, CivicIssueStatus.AWAITING_CITIZEN_CONFIRMATION, CivicIssueStatus.REOPENED])
	elif status_filter in dict(CivicIssueStatus.choices):
		issues = issues.filter(status=status_filter)
	if search:
		issues = issues.filter(Q(title__icontains=search) | Q(location_label__icontains=search) | Q(report_links__complaint__report_number__icontains=search)).distinct()
	if category:
		issues = issues.filter(category=category)
	issues = list(issues.select_related("department").prefetch_related("report_links__complaint", "resolutions", "updates").order_by("-priority_score", "-created_at"))
	from complaints.services import calculate_issue_priority
	for issue in issues:
		calculate_issue_priority(issue)
		issue.primary_report = next((link.complaint for link in issue.report_links.all()), None)
		issue.latest_update = next(iter(issue.updates.all().order_by("-created_at")), None)

	department_issues = _department_jurisdiction(CivicIssue.objects.filter(department=department), department)
	active_count = department_issues.filter(status__in=[CivicIssueStatus.OPEN, CivicIssueStatus.IN_PROGRESS, CivicIssueStatus.AWAITING_CITIZEN_CONFIRMATION, CivicIssueStatus.REOPENED]).count()
	closed_count = department_issues.filter(status=CivicIssueStatus.CLOSED).count()
	awaiting_count = department_issues.filter(status=CivicIssueStatus.AWAITING_CITIZEN_CONFIRMATION).count()
	context = {
		"department": request.user.department,
		"issues": issues,
		"status_filter": status_filter,
		"category_filter": category,
		"active_count": active_count,
		"closed_count": closed_count,
		"awaiting_count": awaiting_count,
		"issue_types": IssueType.choices,
		"issue_statuses": CivicIssueStatus.choices,
	}
	return render(request, "department.html", context)


def analytics_page(request):
	categories = list(Complaint.objects.values("issue_type").annotate(total=Count("id")))
	category_totals = []
	for row in categories:
		issue_type = next((choice for choice in Complaint._meta.get_field("issue_type").choices if choice[0] == row["issue_type"]), None)
		category_totals.append({
			"label": issue_type[1] if issue_type else row["issue_type"],
			"total": row["total"],
		})
	maximum = max((row["total"] for row in category_totals), default=0) or 1
	for row in category_totals:
		row["width"] = max(4, round(row["total"] * 100 / maximum))

	departments = list(
		Department.objects.annotate(total=Count("complaints")).values("name", "total").order_by("name")
	)
	department_maximum = max((row["total"] for row in departments), default=0) or 1
	for row in departments:
		row["width"] = max(4, round(row["total"] * 100 / department_maximum))

	return render(request, "analytics.html", {
		"total_reports": Complaint.objects.count(),
		"active_reports": Complaint.objects.filter(status__in=[
			ComplaintStatus.OPEN, ComplaintStatus.IN_PROGRESS,
			ComplaintStatus.AWAITING_CONFIRMATION, ComplaintStatus.REOPENED,
		]).count(),
		"closed_reports": Complaint.objects.filter(status=ComplaintStatus.CLOSED).count(),
		"categories": category_totals,
		"departments": departments,
	})


@require_http_methods(["GET", "POST"])
def activist_inbox(request):
	if not request.user.is_authenticated:
		return redirect("login-page")
	approved_application = ActivistApplication.objects.filter(applicant=request.user, status=ActivistApplication.Status.APPROVED).exists()
	if approved_application and not request.user.is_activist:
		request.user.set_activist_verified(True)
	if not request.user.is_activist:
		return render(request, "forbidden.html", status=403)
	conversations = Conversation.objects.filter(activist=request.user).select_related("civic_issue", "authority_officer", "department").prefetch_related("messages")
	return render(request, "conversation_inbox.html", {"conversations": conversations, "inbox_title": "My authority conversations"})


@require_http_methods(["GET", "POST"])
def officer_inbox(request):
	if not request.user.is_authenticated or not request.user.department_id:
		return render(request, "forbidden.html", status=403)
	if request.user.role != "officer":
		return render(request, "forbidden.html", status=403)
	conversations = Conversation.objects.filter(authority_officer=request.user, department=request.user.department).select_related("civic_issue", "activist", "department").prefetch_related("messages")
	return render(request, "conversation_inbox.html", {"conversations": conversations, "inbox_title": "Authority conversation inbox"})


@require_http_methods(["GET", "POST"])
def conversation_detail(request, pk):
	conversation = get_object_or_404(Conversation.objects.select_related("civic_issue", "activist", "authority_officer", "department"), pk=pk)
	can_participate = request.user.is_authenticated and (
		request.user.is_staff or request.user.pk in (conversation.activist_id, conversation.authority_officer_id)
	)
	if request.method == "POST":
		if not request.user.is_authenticated:
			return redirect("login-page")
		if not can_participate:
			return render(request, "forbidden.html", status=403)
		body = request.POST.get("body", "").strip()
		is_internal_note = request.POST.get("is_internal_note") == "on"
		if is_internal_note and not (request.user.is_staff or request.user.pk == conversation.authority_officer_id):
			messages.error(request, "Only the responsible authority or admin can add internal notes.")
		elif not body:
			messages.error(request, "Write a message before sending.")
		elif conversation.status == Conversation.Status.CLOSED:
			messages.error(request, "This conversation is closed.")
		else:
			Message.objects.create(conversation=conversation, sender=request.user, body=body, attachment=request.FILES.get("attachment"), is_internal_note=is_internal_note)
			conversation.last_message_at = timezone.now()
			conversation.save(update_fields=["last_message_at"])
			messages.success(request, "Message sent.")
			return redirect("conversation-detail", pk=conversation.pk)
	messages_qs = conversation.messages.select_related("sender").order_by("created_at")
	if not can_participate or not (request.user.is_authenticated and (request.user.is_staff or request.user.pk == conversation.authority_officer_id)):
		messages_qs = messages_qs.filter(is_internal_note=False)
	return render(request, "conversation_detail.html", {"conversation": conversation, "conversation_messages": messages_qs, "can_participate": can_participate})


@require_http_methods(["GET", "POST"])
def department_registration_page(request):
	if request.method == "POST":
		name = request.POST.get("name", "").strip()
		contact_name = request.POST.get("contact_name", "").strip()
		contact_email = request.POST.get("contact_email", "").strip().lower()
		applicant_username = request.POST.get("applicant_username", "").strip()
		password = request.POST.get("password", "")
		city = request.POST.get("city", "").strip()
		state = request.POST.get("state", "").strip()
		country = request.POST.get("country", "").strip()
		description = request.POST.get("description", "").strip()
		if not all((name, contact_name, contact_email, applicant_username, password, city, state, country, description)):
			messages.error(request, "Name, contact, applicant, location, password, and description are required.")
		elif Department.objects.filter(slug__iexact=slugify(name)).exists():
			messages.error(request, "A department with that name is already registered.")
		elif User.objects.filter(username__iexact=applicant_username).exists() or User.objects.filter(email__iexact=contact_email).exists():
			messages.error(request, "That applicant username or email is already registered.")
		else:
			try:
				validate_email(contact_email)
				validate_password(password)
			except ValidationError as error:
				for message in error.messages:
					messages.error(request, message)
			else:
				handles_issue_types = request.POST.getlist("handles_issue_types")
				allowed_types = {value for value, _ in IssueType.choices}
				DepartmentRegistration.objects.create(
					name=name,
					slug=slugify(name),
					description=description,
					contact_name=contact_name,
					contact_email=contact_email,
					contact_phone=request.POST.get("contact_phone", "").strip(),
					official_website=request.POST.get("official_website", "").strip(),
					city=city,
					state=state,
					country=country,
					handles_issue_types=[value for value in handles_issue_types if value in allowed_types],
					applicant_username=applicant_username,
					applicant_email=contact_email,
					applicant_password_hash=make_password(password),
					supporting_document=request.FILES.get("supporting_document"),
				)
				messages.success(request, "Registration submitted. An administrator will review it before activation.")
				return redirect("department-registration-page")
	return render(request, "department_register.html", {"issue_types": IssueType.choices})


@require_http_methods(["GET", "POST"])
def my_reports_page(request):
	if not request.user.is_authenticated:
		return redirect("login-page")
	if request.user.role != "citizen":
		return render(request, "forbidden.html", status=403)
	reports = Complaint.objects.select_related("department").filter(submitted_by=request.user).order_by("-created_at")
	from complaints.services import calculate_issue_priority, sync_complaint_priority_from_issue
	for report in reports:
		link = report.issue_links.select_related("civic_issue").first()
		if link:
			calculate_issue_priority(link.civic_issue)
			sync_complaint_priority_from_issue(report, link.civic_issue)
	awaiting = reports.filter(status=ComplaintStatus.AWAITING_CONFIRMATION)
	return render(request, "my_reports.html", {"reports": reports, "awaiting_count": awaiting.count()})


@require_http_methods(["GET", "POST"])
def activist_application_page(request):
	if not request.user.is_authenticated:
		return redirect("login-page")
	application = ActivistApplication.objects.filter(applicant=request.user).order_by("-created_at").first()
	if application and application.status == ActivistApplication.Status.APPROVED:
		if not request.user.is_activist:
			request.user.set_activist_verified(True)
	elif application and application.status == ActivistApplication.Status.REJECTED:
		if request.user.role == "activist" and not request.user.is_superuser:
			request.user.set_activist_verified(False)
	if request.method == "POST":
		if request.user.is_activist:
			messages.info(request, "Your activist account is already verified.")
		elif application and application.status == ActivistApplication.Status.PENDING:
			messages.info(request, "Your application is already pending review.")
		else:
			organization_name = request.POST.get("organization_name", "").strip()
			organization_type = request.POST.get("organization_type", "").strip()
			identity_reference = request.POST.get("identity_or_registration_reference", "").strip()
			operating_area = request.POST.get("operating_area", "").strip()
			motivation = request.POST.get("motivation", "").strip()
			if not all((organization_name, organization_type, identity_reference, operating_area, motivation)):
				messages.error(request, "All required application fields must be completed.")
			else:
				application = ActivistApplication.objects.create(
					applicant=request.user,
					organization_name=organization_name,
					organization_type=organization_type,
					identity_or_registration_reference=identity_reference,
					operating_area=operating_area,
					motivation=motivation,
					supporting_document=request.FILES.get("supporting_document"),
				)
				messages.success(request, "Application submitted for administrator review.")
	return render(request, "activist_application.html", {"application": application})


def _login_page(request, authority_only=False):
	if request.user.is_authenticated:
		if request.user.role == "officer" and request.user.department_id:
			return redirect("department-page")
		# A citizen or administrator may need to switch into a separate
		# authority account.  Keep the authority sign-in form visible instead
		# of bouncing them back to the home page.
		if not authority_only:
			return redirect("home")
	if request.method == "POST":
		identifier = request.POST.get("username", "").strip()
		password = request.POST.get("password", "")
		username = identifier
		user_match = User.objects.filter(email__iexact=identifier).only("username").first()
		if user_match:
			username = user_match.username
		user = authenticate(request, username=username, password=password)
		if user is None:
			messages.error(request, "Sign-in failed. Check your username/email and password.")
		elif authority_only and (user.role != "officer" or not user.department_id or not user.department.is_active):
			messages.error(request, "This account is not an active department account. Submit an authority registration or ask an administrator to approve it.")
		else:
			login(request, user)
			if user.role == "officer":
				if not user.department_id or not user.department.is_active:
					messages.error(request, "Your authority account is active, but it is not linked to an approved department yet.")
					return redirect("home")
				return redirect("department-page")
			next_url = request.POST.get("next", "")
			if url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
				return redirect(next_url)
			return redirect("home")
	return render(request, "login.html", {
		"next": request.GET.get("next", ""),
		"authority_only": authority_only,
		"switching_account": authority_only and request.user.is_authenticated,
	})


@require_http_methods(["GET", "POST"])
def login_page(request):
	return _login_page(request)


@require_http_methods(["GET", "POST"])
def department_login_page(request):
	return _login_page(request, authority_only=True)


@require_http_methods(["GET", "POST"])
def register_page(request):
	if request.user.is_authenticated:
		return redirect("home")
	if request.method == "POST":
		username = request.POST.get("username", "").strip()
		email = request.POST.get("email", "").strip().lower()
		password = request.POST.get("password", "")
		if not username or not email:
			messages.error(request, "Username and email are required.")
		elif User.objects.filter(username__iexact=username).exists() or User.objects.filter(email__iexact=email).exists():
			messages.error(request, "That username or email is already registered.")
		else:
			try:
				validate_email(email)
				for validator in User._meta.get_field("username").validators:
					validator(username)
				validate_password(password)
			except ValidationError as error:
				for message in error.messages:
					messages.error(request, message)
			else:
				try:
					with transaction.atomic():
						user = User.objects.create_user(username=username, email=email, password=password)
				except IntegrityError:
					messages.error(request, "That username or email is already registered.")
					return render(request, "register.html")
				login(request, user)
				return redirect("home")
	return render(request, "register.html")


@require_POST
def logout_page(request):
	logout(request)
	return redirect("home")


@api_view(["GET"])
def public_analytics(request):
	status_counts = dict(
		Complaint.objects.values_list("status").annotate(total=Count("id"))
	)
	active_statuses = [
		ComplaintStatus.OPEN,
		ComplaintStatus.IN_PROGRESS,
		ComplaintStatus.AWAITING_CONFIRMATION,
		ComplaintStatus.REOPENED,
	]
	return Response({
		"total_reports": Complaint.objects.count(),
		"active_reports": Complaint.objects.filter(status__in=active_statuses).count(),
		"closed_reports": Complaint.objects.filter(status=ComplaintStatus.CLOSED).count(),
		"awaiting_citizen_confirmation": status_counts.get(ComplaintStatus.AWAITING_CONFIRMATION, 0),
		"by_status": status_counts,
		"by_category": list(
			Complaint.objects.values("issue_type").annotate(total=Count("id")).order_by("issue_type")
		),
		"by_department": list(
			Department.objects.annotate(total=Count("complaints")).values("name", "total").order_by("name")
		),
	})
