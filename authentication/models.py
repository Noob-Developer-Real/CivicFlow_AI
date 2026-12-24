"""
authentication/models.py
==========================
Custom auth user for civic-memory. Login IS required to submit a
complaint or vote (per project decision) - this is the single source
of identity for citizens, officers, and activists.
"""

from django.db import models
from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    class Role(models.TextChoices):
        CITIZEN = "citizen", "Citizen"
        OFFICER = "officer", "Officer"
        ACTIVIST = "activist", "Activist"

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.CITIZEN,
    )
    email = models.EmailField(unique=True)

    # --- officer-only: which department this account belongs to ---
    department = models.ForeignKey(
        "complaints.Department",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="officers",
        help_text="Only set when role='officer'",
    )

    # --- activist-only: lightweight verification flag ---
    is_verified_activist = models.BooleanField(
        default=False,
        help_text="Manually flipped for demo/MVP - real verification flow is future scope",
    )

    def __str__(self):
        return f"{self.username} ({self.role})"

    @property
    def is_officer(self):
        return self.role == self.Role.OFFICER

    @property
    def is_activist(self):
        return self.role == self.Role.ACTIVIST and self.is_verified_activist

    def set_activist_verified(self, verified: bool):
        self.role = self.Role.ACTIVIST if verified else self.Role.CITIZEN
        self.is_verified_activist = bool(verified)
        self.save(update_fields=["role", "is_verified_activist"])
