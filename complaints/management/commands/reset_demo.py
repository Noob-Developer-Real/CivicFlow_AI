from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.db import transaction


class Command(BaseCommand):
    help = "Remove demo-specific users and complaint records, preserving schema and department registrations."

    def handle(self, *args, **options):
        from complaints.models import (
            Complaint,
            CivicIssue,
            IssueReport,
            IssueUpdate,
            Resolution,
            CitizenConfirmation,
            Conversation,
            Message,
            IssueReference,
            ResolutionReaction,
            Comment,
            ComplaintVote,
            ActivistApplication,
            Department,
        )

        with transaction.atomic():
            ResolutionReaction.objects.all().delete()
            CitizenConfirmation.objects.all().delete()
            Resolution.objects.all().delete()
            IssueReference.objects.all().delete()
            Message.objects.all().delete()
            Conversation.objects.all().delete()
            IssueUpdate.objects.all().delete()
            Comment.objects.all().delete()
            ComplaintVote.objects.all().delete()
            IssueReport.objects.all().delete()
            Complaint.objects.all().delete()
            CivicIssue.objects.all().delete()

            User = get_user_model()
            User.objects.filter(username__startswith="demo-").delete()
            User.objects.filter(username__startswith="demo-resident-").delete()

            ActivistApplication.objects.filter(applicant__username="demo-activist").delete()

            Department.objects.filter(city="Delhi", is_active=True).update(is_active=False)

        self.stdout.write(self.style.SUCCESS("Cleared demo complaint and demo account data. Run seed_demo to rebuild it."))
