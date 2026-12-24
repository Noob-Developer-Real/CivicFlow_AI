from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.core.validators


def move_legacy_resolutions_to_confirmation(apps, schema_editor):
    Complaint = apps.get_model("complaints", "Complaint")
    Resolution = apps.get_model("complaints", "Resolution")
    for complaint in Complaint.objects.filter(status="resolved").iterator():
        resolution = Resolution.objects.create(
            complaint_id=complaint.pk,
            department_id=complaint.department_id,
            officer_id=complaint.status_updated_by_id,
            action_taken=complaint.officer_note or "Previously marked resolved; citizen confirmation is required.",
        )
        Resolution.objects.filter(pk=resolution.pk).update(
            resolved_at=complaint.status_updated_at or complaint.updated_at
        )
        Complaint.objects.filter(pk=complaint.pk).update(status="awaiting_confirmation")


def restore_legacy_resolutions(apps, schema_editor):
    Complaint = apps.get_model("complaints", "Complaint")
    Complaint.objects.filter(status="awaiting_confirmation").update(status="resolved")


class Migration(migrations.Migration):
    dependencies = [
        ("complaints", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="complaint",
            name="severity_score",
            field=models.PositiveSmallIntegerField(
                default=50,
                validators=[
                    django.core.validators.MinValueValidator(0),
                    django.core.validators.MaxValueValidator(100),
                ],
            ),
        ),
        migrations.AddField(
            model_name="complaint",
            name="area_need_score",
            field=models.PositiveSmallIntegerField(
                default=0,
                validators=[
                    django.core.validators.MinValueValidator(0),
                    django.core.validators.MaxValueValidator(100),
                ],
            ),
        ),
        migrations.AddField(
            model_name="resolution",
            name="citizen_confirmed_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="confirmed_resolutions",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="resolution",
            name="citizen_confirmed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="resolution",
            name="citizen_feedback",
            field=models.TextField(blank=True),
        ),
        migrations.AlterField(
            model_name="complaint",
            name="status",
            field=models.CharField(
                choices=[
                    ("open", "Open"),
                    ("in_progress", "In Progress"),
                    ("awaiting_confirmation", "Awaiting Citizen Confirmation"),
                    ("closed", "Closed"),
                    ("resolved", "Resolved"),
                    ("rejected", "Rejected"),
                    ("reopened", "Reopened"),
                ],
                default="open",
                max_length=24,
            ),
        ),
        migrations.AlterField(
            model_name="comment",
            name="author_type",
            field=models.CharField(
                choices=[
                    ("RESIDENT", "Resident"),
                    ("OFFICER", "Officer"),
                    ("ACTIVIST", "Verified Activist"),
                    ("SYSTEM", "System"),
                ],
                max_length=10,
            ),
        ),
        migrations.RunPython(move_legacy_resolutions_to_confirmation, restore_legacy_resolutions),
    ]