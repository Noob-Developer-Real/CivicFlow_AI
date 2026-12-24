import json
from pathlib import Path

from django.core.management.base import BaseCommand

from complaints.models import Department


class Command(BaseCommand):
    help = "Create or update departments from data/departments_dataset.json."

    def handle(self, *args, **options):
        dataset_path = Path(__file__).resolve().parents[3] / "data" / "departments_dataset.json"
        departments = json.loads(dataset_path.read_text(encoding="utf-8"))
        for item in departments:
            slug = item["id"].removeprefix("dept_")
            Department.objects.update_or_create(
                slug=slug,
                defaults={
                    "name": item["name"],
                    "contact_email": item.get("email") or None,
                    "handles_issue_types": item.get("issue_types", []),
                    "city": item.get("city", ""),
                    "state": item.get("state", ""),
                    "country": item.get("country", ""),
                    "coverage_zone": item.get("zone", ""),
                    "service_areas": item.get("service_localities", []),
                    "routing_note": item.get("routing_note", ""),
                    "is_active": True,
                },
            )
            self.stdout.write(self.style.SUCCESS(f"Seeded department: {slug}"))
