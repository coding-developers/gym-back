from django.db import models
from django.utils import timezone


class Company(models.Model):
    """
    Aggregate Root for the Academia/Gym bounded context.
    Represents a gym or fitness academy.
    """

    STATUS_CHOICES = [
        ("active", "Active"),
        ("inactive", "Inactive"),
        ("suspended", "Suspended"),
    ]

    # Admin dono da academia (gym.User). Sem dono, ninguém enxerga a academia.
    owner_id = models.IntegerField(null=True, blank=True, db_index=True)
    name = models.CharField(max_length=255)
    legal_name = models.CharField("razão social", max_length=255, null=True, blank=True)
    state_registration = models.CharField("inscrição estadual", max_length=30, null=True, blank=True)
    municipal_registration = models.CharField("inscrição municipal", max_length=30, null=True, blank=True)
    zip_code = models.CharField(max_length=9, null=True, blank=True)
    street = models.CharField(max_length=255, null=True, blank=True)
    number = models.CharField(max_length=20, null=True, blank=True)
    complement = models.CharField(max_length=100, null=True, blank=True)
    district = models.CharField(max_length=100, null=True, blank=True)
    city = models.CharField(max_length=100, null=True, blank=True)
    state = models.CharField(max_length=2, null=True, blank=True)
    document = models.CharField(max_length=20, null=True, blank=True)
    status = models.CharField(max_length=50, choices=STATUS_CHOICES, null=True, blank=True)
    email = models.EmailField(max_length=255)
    foundation_date = models.DateField(null=True, blank=True)
    logo = models.CharField(max_length=500, null=True, blank=True)
    phone_number = models.CharField(max_length=20, null=True, blank=True)
    avatar_url = models.CharField(max_length=500, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = "company"
        verbose_name = "Company"
        verbose_name_plural = "Companies"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.updated_at = timezone.now()
        super().save(*args, **kwargs)
