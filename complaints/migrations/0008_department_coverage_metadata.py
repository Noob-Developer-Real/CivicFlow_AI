from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("complaints", "0007_add_missing_civic_workflows"),
    ]

    operations = [
        migrations.AddField(
            model_name="department",
            name="coverage_zone",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="department",
            name="routing_note",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="department",
            name="service_areas",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
