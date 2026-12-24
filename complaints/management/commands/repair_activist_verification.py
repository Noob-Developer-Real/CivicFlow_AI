from django.core.management.base import BaseCommand

from complaints.models import ActivistApplication


class Command(BaseCommand):
    help = "Synchronize approved/rejected activist applications with user role and verification fields."

    def handle(self, *args, **options):
        repaired = 0
        for application in ActivistApplication.objects.select_related("applicant"):
            if application.status == ActivistApplication.Status.APPROVED:
                if application.applicant.role != "activist" or not application.applicant.is_verified_activist:
                    application.applicant.set_activist_verified(True)
                    repaired += 1
            elif application.status == ActivistApplication.Status.REJECTED:
                if application.applicant.role == "activist" and not application.applicant.is_superuser:
                    application.applicant.set_activist_verified(False)
                    repaired += 1
        self.stdout.write(self.style.SUCCESS(f"Repaired {repaired} activist account(s)."))
