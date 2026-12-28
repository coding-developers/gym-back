import re

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import transaction
from rest_framework import serializers

from gym.models import User
from gym.serializers import check_email_available, check_password_strength

from .models import Tenant

LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"


def clean_domain(value):
    """Aceita o domínio colado do navegador e devolve como ele chega no cabeçalho Host."""
    value = re.sub(r"^https?://", "", value.strip().lower())
    value = re.split(r"[/:?#]", value)[0].strip(".").removeprefix("www.")
    try:
        value = value.encode("idna").decode()  # domínio com acento
    except UnicodeError:
        return None
    return value if len(value) <= 253 and re.fullmatch(rf"({LABEL}\.)+{LABEL}", value) else None


class AdminSerializer(serializers.ModelSerializer):
    """Administrador de um cliente. Só a central cria e altera."""

    full_name = serializers.CharField(max_length=255)
    username = serializers.CharField(max_length=40, required=False, allow_null=True, allow_blank=True)
    email = serializers.EmailField(max_length=255, required=False, allow_null=True, allow_blank=True)
    password = serializers.CharField(write_only=True, required=False, trim_whitespace=False)
    status = serializers.ChoiceField(User.STATUS_CHOICES, required=False)

    class Meta:
        model = User
        fields = ("id", "full_name", "username", "email", "password", "status")

    def validate_email(self, value):
        return check_email_available(value, getattr(self.instance, "pk", None))

    def validate_username(self, value):
        value = (value or "").strip().lower() or None
        if value and not re.fullmatch(r"[a-z0-9._-]{3,40}", value):
            raise serializers.ValidationError("Use de 3 a 40 letras sem acento, números, ponto, hífen ou _.")
        tenant_id = self.instance.tenant_id if self.instance else self.context.get("tenant_id")
        same = User.objects.filter(username=value, tenant_id=tenant_id, deleted_at__isnull=True)
        if value and tenant_id and same.exclude(pk=getattr(self.instance, "pk", None)).exists():
            raise serializers.ValidationError("Este usuário já existe neste cliente.")
        return value

    def validate(self, attrs):
        if not any(attrs.get(f, getattr(self.instance, f, None)) for f in ("username", "email")):
            raise serializers.ValidationError({"username": ["Informe um usuário ou um e-mail."]})
        if not self.instance and not attrs.get("password"):
            raise serializers.ValidationError({"password": ["Crie a senha de acesso."]})
        if attrs.get("password"):
            check_password_strength(attrs["password"])
        if self.instance and attrs.get("status") == "inactive" and self.instance.status == "active":
            others = User.objects.filter(
                tenant_id=self.instance.tenant_id, level="admin", status="active", deleted_at__isnull=True
            ).exclude(pk=self.instance.pk)
            if not others.exists():
                raise serializers.ValidationError(
                    {"status": ["É o único administrador ativo. Para bloquear o cliente, use Suspender."]}
                )
        return attrs

    def create(self, data):
        return User.objects.create(**{**data, "level": "admin", "password": make_password(data["password"])})

    def update(self, user, data):
        password = data.pop("password", None)
        if password:
            user.password = make_password(password)
        if password or data.get("status", user.status) != user.status:
            user.token_version += 1  # derruba as sessões abertas
        return super().update(user, data)


class TenantSerializer(serializers.ModelSerializer):
    admin = AdminSerializer(write_only=True, required=False)
    admins = serializers.SerializerMethodField()
    gyms = serializers.IntegerField(read_only=True, default=0)
    students = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Tenant
        fields = (
            "id", "name", "domain", "status", "logo", "accent", "contact_name", "contact_email",
            "contact_phone", "plan", "monthly_fee", "due_day", "payment_method", "paid_until",
            "document", "notes", "created_at", "admin", "admins", "gyms", "students",
        )
        read_only_fields = ("created_at",)
        extra_kwargs = {
            # Conferido em validate_domain, com mensagem própria. A folga é para um endereço colado inteiro
            "domain": {"validators": [], "max_length": 500},
            "monthly_fee": {"min_value": 0},
            "due_day": {"min_value": 1, "max_value": 31},
        }

    def to_internal_value(self, data):
        # Texto apagado no formulário chega como null e é gravado vazio
        texts = ("logo", "accent", "contact_name", "contact_email", "contact_phone", "plan", "notes",
                 "payment_method", "document")
        return super().to_internal_value(
            {k: "" if v is None and k in texts else v for k, v in data.items()}
        )

    def get_admins(self, tenant):
        if "admins" not in self.context:
            self.context["admins"] = {}
            for user in User.objects.filter(
                level="admin", tenant_id__isnull=False, deleted_at__isnull=True
            ).order_by("pk"):
                self.context["admins"].setdefault(user.tenant_id, []).append(user)
        return AdminSerializer(self.context["admins"].get(tenant.pk, []), many=True).data

    def validate_domain(self, value):
        value = clean_domain(value)
        if not value:
            raise serializers.ValidationError("Informe um domínio completo, como chesshall.com.")
        same = Tenant.objects.filter(domain=value).exclude(pk=getattr(self.instance, "pk", None))
        if value == clean_domain(settings.CENTRAL_DOMAIN) or same.exists():
            raise serializers.ValidationError("Este domínio já está em uso.")
        return value

    def validate_accent(self, value):
        if value and not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise serializers.ValidationError("Use uma cor no formato #RRGGBB.")
        return value.upper()

    def validate(self, attrs):
        if not self.instance and not attrs.get("admin"):
            raise serializers.ValidationError({"admin": {"username": ["Informe o administrador do cliente."]}})
        return attrs

    @transaction.atomic
    def create(self, data):
        admin = data.pop("admin")
        tenant = Tenant.objects.create(**data)
        AdminSerializer().create({**admin, "tenant_id": tenant.pk})
        return tenant

    def update(self, tenant, data):
        data.pop("admin", None)
        return super().update(tenant, data)
