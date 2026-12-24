from unittest.mock import patch

from django.contrib.auth.hashers import make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from rest_framework.test import APIClient

from authentication.models import User
from complaints.models import (
	Complaint,
	ComplaintStatus,
	CivicIssue,
	Department,
	DepartmentRegistration,
	DepartmentRegistrationStatus,
	IssueType,
	Resolution,
	ActivistApplication,
	Conversation,
	Message,
	IssueReference,
	ResolutionReaction,
	IssueUpdate,
	find_duplicate_complaint,
	recalculate_priority,
)
from complaints.services import (
	InvalidIssueTransition,
	resolve_department,
	approve_department_registration,
	get_or_create_issue_for_complaint,
	submit_resolution,
)
from services.matching import find_duplicate_suggestions


class ComplaintWorkflowTests(TestCase):
	def setUp(self):
		self.department = Department.objects.create(
			slug="roads",
			name="Roads Department",
			handles_issue_types=[IssueType.POTHOLE],
		)
		self.citizen = User.objects.create_user(
			username="citizen", email="citizen@example.test", password="StrongPass!234"
		)
		self.other_citizen = User.objects.create_user(
			username="other", email="other@example.test", password="StrongPass!234"
		)
		self.officer = User.objects.create_user(
			username="officer",
			email="officer@example.test",
			password="StrongPass!234",
			role=User.Role.OFFICER,
			department=self.department,
		)
		self.complaint = Complaint.objects.create(
			title="Deep pothole by the library",
			issue_type=IssueType.POTHOLE,
			description="A deep pothole is damaging cars by the library entrance.",
			latitude=43.6500,
			longitude=-79.3800,
			location_label="Library entrance",
			submitted_by=self.citizen,
			department=self.department,
		)
		self.client = APIClient()

	def test_public_feed_and_detail_are_readable_without_sign_in(self):
		feed = self.client.get("/api/complaints/")
		detail = self.client.get(f"/api/complaints/{self.complaint.pk}/")
		self.assertEqual(feed.status_code, 200)
		self.assertEqual(detail.status_code, 200)

	def test_missing_gemini_key_uses_deterministic_fallback(self):
		with patch.dict("os.environ", {"GEMINI_API_KEY": ""}, clear=False):
			from services.classification import classify_report
			result = classify_report("Deep pothole damaging cars", "pothole")
		self.assertEqual(result["method"], "deterministic")
		self.assertIn(result["issue_type"], [choice[0] for choice in IssueType.choices])

	def test_malformed_gemini_response_uses_deterministic_fallback(self):
		with patch("services.classification.call_gemini", return_value="not valid json"):
			from services.classification import classify_report
			result = classify_report("Water pipe is leaking", "water_leak")
		self.assertEqual(result["method"], "deterministic")

	def test_complaint_submission_rejects_missing_real_coordinates(self):
		self.client.force_authenticate(self.citizen)
		response = self.client.post("/api/complaints/", {
			"description": "A deep pothole in the road.",
			"category": "pothole",
			"latitude": 0,
			"longitude": 0,
		}, format="json")
		self.assertEqual(response.status_code, 400)

	def test_complaint_submission_requires_citizen_authentication(self):
		payload = {
			"description": "A pothole has opened in the road near the crossing.",
			"category": "pothole",
			"latitude": 43.651,
			"longitude": -79.381,
		}
		self.assertEqual(self.client.post("/api/complaints/", payload, format="json").status_code, 403)
		self.client.force_authenticate(self.citizen)
		with patch("services.classification.call_gemini", side_effect=RuntimeError("offline")):
			response = self.client.post("/api/complaints/", payload, format="json")
		self.assertEqual(response.status_code, 201)
		self.assertEqual(Complaint.objects.get(pk=response.data["id"]).submitted_by, self.citizen)

	def test_submission_accepts_jpeg_image_and_displays_routed_department(self):
		payload = {
			"description": "A pothole has opened in the road near the crossing.",
			"category": "pothole",
			"latitude": 43.651,
			"longitude": -79.381,
			"image": SimpleUploadedFile("pothole.jpg", b"fake-jpeg-content", content_type="image/jpeg"),
		}
		self.client.force_authenticate(self.citizen)
		with patch("services.classification.call_gemini", side_effect=RuntimeError("offline")):
			response = self.client.post("/api/complaints/", payload)
		self.assertEqual(response.status_code, 201)
		complaint = Complaint.objects.get(pk=response.data["id"])
		self.assertTrue(complaint.image_url)
		self.assertEqual(complaint.department, self.department)

	def test_only_assigned_officer_can_propose_resolution_and_citizen_closes(self):
		self.client.force_authenticate(self.officer)
		response = self.client.post(
			f"/api/complaints/{self.complaint.pk}/status/",
			{"status": "IN_REVIEW", "reason": "Crew inspected the location."},
			format="json",
		)
		self.assertEqual(response.status_code, 200)
		after_photo = SimpleUploadedFile("after.jpg", b"fake-after-image", content_type="image/jpeg")
		response = self.client.post(
			f"/api/complaints/{self.complaint.pk}/status/",
			{"status": "RESOLVED", "reason": "Filled and compacted the damaged section.", "after_photo": after_photo},
			format="multipart",
		)
		self.assertEqual(response.status_code, 200)
		self.complaint.refresh_from_db()
		self.assertEqual(self.complaint.status, ComplaintStatus.AWAITING_CONFIRMATION)
		self.assertEqual(Resolution.objects.filter(complaint=self.complaint).count(), 1)

		self.client.force_authenticate(self.officer)
		direct_close = self.client.post(
			f"/api/complaints/{self.complaint.pk}/status/",
			{"status": "CLOSED", "reason": "Attempted direct closure."},
			format="json",
		)
		self.assertEqual(direct_close.status_code, 400)
		self.assertEqual(
			self.client.post(
				f"/api/complaints/{self.complaint.pk}/confirm-resolution/",
				{"is_fixed": True},
				format="json",
			).status_code,
			403,
		)
		self.client.force_authenticate(self.citizen)
		response = self.client.post(
			f"/api/complaints/{self.complaint.pk}/confirm-resolution/",
			{"is_fixed": True, "feedback": "The road is safe now."},
			format="json",
		)
		self.assertEqual(response.status_code, 200)
		self.complaint.refresh_from_db()
		self.assertEqual(self.complaint.status, ComplaintStatus.CLOSED)
		self.assertEqual(self.complaint.resolutions.first().citizen_confirmed_by, self.citizen)

	def test_citizen_can_reopen_a_proposed_resolution(self):
		self.complaint.set_status(ComplaintStatus.IN_PROGRESS, self.officer, "Inspection complete.")
		self.complaint.set_status(ComplaintStatus.AWAITING_CONFIRMATION, self.officer, "Patch repair completed.")
		self.client.force_authenticate(self.citizen)
		response = self.client.post(
			f"/api/complaints/{self.complaint.pk}/confirm-resolution/",
			{"is_fixed": False, "feedback": "The pothole is still visible."},
			format="json",
		)
		self.assertEqual(response.status_code, 200)
		self.complaint.refresh_from_db()
		resolution = self.complaint.resolutions.first()
		self.assertEqual(self.complaint.status, ComplaintStatus.REOPENED)
		self.assertTrue(resolution.turned_out_ineffective)
		self.assertEqual(resolution.citizen_feedback, "The pothole is still visible.")

	def test_non_reporter_cannot_confirm_resolution(self):
		self.complaint.set_status(ComplaintStatus.IN_PROGRESS, self.officer, "Inspected.")
		self.complaint.set_status(ComplaintStatus.AWAITING_CONFIRMATION, self.officer, "Repair proposed.")
		self.client.force_authenticate(self.other_citizen)
		response = self.client.post(
			f"/api/complaints/{self.complaint.pk}/confirm-resolution/",
			{"is_fixed": True},
			format="json",
		)
		self.assertEqual(response.status_code, 403)

	def test_department_queue_is_private_to_assigned_staff(self):
		self.client.force_authenticate(self.citizen)
		response = self.client.get(f"/api/departments/{self.department.slug}/complaints/")
		self.assertEqual(response.status_code, 403)
		self.client.force_authenticate(self.officer)
		self.assertEqual(
			self.client.get(f"/api/departments/{self.department.slug}/complaints/").status_code,
			200,
		)

	def test_pre_submission_duplicate_preview_is_read_only(self):
		target_issue = get_or_create_issue_for_complaint(self.complaint)
		before_links = target_issue.report_links.count()
		response = self.client.post("/api/duplicate-preview/", {
			"title": "Deep pothole by the library",
			"description": "A deep pothole is damaging cars by the library entrance.",
			"category": "pothole",
			"latitude": 43.6502,
			"longitude": -79.3801,
		}, format="json")
		self.assertEqual(response.status_code, 200)
		self.assertTrue(response.data["suggestions"])
		target_issue.refresh_from_db()
		self.assertEqual(target_issue.report_links.count(), before_links)

	def test_safe_duplicate_suggestions_require_issue_category_text_and_radius(self):
		duplicate = Complaint.objects.create(
			issue_type=IssueType.POTHOLE,
			description="A deep pothole is damaging cars close to the library entrance.",
			latitude=43.6505,
			longitude=-79.3802,
			submitted_by=self.other_citizen,
		)
		self.assertEqual(get_or_create_issue_for_complaint(self.complaint).report_links.filter(complaint=self.complaint).count(), 1)
		suggestions = find_duplicate_suggestions(duplicate)
		target_issue = get_or_create_issue_for_complaint(self.complaint)
		self.assertEqual([item["id"] for item in suggestions], [str(target_issue.pk)])
		far_duplicate = Complaint.objects.create(
			issue_type=IssueType.POTHOLE,
			description="A deep pothole is damaging cars close to the library entrance.",
			latitude=44.0000,
			longitude=-79.3800,
			submitted_by=self.other_citizen,
		)
		self.assertFalse(any(item["id"] == str(get_or_create_issue_for_complaint(far_duplicate).pk) for item in find_duplicate_suggestions(duplicate)))
		self.client.force_authenticate(self.other_citizen)
		target_issue_id = suggestions[0]["id"]
		before_issue_links = duplicate.issue_links.count()
		response = self.client.post(
			f"/api/complaints/{duplicate.pk}/link-duplicate/",
			{"duplicate_of": target_issue_id},
			format="json",
		)
		self.assertEqual(response.status_code, 200)
		duplicate.refresh_from_db()
		self.assertEqual(duplicate.issue_links.count(), before_issue_links + 1)
		self.assertTrue(duplicate.issue_links.filter(civic_issue_id=target_issue_id, is_verified=True).exists())
		self.assertIsNone(duplicate.duplicate_of)

	def test_two_complaints_can_share_issue_without_deletion(self):
		issue = get_or_create_issue_for_complaint(self.complaint)
		second = Complaint.objects.create(
			issue_type=IssueType.POTHOLE,
			description="The same pothole has reopened.",
			latitude=43.6501,
			longitude=-79.3801,
			submitted_by=self.other_citizen,
			department=self.department,
		)
		issue.report_links.create(complaint=second, is_verified=True)
		self.assertEqual(issue.report_links.count(), 2)
		self.assertTrue(Complaint.objects.filter(pk=self.complaint.pk).exists())
		self.assertTrue(Complaint.objects.filter(pk=second.pk).exists())

	def test_officer_can_reject_with_reason_and_reject_requires_reason(self):
		self.client.force_authenticate(self.officer)
		missing_reason = self.client.post(
			f"/api/complaints/{self.complaint.pk}/status/",
			{"status": "REJECTED", "reason": ""},
			format="json",
		)
		self.assertEqual(missing_reason.status_code, 400)
		rejected = self.client.post(
			f"/api/complaints/{self.complaint.pk}/status/",
			{"status": "REJECTED", "reason": "Not under this department's jurisdiction."},
			format="json",
		)
		self.assertEqual(rejected.status_code, 200)
		self.complaint.refresh_from_db()
		self.assertEqual(self.complaint.status, ComplaintStatus.REJECTED)

	def test_issue_resolution_requires_after_photo_and_cannot_close_directly(self):
		issue = get_or_create_issue_for_complaint(self.complaint)
		issue.status = "in_progress"
		issue.save(update_fields=["status"])
		with self.assertRaises(InvalidIssueTransition):
			submit_resolution(issue, self.officer, "Patch repair completed.", None)
		self.client.force_authenticate(self.officer)
		response = self.client.post(
			f"/api/complaints/{self.complaint.pk}/status/",
			{"status": "CLOSED", "reason": "Direct close attempt"},
			format="json",
		)
		self.assertEqual(response.status_code, 400)

	def test_specified_priority_formula_and_vote_invariance(self):
		from complaints.services import calculate_priority_components
		total, severity, duplicate, pending, area = calculate_priority_components(80, 50, 25, 75)
		self.assertEqual(total, 62.0)
		self.assertEqual((severity, duplicate, pending, area), (80, 50, 25, 75))

		issue = get_or_create_issue_for_complaint(self.complaint)
		issue.severity_score = 80
		issue.duplicate_score = 50
		issue.pending_days_score = 25
		issue.area_need_score = 75
		issue.priority_score = 62.0
		issue.save(update_fields=["severity_score", "duplicate_score", "pending_days_score", "area_need_score", "priority_score"])
		issue.refresh_from_db()
		self.assertEqual(issue.priority_score, 62.0)

		before = issue.priority_score
		self.client.force_authenticate(self.citizen)
		response = self.client.post(f"/api/complaints/{self.complaint.pk}/vote/", {"vote_type": "up"}, format="json")
		self.assertEqual(response.status_code, 200)
		issue.refresh_from_db()
		self.assertEqual(issue.priority_score, before)

		api = self.client.get(f"/api/complaints/{self.complaint.pk}/")
		self.assertEqual(api.status_code, 200)
		self.assertEqual(api.data["priority_score"], 62.0)
		self.assertEqual(api.data["severity_score"], 80)
		self.assertEqual(api.data["duplicate_score"], 50)
		self.assertEqual(api.data["pending_days_score"], 25)
		self.assertEqual(api.data["area_need_score"], 75)

	def test_priority_is_bounded_and_uses_weighted_components(self):
		self.complaint.severity_score = 80
		self.complaint.area_need_score = 50
		self.complaint.save(update_fields=["severity_score", "area_need_score"])
		score = recalculate_priority(self.complaint)
		self.assertEqual(score, 42)
		self.complaint.severity_score = 100
		self.complaint.area_need_score = 100
		self.complaint.save(update_fields=["severity_score", "area_need_score"])
		self.assertLessEqual(recalculate_priority(self.complaint), 100)


class JurisdictionRoutingTests(TestCase):
	def test_delhi_department_only_routes_delhi_complaints(self):
		delhi = Department.objects.create(
			slug="delhi-roads",
			name="Delhi Roads Department",
			city="Delhi",
			state="Delhi",
			country="India",
			handles_issue_types=["pothole"],
		)
		Department.objects.create(
			slug="bangalore-roads",
			name="Bangalore Roads Department",
			city="Bangalore",
			state="Karnataka",
			country="India",
			handles_issue_types=["pothole"],
		)
		self.assertEqual(resolve_department("pothole", city="Delhi", state="Delhi", country="India"), delhi)
		bangalore_officer = User.objects.create_user(
			username="bangalore-officer",
			email="bangalore@example.test",
			password="StrongPass!234",
			role=User.Role.OFFICER,
			department=Department.objects.get(slug="bangalore-roads"),
		)
		client = APIClient()
		client.force_authenticate(bangalore_officer)
		delhi_complaint = Complaint.objects.create(
			issue_type="pothole",
			description="A pothole in Delhi",
			latitude=28.6139,
			longitude=77.2090,
			location_label="Delhi",
			city="Delhi",
			state="Delhi",
			country="India",
			department=delhi,
			submitted_by=User.objects.create_user(username="delhi-citizen", email="delhi@example.test", password="StrongPass!234"),
		)
		response = client.get("/api/departments/bangalore-roads/complaints/")
		self.assertEqual(response.status_code, 200)
		self.assertNotIn(str(delhi_complaint.pk), [str(item["id"]) for item in response.data])


class MissingCivicWorkflowTests(TestCase):
	def test_approved_application_repairs_stale_activist_access(self):
		user = User.objects.create_user(username="stale-activist", email="stale@example.test", password="StrongPass!123", role=User.Role.CITIZEN, is_verified_activist=False)
		application = ActivistApplication.objects.create(applicant=user, organization_name="Civic Group", organization_type="NGO", identity_or_registration_reference="NGO-1", operating_area="Delhi", motivation="Follow issues", status=ActivistApplication.Status.APPROVED)
		department = Department.objects.create(slug="stale-roads", name="Stale Roads", city="Delhi", state="Delhi", country="India", handles_issue_types=[IssueType.POTHOLE])
		officer = User.objects.create_user(username="stale-officer", email="stale-officer@example.test", password="StrongPass!123", role=User.Role.OFFICER, department=department)
		complaint = Complaint.objects.create(title="Stale activist issue", issue_type=IssueType.POTHOLE, description="Pothole", latitude=28.6, longitude=77.2, city="Delhi", state="Delhi", country="India", department=department, submitted_by=user)
		issue = get_or_create_issue_for_complaint(complaint)
		client = APIClient()
		client.force_authenticate(user)
		response = client.post(f"/api/issues/{issue.pk}/start-conversation/", {}, format="json")
		self.assertIn(response.status_code, (200, 201))
		user.refresh_from_db()
		self.assertEqual(user.role, User.Role.ACTIVIST)
		self.assertTrue(user.is_verified_activist)

	def test_verified_activist_can_take_issue_and_open_authority_chat(self):
		activist = User.objects.create_user(username="take-activist", email="take@example.test", password="StrongPass!123", role=User.Role.ACTIVIST, is_verified_activist=True)
		citizen = User.objects.create_user(username="take-citizen", email="take-citizen@example.test", password="StrongPass!123")
		department = Department.objects.create(slug="take-roads", name="Take Roads", city="Delhi", state="Delhi", country="India", handles_issue_types=[IssueType.POTHOLE])
		officer = User.objects.create_user(username="take-officer", email="take-officer@example.test", password="StrongPass!123", role=User.Role.OFFICER, department=department)
		complaint = Complaint.objects.create(title="Take pothole", issue_type=IssueType.POTHOLE, description="Pothole", latitude=28.6, longitude=77.2, city="Delhi", state="Delhi", country="India", department=department, submitted_by=citizen)
		issue = get_or_create_issue_for_complaint(complaint)
		client = APIClient()
		client.force_authenticate(activist)
		response = client.post(f"/api/issues/{issue.pk}/start-conversation/", {}, format="json")
		self.assertIn(response.status_code, (200, 201))
		conversation = Conversation.objects.get(pk=response.data["conversation_id"])
		self.assertTrue(conversation.is_escalated)
		self.assertEqual(conversation.authority_officer, officer)
		self.assertTrue(IssueUpdate.objects.filter(civic_issue=issue, actor=activist).exists())

	def test_image_phash_and_unlink_flow(self):
		citizen = User.objects.create_user(username="unlink-citizen", email="unlink@example.test", password="StrongPass!123")
		complaint = Complaint.objects.create(title="Linked report", issue_type=IssueType.POTHOLE, description="Pothole", latitude=28.6315, longitude=77.2167, submitted_by=citizen, image_phash="0000000000000000")
		issue = get_or_create_issue_for_complaint(complaint)
		linked_issue = get_or_create_issue_for_complaint(complaint)
		self.assertEqual(issue.pk, linked_issue.pk)
		self.assertIsNotNone(find_duplicate_complaint("0000000000000000", 28.6316, 77.2168, radius_meters=300, threshold=10))
		client = APIClient()
		client.force_authenticate(citizen)
		response = client.post(f"/api/complaints/{complaint.pk}/unlink-duplicate/", {}, format="json")
		self.assertEqual(response.status_code, 200)
		complaint.refresh_from_db()
		self.assertEqual(complaint.issue_links.count(), 1)
		self.assertTrue(Complaint.objects.filter(pk=complaint.pk).exists())

	def test_citizen_can_create_activist_application(self):
		citizen = User.objects.create_user(username="applying-citizen", email="applying@example.test", password="StrongPass!123")
		client = Client()
		client.force_login(citizen)
		response = client.post("/activist/application/", {
			"organization_name": "Delhi Civic Watch",
			"organization_type": "Resident NGO",
			"identity_or_registration_reference": "NGO-DELHI-123",
			"operating_area": "Delhi",
			"motivation": "Improve public issue follow-up",
		})
		self.assertEqual(response.status_code, 200)
		application = ActivistApplication.objects.get(applicant=citizen)
		self.assertEqual(application.status, ActivistApplication.Status.PENDING)
	def test_unverified_user_cannot_start_issue_conversation(self):
		citizen = User.objects.create_user(username="plain-citizen", email="plain@example.test", password="StrongPass!123")
		issue = CivicIssue.objects.create(title="Chat issue", category=IssueType.POTHOLE, latitude=28.6, longitude=77.2)
		client = APIClient()
		client.force_authenticate(citizen)
		response = client.post(f"/api/issues/{issue.pk}/start-conversation/", {}, format="json")
		self.assertEqual(response.status_code, 403)

	def test_issue_reference_requires_exactly_one_target(self):
		citizen = User.objects.create_user(username="reference-citizen", email="reference@example.test", password="StrongPass!123")
		complaint = Complaint.objects.create(title="Reference source", issue_type=IssueType.POTHOLE, description="Pothole", latitude=28.6, longitude=77.2, submitted_by=citizen)
		with self.assertRaises(Exception):
			IssueReference.objects.create(source_complaint=complaint, created_by=citizen, relation_type="related")

	def test_verified_activist_can_create_issue_conversation_and_other_citizen_cannot_read(self):
		activist = User.objects.create_user(username="approved-activist", email="approved@example.test", password="StrongPass!123", role=User.Role.ACTIVIST, is_verified_activist=True)
		citizen = User.objects.create_user(username="chat-citizen", email="chat-citizen@example.test", password="StrongPass!123")
		department = Department.objects.create(slug="chat-roads", name="Chat Roads", city="Delhi", state="Delhi", country="India", handles_issue_types=[IssueType.POTHOLE])
		officer = User.objects.create_user(username="chat-officer", email="chat-officer@example.test", password="StrongPass!123", role=User.Role.OFFICER, department=department)
		complaint = Complaint.objects.create(title="Chat pothole", issue_type=IssueType.POTHOLE, description="Pothole", latitude=28.6, longitude=77.2, city="Delhi", state="Delhi", country="India", department=department, submitted_by=citizen)
		issue = get_or_create_issue_for_complaint(complaint)
		conversation = Conversation.objects.create(civic_issue=issue, activist=activist, authority_officer=officer, department=department)
		Message.objects.create(conversation=conversation, sender=officer, body="Repair crew assigned.")
		Message.objects.create(conversation=conversation, sender=officer, body="INTERNAL NOTE", is_internal_note=True)
		public_page = self.client.get(f"/conversations/{conversation.pk}/")
		self.assertEqual(public_page.status_code, 200)
		self.assertContains(public_page, "Repair crew assigned.")
		self.assertNotContains(public_page, "INTERNAL NOTE")
		client = APIClient()
		client.force_authenticate(citizen)
		response = client.post(f"/api/conversations/{conversation.pk}/messages/", {"body": "Secret"}, format="json")
		self.assertEqual(response.status_code, 403)

	def test_activist_application_is_pending_until_admin_review(self):
		citizen = User.objects.create_user(username="applicant", email="applicant@example.test", password="StrongPass!123")
		application = ActivistApplication.objects.create(applicant=citizen, organization_name="Community Watch", organization_type="NGO", identity_or_registration_reference="NGO-123", operating_area="Delhi", motivation="Improve follow-up")
		self.assertEqual(application.status, ActivistApplication.Status.PENDING)
		application.applicant.role = User.Role.ACTIVIST
		application.applicant.is_verified_activist = True
		application.applicant.save(update_fields=["role", "is_verified_activist"])
		application.status = ActivistApplication.Status.APPROVED
		application.save(update_fields=["status"])
		citizen.refresh_from_db()
		self.assertTrue(citizen.is_verified_activist)


class DepartmentRegistrationTests(TestCase):
	def test_public_registration_creates_pending_application(self):
		response = self.client.post("/departments/register/", {
			"name": "Transit Authority",
			"contact_name": "Transit Director",
			"contact_email": "director@transit.test",
			"contact_phone": "+1 555 0100",
			"official_website": "https://transit.test",
			"city": "Toronto",
			"state": "Ontario",
			"country": "Canada",
			"description": "Maintains public transit infrastructure.",
			"handles_issue_types": ["pothole", "road_damage"],
			"applicant_username": "transit-officer",
			"password": "StrongPass!234",
		})
		self.assertEqual(response.status_code, 302)
		registration = DepartmentRegistration.objects.get(name="Transit Authority")
		self.assertEqual(registration.status, DepartmentRegistrationStatus.PENDING)
		self.assertIsNone(registration.created_department)
		self.assertFalse(Department.objects.filter(name="Transit Authority").exists())

	def test_admin_approval_creates_department_and_officer_account(self):
		password_hash = make_password("StrongPass!234")
		registration = DepartmentRegistration.objects.create(
			name="Transit Authority",
			slug="transit-authority",
			description="Maintains public transit infrastructure.",
			contact_name="Transit Director",
			contact_email="director@transit.test",
			city="Toronto",
			state="Ontario",
			country="Canada",
			handles_issue_types=["pothole"],
			applicant_username="transit-officer",
			applicant_email="director@transit.test",
			applicant_password_hash=password_hash,
		)
		admin = User.objects.create_superuser(username="admin", email="admin@example.test", password="StrongPass!234")
		department, officer = approve_department_registration(registration, admin)
		registration.refresh_from_db()
		self.assertEqual(registration.status, DepartmentRegistrationStatus.APPROVED)
		self.assertEqual(registration.created_department, department)
		self.assertEqual(officer.role, User.Role.OFFICER)
		self.assertEqual(officer.department, department)
		self.assertTrue(officer.check_password("StrongPass!234"))


class AuthenticationSecurityTests(TestCase):
	def test_json_registration_enforces_csrf_and_assigns_citizen_role(self):
		client = Client(enforce_csrf_checks=True)
		rejected = client.post(
			"/api/auth/register/",
			data='{"username":"newcitizen","email":"new@example.test","password":"StrongPass!234"}',
			content_type="application/json",
		)
		self.assertEqual(rejected.status_code, 403)

		csrf = client.get("/api/auth/csrf/")
		token = csrf.json()["csrfToken"]
		response = client.post(
			"/api/auth/register/",
			data='{"username":"newcitizen","email":"new@example.test","password":"StrongPass!234","role":"officer"}',
			content_type="application/json",
			HTTP_X_CSRFTOKEN=token,
		)
		self.assertEqual(response.status_code, 201)
		user = User.objects.get(username="newcitizen")
		self.assertEqual(user.role, User.Role.CITIZEN)
