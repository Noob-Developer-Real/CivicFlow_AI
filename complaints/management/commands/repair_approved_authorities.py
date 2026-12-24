from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from complaints.models import Department, DepartmentRegistration, DepartmentRegistrationStatus


class Command(BaseCommand):
    help = "Provision missing department and officer records for already-approved authority registrations."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Show registrations that need repair without changing data.")

    def handle(self, *args, **options):
        registrations = DepartmentRegistration.objects.filter(
            status=DepartmentRegistrationStatus.APPROVED,
            created_department__isnull=True,
        ).order_by("created_at")
        if not registrations.exists():
            self.stdout.write("No approved authority registrations require repair.")
            return

        User = get_user_model()
        for registration in registrations:
            if options["dry_run"]:
                self.stdout.write(f"Would provision: {registration.name} / {registration.applicant_username}")
                continue

            with transaction.atomic():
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
                )
                officer = User.objects.filter(username__iexact=registration.applicant_username).first()
                if officer and officer.email.lower() != registration.applicant_email.lower():
                    raise CommandError(f"Cannot repair {registration.name}: username {registration.applicant_username!r} belongs to a different email.")
                if officer is None:
                    officer = User.objects.filter(email__iexact=registration.applicant_email).first()
                if officer is None:
                    officer = User.objects.create(
                        username=registration.applicant_username,
                        email=registration.applicant_email,
                        password=registration.applicant_password_hash,
                        role=User.Role.OFFICER,
                        department=department,
                        is_active=True,
                    )
                else:
                    officer.role = User.Role.OFFICER
                    officer.department = department
                    officer.is_active = True
                    officer.save(update_fields=["role", "department", "is_active"])
                registration.created_department = department
                registration.reviewed_at = registration.reviewed_at or timezone.now()
                registration.save(update_fields=["created_department", "reviewed_at"])
                self.stdout.write(self.style.SUCCESS(f"Provisioned {department.name} with officer {officer.username}."))
