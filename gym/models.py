from django.db import models
from django.core.validators import MaxValueValidator, MinValueValidator
from django.utils import timezone

from gym.dates import next_due_date


class User(models.Model):
    STATUS_CHOICES = [("active", "Active"), ("inactive", "Inactive")]
    LEVEL_CHOICES = [
        ("client", "Client"),
        ("admin", "Admin"),
        ("personal", "Personal"),
        ("platform", "Platform"),
    ]
    GENDER_CHOICES = [("male", "Male"), ("female", "Female"), ("other", "Other")]
    STATUS_PAYMENT_CHOICES = [
        ("active", "Active"),
        ("inactive", "Inactive"),
        ("overdue", "Overdue"),
    ]

    # Referência por ID à company.Company (sem FK entre apps - DDD)
    # Vazio para admins, que cuidam de todas as academias do cliente
    gym_id = models.IntegerField(null=True, blank=True, db_index=True)
    # tenants.Tenant a que a pessoa pertence. Vazio só para a administração da plataforma.
    tenant_id = models.IntegerField(null=True, blank=True, db_index=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    full_name = models.CharField(max_length=255)
    level = models.CharField(max_length=20, choices=LEVEL_CHOICES, null=True)
    document = models.CharField(max_length=255, null=True, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    email = models.EmailField(max_length=255, null=True, blank=True)
    # Alternativa ao e-mail para entrar. Só se repete em clientes diferentes.
    username = models.CharField(max_length=40, null=True, blank=True)
    password = models.CharField(max_length=255)
    # Muda ao trocar a senha ou desativar: invalida os tokens já emitidos.
    token_version = models.IntegerField(default=0, editable=False)
    phone_number = models.CharField(max_length=20, null=True, blank=True)
    gender = models.CharField(max_length=10, choices=GENDER_CHOICES, null=True, blank=True)
    avatar_url = models.CharField(max_length=500, null=True, blank=True)
    zip_code = models.CharField(max_length=9, null=True, blank=True)
    street = models.CharField(max_length=255, null=True, blank=True)
    number = models.CharField(max_length=20, null=True, blank=True)
    complement = models.CharField(max_length=100, null=True, blank=True)
    district = models.CharField(max_length=100, null=True, blank=True)
    city = models.CharField(max_length=100, null=True, blank=True)
    state = models.CharField(max_length=2, null=True, blank=True)
    # Contato de emergência, responsável (menores de idade) e saúde
    emergency_contact_name = models.CharField(max_length=255, null=True, blank=True)
    emergency_contact_phone = models.CharField(max_length=20, null=True, blank=True)
    guardian_name = models.CharField(max_length=255, null=True, blank=True)
    guardian_document = models.CharField(max_length=20, null=True, blank=True)
    guardian_phone = models.CharField(max_length=20, null=True, blank=True)
    health_notes = models.TextField(null=True, blank=True)
    notes = models.TextField(null=True, blank=True)
    day_of_payment = models.IntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(31)]
    )
    status_payment = models.CharField(max_length=20, choices=STATUS_PAYMENT_CHOICES, null=True, blank=True)
    next_date_payment = models.DateField(null=True, blank=True)
    last_date_payment = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["email"],
                condition=models.Q(deleted_at__isnull=True),
                name="unique_active_user_email",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "username"],
                condition=models.Q(deleted_at__isnull=True),
                name="unique_active_username_per_tenant",
            ),
        ]

    def save(self, *args, **kwargs):
        self.updated_at = timezone.now()
        self.email = self.email.strip().lower() if self.email else None
        if self.day_of_payment and not self.next_date_payment:
            self.next_date_payment = next_due_date(self.day_of_payment, timezone.localdate())
        super().save(*args, **kwargs)

    @property
    def is_authenticated(self):
        return True

    @property
    def is_active(self):
        return self.status == "active"

    def __str__(self):
        return self.full_name


class UserModality(models.Model):
    """
    Matrícula do aluno em uma modalidade, com turma, desconto e graduação.
    Referencia modalities.* por ID (sem FK entre apps).
    """

    STATUS_CHOICES = [("active", "Ativa"), ("paused", "Trancada"), ("cancelled", "Cancelada")]
    DISCOUNT_CHOICES = [("none", "Sem desconto"), ("percent", "Percentual"), ("fixed", "Valor fixo")]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="user_modalities")
    modality_id = models.IntegerField(db_index=True)
    class_group_id = models.IntegerField(null=True, blank=True, db_index=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    discount_type = models.CharField(max_length=10, choices=DISCOUNT_CHOICES, default="none")
    discount_value = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    discount_reason = models.CharField(max_length=255, null=True, blank=True)
    graduation = models.CharField("graduação/faixa", max_length=60, null=True, blank=True)
    start_date = models.DateField(default=timezone.localdate)
    end_date = models.DateField(null=True, blank=True)

    class Meta:
        unique_together = ("user", "modality_id")


class Graduation(models.Model):
    """Histórico de faixas. Nasce de toda mudança em UserModality.graduation."""

    enrollment = models.ForeignKey(UserModality, on_delete=models.CASCADE, related_name="graduations")
    name = models.CharField(max_length=60)
    date = models.DateField(default=timezone.localdate)
    notes = models.CharField(max_length=255, blank=True, default="")
    # Quem mudou. O nome é copiado: continua no histórico se a pessoa sair
    by_name = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ("-date", "-pk")
