from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from core.access import ALL_PERMISSIONS, GymScopedSerializer, user_permissions
from core.validators import validate_cpf
from gym.models import User
from gym.serializers import check_email_available, check_password_strength

from .models import Role, Staff

USER_FIELDS = ("full_name", "email", "document", "phone_number", "date_of_birth", "gender", "avatar_url")


def check_permissions(value, request):
    """Valida os nomes e impede conceder uma permissão que a própria pessoa não tem."""
    if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
        raise serializers.ValidationError('Envie uma lista, ex.: ["alunos.ver"].')
    unknown = sorted(set(value) - set(ALL_PERMISSIONS))
    if unknown:
        raise serializers.ValidationError(f"Permissão inexistente: {', '.join(unknown)}.")
    beyond = sorted(set(value) - user_permissions(request.user))
    if beyond:
        raise serializers.ValidationError(f"Você não pode conceder: {', '.join(beyond)}.")
    return sorted(set(value))


class RoleSerializer(serializers.ModelSerializer):
    """Cargo: modelo de permissões copiado para o funcionário ao ser escolhido."""

    class Meta:
        model = Role
        exclude = ("tenant_id",)
        read_only_fields = ("created_at", "updated_at")

    def validate_permissions(self, value):
        return check_permissions(value, self.context["request"])

    def validate_name(self, value):
        tenant = self.context["request"].user.tenant_id
        same = Role.objects.filter(tenant_id=tenant, name__iexact=value)
        if same.exclude(pk=getattr(self.instance, "pk", None)).exists():
            raise serializers.ValidationError("Já existe um cargo com este nome.")
        return value


class StaffSerializer(GymScopedSerializer):
    """Funcionário com o próprio acesso (e-mail e senha), em uma única operação."""

    full_name = serializers.CharField(max_length=255)
    email = serializers.EmailField(max_length=255)
    password = serializers.CharField(write_only=True, required=False, trim_whitespace=False)
    document = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    phone_number = serializers.CharField(max_length=20, required=False, allow_null=True, allow_blank=True)
    date_of_birth = serializers.DateField(required=False, allow_null=True)
    gender = serializers.ChoiceField(User.GENDER_CHOICES, required=False, allow_null=True)
    avatar_url = serializers.CharField(max_length=500, required=False, allow_null=True, allow_blank=True)
    role_name = serializers.CharField(source="role.name", read_only=True, default=None)

    class Meta:
        model = Staff
        fields = (
            "id", "user_id", "gym_id", "role", "role_name", "job_title", "permissions", "salary",
            "status", "hired_at", "fired_at", "created_at", "updated_at", "password", *USER_FIELDS,
        )
        read_only_fields = ("user_id", "fired_at", "created_at", "updated_at")

    def to_representation(self, instance):
        # Os dados pessoais ficam em gym.User; o viewset os carrega de uma vez em "users"
        users = self.context.get("users")
        user = users.get(instance.user_id) if users is not None else None
        user = user or User.objects.filter(pk=instance.user_id).first()
        for field in USER_FIELDS:
            setattr(instance, field, getattr(user, field, None))
        return super().to_representation(instance)

    def validate_email(self, value):
        return check_email_available(value, getattr(self.instance, "user_id", None))

    def validate_document(self, value):
        return validate_cpf(value)

    def validate_permissions(self, value):
        return check_permissions(value, self.context["request"])

    def validate_role(self, value):
        if value and value.tenant_id != self.context["request"].user.tenant_id:
            raise serializers.ValidationError("Cargo não encontrado.")
        return value

    def validate(self, attrs):
        if not self.instance and not attrs.get("password"):
            raise serializers.ValidationError({"password": ["Crie a senha de acesso do funcionário."]})
        if attrs.get("password"):
            check_password_strength(attrs["password"])
        role = attrs.get("role")
        if role and "permissions" not in attrs and role != getattr(self.instance, "role", None):
            attrs["permissions"] = check_permissions(role.permissions, self.context["request"])
        return attrs

    @transaction.atomic
    def create(self, data):
        person = {f: data.pop(f) for f in USER_FIELDS if f in data}
        status = data.get("status", "active")
        user = User.objects.create(
            **person, level="personal", gym_id=data["gym_id"], status=status,
            tenant_id=self.context["request"].user.tenant_id,
            password=make_password(data.pop("password")),
        )
        data.setdefault("hired_at", timezone.now())
        return Staff.objects.create(user_id=user.pk, **data)

    @transaction.atomic
    def update(self, staff, data):
        user = User.objects.select_for_update().get(pk=staff.user_id)
        for field in USER_FIELDS:
            if field in data:
                setattr(user, field, data.pop(field))
        password = data.pop("password", None)
        if password:
            user.password = make_password(password)
        status = data.get("status", staff.status)
        if password or status != staff.status:
            user.token_version += 1  # derruba as sessões abertas
        if status != staff.status:
            staff.fired_at = timezone.now() if status == "inactive" else None
        user.status, user.gym_id = status, data.get("gym_id", staff.gym_id)
        user.save()
        for field, value in data.items():
            setattr(staff, field, value)
        staff.updated_at = timezone.now()
        staff.save()
        return staff
