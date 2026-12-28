from django.db import models
from django.utils import timezone


class Tenant(models.Model):
    """Cliente da plataforma: dono das próprias academias, usuários, marca e endereço."""

    STATUS_CHOICES = [("active", "Active"), ("suspended", "Suspended")]
    BILLING_CHOICES = [("pix", "Pix"), ("boleto", "Boleto"), ("card", "Cartão"), ("transfer", "Transferência")]

    name = models.CharField(max_length=100)
    # Domínio próprio, sem www: chesshall.com. É por ele que se sabe de quem é o acesso.
    domain = models.CharField(max_length=253, unique=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    logo = models.CharField(max_length=500, blank=True, default="")
    # Cor de destaque em #RRGGBB; vazio = padrão do sistema
    accent = models.CharField(max_length=7, blank=True, default="")
    contact_name = models.CharField(max_length=255, blank=True, default="")
    contact_email = models.EmailField(max_length=255, blank=True, default="")
    contact_phone = models.CharField(max_length=20, blank=True, default="")
    # Contrato com a plataforma: só anotação, não gera cobrança
    plan = models.CharField(max_length=100, blank=True, default="")
    monthly_fee = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    due_day = models.PositiveSmallIntegerField(null=True, blank=True)
    payment_method = models.CharField(max_length=20, choices=BILLING_CHOICES, blank=True, default="")
    paid_until = models.DateField(null=True, blank=True)
    document = models.CharField("CPF ou CNPJ de cobrança", max_length=20, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "tenants"

    def __str__(self):
        return self.name
