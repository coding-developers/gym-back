from django.db import models
from django.utils import timezone


class Modality(models.Model):
    """
    Aggregate Root for the Modalidades bounded context.
    Represents a gym activity or class offered by a company.
    """

    STATUS_CHOICES = [("active", "Active"), ("inactive", "Inactive")]

    # Cross-domain reference by ID (no FK to company.Company)
    gym_id = models.IntegerField(db_index=True)
    name = models.CharField(max_length=255)
    description = models.TextField(null=True, blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    status = models.CharField(max_length=50, choices=STATUS_CHOICES, default="active")
    max_capacity = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = "modalities"
        verbose_name = "Modality"
        verbose_name_plural = "Modalities"

    def __str__(self):
        return self.name


WEEKDAYS = ["seg", "ter", "qua", "qui", "sex", "sab", "dom"]


class ClassGroup(models.Model):
    """Turma de uma modalidade: dias, horário, professor e vagas."""

    STATUS_CHOICES = [("active", "Active"), ("inactive", "Inactive")]

    modality = models.ForeignKey(Modality, on_delete=models.CASCADE, related_name="class_groups")
    name = models.CharField(max_length=100)
    weekdays = models.JSONField(default=list)
    start_time = models.TimeField()
    end_time = models.TimeField()
    # gym.User com level "personal"
    teacher_id = models.IntegerField(null=True, blank=True, db_index=True)
    max_capacity = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("start_time", "pk")

    def __str__(self):
        return f"{self.modality} - {self.name}"
