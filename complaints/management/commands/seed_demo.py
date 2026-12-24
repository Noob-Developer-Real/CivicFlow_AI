from datetime import timedelta
from pathlib import Path
import shutil

from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.utils import timezone
from PIL import Image

from complaints.models import (
    ActivistApplication,
    Department,
    Complaint,
    CivicIssue,
    CivicIssueStatus,
    IssueReport,
    IssueType,
    IssueUpdate,
    Comment,
    Conversation,
    Message,
    Resolution,
)
from complaints.services import calculate_issue_priority


def calculate_demo_dhash(image_path):
    try:
        with Image.open(image_path) as image:
            image = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
            pixels = list(image.getdata())
            value = 0
            for row in range(8):
                for column in range(8):
                    value = (value << 1) | (1 if pixels[row * 9 + column] > pixels[row * 9 + column + 1] else 0)
            return f"{value:016x}"
    except Exception:
        return None


class Command(BaseCommand):
    help = "Seed a clean Delhi-only CivicFlow hackathon demo."

    def handle(self, *args, **options):
        User = get_user_model()

        admin, _ = User.objects.get_or_create(username="admin", defaults={"email": "admin@civicflow.test"})
        admin.email = "admin@civicflow.test"
        admin.is_staff = True
        admin.is_superuser = True
        admin.is_active = True
        admin.role = "citizen"
        admin.set_password("DemoAdmin!123")
        admin.save()

        citizen, _ = User.objects.get_or_create(username="demo-citizen", defaults={"email": "citizen@example.test", "role": "citizen"})
        citizen.email = "citizen@example.test"
        citizen.role = "citizen"
        citizen.is_verified_activist = False
        citizen.set_password("DemoCitizen!123")
        citizen.save()

        activist, _ = User.objects.get_or_create(username="demo-activist", defaults={"email": "activist@example.test", "role": "activist"})
        activist.email = "activist@example.test"
        activist.role = "activist"
        activist.is_verified_activist = True
        activist.set_password("DemoActivist!123")
        activist.save()
        ActivistApplication.objects.update_or_create(
            applicant=activist,
            defaults={
                "organization_name": "Delhi Civic Watch",
                "organization_type": "Resident advocacy group",
                "identity_or_registration_reference": "DCW-DEMO-2026",
                "operating_area": "Delhi",
                "motivation": "Follow up on civic repairs and public evidence.",
                "status": "approved",
                "reviewed_by": admin,
                "reviewed_at": timezone.now(),
                "review_note": "Approved for hackathon demonstration.",
            },
        )

        department_password = "DemoOfficer!123"
        officer_accounts = {}
        for department in Department.objects.filter(is_active=True, city="Delhi").order_by("name"):
            username = f"officer-{department.slug}"[:150]
            email = f"{department.slug}@civicflow.test"[:150]
            officer, _ = User.objects.get_or_create(username=username, defaults={"email": email, "role": "officer", "department": department})
            officer.email = email
            officer.role = "officer"
            officer.department = department
            officer.is_verified_activist = False
            officer.is_active = True
            officer.set_password(department_password)
            officer.save()
            officer_accounts[department.slug] = officer

        media_root = Path(__file__).resolve().parents[3] / "media"
        complaint_media_root = media_root / "complaints"
        complaint_media_root.mkdir(parents=True, exist_ok=True)
        demo_media_root = media_root / "demo"

        pothole_source = demo_media_root / "pothole-delhi.jpg"
        garbage_source = demo_media_root / "garbage-delhi.jpg"
        pothole_media = complaint_media_root / "demo-pothole-delhi.jpg"
        garbage_media = complaint_media_root / "demo-garbage-delhi.jpg"
        if pothole_source.exists():
            shutil.copy2(pothole_source, pothole_media)
        if garbage_source.exists():
            shutil.copy2(garbage_source, garbage_media)

        report_specs = [
            ("Large pothole near Connaught Place", "The deep pothole is damaging vehicles near Connaught Place and needs urgent repair.", IssueType.POTHOLE, "ndmc-civic-services", 28.6315, 77.2167, "Near Connaught Place", "Central Delhi", 90, 85, CivicIssueStatus.OPEN, "demo-pothole-delhi.jpg"),
            ("Water pipe leaking at Lajpat Nagar", "Water is leaking continuously from a public supply pipe near Lajpat Nagar market.", IssueType.WATER_LEAK, "delhi_jal_board", 28.5677, 77.2433, "Near Lajpat Nagar Central Market", "South East Delhi", 82, 75, CivicIssueStatus.IN_PROGRESS, None),
            ("Garbage pile beside Dwarka Sector 12", "Uncollected municipal waste is piling up beside a residential lane in Dwarka Sector 12.", IssueType.GARBAGE, "sanitation", 28.5921, 77.0460, "Dwarka Sector 12", "South West Delhi", 78, 90, CivicIssueStatus.OPEN, "demo-garbage-delhi.jpg"),
            ("Streetlight not working in Chanakyapuri", "A streetlight has remained dark for three nights near Chanakyapuri and creates a safety risk.", IssueType.STREETLIGHT, "ndmc-electricity", 28.5929, 77.1907, "Chanakyapuri Main Road", "New Delhi", 76, 70, CivicIssueStatus.REOPENED, None),
            ("Transformer sparking in Janakpuri", "A transformer near Janakpuri is sparking and should be isolated immediately.", IssueType.ELECTRICITY, "bses-rajdhani", 28.6219, 77.0878, "Janakpuri District Centre", "West Delhi", 95, 88, CivicIssueStatus.AWAITING_CITIZEN_CONFIRMATION, None),
            ("Drain overflowing in Chandni Chowk", "A public drain is overflowing at Chandni Chowk and blocking pedestrian movement.", IssueType.DRAINAGE, "delhi_jal_board", 28.6562, 77.2300, "Chandni Chowk near Red Fort", "Central Delhi", 88, 82, CivicIssueStatus.IN_PROGRESS, None),
            ("Damaged road at Najafgarh Road", "The road surface is severely damaged near Najafgarh and vehicles are slowing to a crawl.", IssueType.POTHOLE, "mcd-engineering", 28.6090, 76.9798, "Najafgarh Road", "South West Delhi", 84, 80, CivicIssueStatus.OPEN, None),
            ("Garbage burning near Delhi Cantonment", "Waste is being burned beside a residential lane in Delhi Cantonment and creates smoke and odor.", IssueType.GARBAGE, "delhi-cantonment-civic-services", 28.5965, 77.1327, "Delhi Cantonment", "South West Delhi", 80, 72, CivicIssueStatus.OPEN, None),
        ]

        for index, spec in enumerate(report_specs, start=1):
            title, description, category, department_slug, latitude, longitude, location, ward, severity, area_need, issue_status, image_name = spec
            department = Department.objects.get(slug=department_slug)
            reporter = citizen if index == 1 else User.objects.get_or_create(
                username=f"demo-resident-{index}",
                defaults={"email": f"resident{index}@example.test", "role": "citizen"},
            )[0]
            if not reporter.has_usable_password():
                reporter.set_password("DemoCitizen!123")
                reporter.save(update_fields=["password"])

            complaint, _ = Complaint.objects.get_or_create(
                title=title,
                submitted_by=reporter,
                defaults={
                    "description": description,
                    "issue_type": category,
                    "latitude": latitude,
                    "longitude": longitude,
                    "location_label": location,
                    "city": "Delhi",
                    "state": "Delhi",
                    "country": "India",
                    "department": department,
                    "severity_score": severity,
                },
            )
            if image_name:
                complaint.image_url = f"/media/complaints/{image_name}"
                complaint.image_phash = calculate_demo_dhash(complaint_media_root / image_name)
                complaint.save(update_fields=["image_url", "image_phash"])

            issue, _ = CivicIssue.objects.get_or_create(
                title=title,
                defaults={
                    "category": category,
                    "department": department,
                    "latitude": latitude,
                    "longitude": longitude,
                    "location_label": location,
                    "ward": ward,
                    "city": "Delhi",
                    "state": "Delhi",
                    "country": "India",
                    "severity_score": severity,
                    "area_need_score": area_need,
                    "status": issue_status,
                },
            )
            issue.created_at = timezone.now() - timedelta(days=(5 + index * 3))
            issue.severity_score = severity
            issue.area_need_score = area_need
            issue.status = issue_status
            issue.save(update_fields=["created_at", "severity_score", "area_need_score", "status"])
            IssueReport.objects.get_or_create(complaint=complaint, civic_issue=issue, defaults={"is_verified": True})
            IssueUpdate.objects.get_or_create(
                civic_issue=issue,
                actor=reporter,
                message="Report received and routed to the responsible authority.",
                status=issue.status,
            )

            Comment.objects.get_or_create(
                complaint=complaint,
                author_name=reporter.username,
                author_type="RESIDENT",
                author_user=reporter,
                defaults={"message": "This issue affects regular traffic and nearby residents. Please keep the public update visible."},
            )

            if index == 1:
                officer = officer_accounts[department.slug]
                IssueUpdate.objects.get_or_create(
                    civic_issue=issue,
                    actor=officer,
                    message="Authority review started. Inspection and follow-up are in progress.",
                    status=issue_status,
                )
                Conversation.objects.get_or_create(
                    civic_issue=issue,
                    activist=activist,
                    authority_officer=officer,
                    defaults={"department": department, "is_escalated": True, "status": "open"},
                )
                conversation = Conversation.objects.get(civic_issue=issue, activist=activist, authority_officer=officer)
                Message.objects.get_or_create(
                    conversation=conversation,
                    sender=activist,
                    body="I have added this pothole to the public follow-up list. Please share an inspection update.",
                    defaults={"is_internal_note": False},
                )
                Message.objects.get_or_create(
                    conversation=conversation,
                    sender=officer,
                    body="The location has been inspected. The repair is being scheduled by the responsible engineering team.",
                    defaults={"is_internal_note": False},
                )
                complaint.priority_score = calculate_issue_priority(issue)
                complaint.severity_score = severity
                complaint.area_need_score = area_need
                complaint.save(update_fields=["priority_score", "severity_score", "area_need_score"])
            else:
                complaint.priority_score = calculate_issue_priority(issue)
                complaint.severity_score = severity
                complaint.area_need_score = area_need
                complaint.save(update_fields=["priority_score", "severity_score", "area_need_score"])

        self.stdout.write(self.style.SUCCESS("Seeded 13 Delhi authorities and a clean set of realistic Delhi demo reports."))
