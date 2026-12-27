from django.db import models
from django.utils import timezone


class Role(models.Model):
    """
    Represents a staff role with associated permissions in the Administrativo domain.
    """

    # Admin dono do cargo: serve de modelo de permissões para os funcionários dele
    owner_id = models.IntegerField(null=True, blank=True, db_index=True)
    name = models.CharField(max_length=100)
    description = models.TextField(null=True, blank=True)
    permissions = models.JSONField(default=list)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        app_label = "administrative"
        verbose_name = "Role"
        verbose_name_plural = "Roles"
        constraints = [
            models.UniqueConstraint(fields=["owner_id", "name"], name="unique_role_per_owner")
        ]

    def __str__(self):
        return self.name


class Staff(models.Model):
    """
    Aggregate Root for the Administrativo bounded context.
    Represents a staff member (admin, personal trainer, receptionist, etc.).
    """

    STATUS_CHOICES = [("active", "Active"), ("inactive", "Inactive")]

    gym_id = models.IntegerField(db_index=True)
    user_id = models.IntegerField(db_index=True)
    role = models.ForeignKey(
        Role,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="staff_members",
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    job_title = models.CharField(max_length=100, null=True, blank=True)
    # Lista no formato "area.acao", ex.: ["alunos.ver", "alunos.criar"]
    permissions = models.JSONField(default=list, blank=True)
    salary = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    hired_at = models.DateTimeField(null=True, blank=True)
    fired_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = "administrative"
        verbose_name = "Staff"
        verbose_name_plural = "Staff"

    def __str__(self):
        return f"Staff #{self.pk} (Company {self.company_id})"
