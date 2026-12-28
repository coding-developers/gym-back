import re
from decimal import Decimal

from django.contrib.auth.hashers import is_password_usable, make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from core.access import GymScopedSerializer
from core.validators import validate_cpf

from .enrollments import enroll, sync_enrollments
from .models import Graduation, User, UserModality


def check_password_strength(password):
    try:
        validate_password(password)
    except DjangoValidationError as e:
        raise serializers.ValidationError({"password": list(e.messages)})
    return password


def check_email_available(email, exclude_pk=None):
    email = (email or "").strip().lower() or None
    taken = User.objects.filter(email__iexact=email, deleted_at__isnull=True)
    if email and taken.exclude(pk=exclude_pk).exists():
        raise serializers.ValidationError("Este e-mail já está em uso.")
    return email


def check_username(value, tenant_id, exclude_pk=None):
    value = (value or "").strip().lower() or None
    if value and not re.fullmatch(r"[a-z0-9._-]{3,40}", value):
        raise serializers.ValidationError("Use de 3 a 40 letras sem acento, números, ponto, hífen ou _.")
    same = User.objects.filter(username=value, tenant_id=tenant_id, deleted_at__isnull=True)
    if value and tenant_id and same.exclude(pk=exclude_pk).exists():
        raise serializers.ValidationError("Este usuário já existe.")
    return value


class GraduateSerializer(serializers.Serializer):
    graduation = serializers.CharField(max_length=60)
    date = serializers.DateField(required=False)
    notes = serializers.CharField(max_length=255, required=False, allow_blank=True, allow_null=True)

    def validate_date(self, value):
        if value > timezone.localdate():
            raise serializers.ValidationError("A data está no futuro.")
        return value


class GraduationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Graduation
        fields = ("id", "enrollment", "name", "date", "notes", "by_name")


class EnrollmentSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="user.full_name", read_only=True)

    class Meta:
        model = UserModality
        fields = (
            "id", "user", "student_name", "modality_id", "class_group_id", "status",
            "discount_type", "discount_value", "discount_reason", "graduation",
            "start_date", "end_date",
        )
        read_only_fields = ("end_date",)
        validators = []  # matricular de novo reativa a matrícula antiga

    def validate_user(self, value):
        from core.access import allowed_gym_ids

        gyms = allowed_gym_ids(self.context["request"].user)
        if value.level != "client" or value.deleted_at or value.gym_id not in gyms:
            raise serializers.ValidationError("Aluno não encontrado.")
        return value

    def validate(self, attrs):
        def current(field, default):
            return attrs.get(field, getattr(self.instance, field, default))

        kind, value = current("discount_type", "none"), current("discount_value", Decimal("0"))
        if value < 0:
            raise serializers.ValidationError({"discount_value": ["O desconto não pode ser negativo."]})
        if kind == "percent" and value > 100:
            raise serializers.ValidationError({"discount_value": ["O desconto vai de 0 a 100%."]})
        if kind == "none":
            attrs["discount_value"] = Decimal("0")
        if self.instance:
            attrs.pop("user", None)
            attrs.pop("modality_id", None)
        return attrs

    def create(self, validated_data):
        return enroll(validated_data.pop("user"), by=self.context["request"].user, **validated_data)

    def update(self, instance, validated_data):
        return enroll(
            instance.user, modality_id=instance.modality_id, by=self.context["request"].user, **validated_data
        )


class StudentEnrollmentSerializer(EnrollmentSerializer):
    """Matrícula dentro do cadastro do aluno (sem repetir o aluno)."""

    class Meta(EnrollmentSerializer.Meta):
        fields = tuple(
            f for f in EnrollmentSerializer.Meta.fields if f not in ("user", "student_name")
        )


class UserSerializer(GymScopedSerializer):
    """Aluno. "modality_ids" é o atalho sem turma nem desconto; "enrollments", a forma completa."""

    gym_id = serializers.IntegerField()
    modalities = serializers.SerializerMethodField()
    modality_ids = serializers.ListField(
        child=serializers.IntegerField(), write_only=True, required=False
    )
    enrollments = StudentEnrollmentSerializer(many=True, required=False, write_only=True)

    class Meta:
        model = User
        exclude = ("token_version", "tenant_id")
        read_only_fields = (
            "status_payment", "next_date_payment", "last_date_payment",
            "created_at", "updated_at", "deleted_at",
        )
        # O aluno pode não ter e-mail nem acesso (ex.: crianças)
        extra_kwargs = {"password": {"write_only": True, "required": False, "allow_blank": True}}

    def get_modalities(self, obj):
        return [e.modality_id for e in obj.user_modalities.all() if e.status == "active"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["enrollments"] = StudentEnrollmentSerializer(
            instance.user_modalities.all(), many=True, context=self.context
        ).data
        if instance.level == "client":
            late = getattr(instance, "has_late_payment", False)
            data["status_payment"] = "overdue" if late else "active"
            data["has_access"] = is_password_usable(instance.password)
        return data

    def validate_level(self, value):
        if value not in (None, "client"):
            raise serializers.ValidationError("Cadastre funcionários em /api/staff/.")
        return "client"

    def validate_email(self, value):
        return check_email_available(value, getattr(self.instance, "pk", None))

    def validate_username(self, value):
        return check_username(
            value, self.context["request"].user.tenant_id, getattr(self.instance, "pk", None)
        )

    def validate_document(self, value):
        return validate_cpf(value)

    def validate_guardian_document(self, value):
        return validate_cpf(value)

    def validate_date_of_birth(self, value):
        if value and value > timezone.localdate():
            raise serializers.ValidationError("A data de nascimento está no futuro.")
        return value

    def validate(self, attrs):
        moving = self.instance and attrs.get("gym_id", self.instance.gym_id) != self.instance.gym_id
        if moving and self.instance.user_modalities.exclude(status="cancelled").exists():
            raise serializers.ValidationError(
                {"gym_id": ["Cancele as matrículas do aluno antes de mudá-lo de academia."]}
            )
        birth = self.current(attrs, "date_of_birth")
        today = timezone.localdate()
        minor = birth and (today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))) < 18
        if minor and not self.instance and not attrs.get("guardian_name"):
            raise serializers.ValidationError(
                {"guardian_name": ["Informe o responsável: o aluno é menor de idade."]}
            )
        if attrs.get("password"):
            check_password_strength(attrs["password"])
            if not (self.current(attrs, "username") or self.current(attrs, "email")):
                raise serializers.ValidationError(
                    {"username": ["Para o aluno entrar, informe um usuário ou um e-mail."]}
                )
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        enrollments = self._pop_enrollments(validated_data)
        # Senha vazia vira senha inutilizável: o aluno existe, mas não entra no sistema
        validated_data["password"] = make_password(validated_data.get("password") or None)
        validated_data["level"] = "client"
        validated_data["tenant_id"] = self.context["request"].user.tenant_id
        user = User.objects.create(**validated_data)
        if enrollments:
            sync_enrollments(user, enrollments, by=self.context["request"].user)
        return user

    @transaction.atomic
    def update(self, instance, validated_data):
        enrollments = self._pop_enrollments(validated_data)
        password = validated_data.pop("password", None)
        validated_data.pop("level", None)
        if password:
            instance.password = make_password(password)
            instance.token_version += 1
        if validated_data.get("day_of_payment", instance.day_of_payment) != instance.day_of_payment:
            instance.next_date_payment = None  # recalculado com o novo dia
        user = super().update(instance, validated_data)
        if enrollments is not None:
            sync_enrollments(user, enrollments, by=self.context["request"].user)
        from financial.application.billing import refresh_student_dates

        refresh_student_dates(user.pk)
        return user

    @staticmethod
    def _pop_enrollments(data):
        ids, full = data.pop("modality_ids", None), data.pop("enrollments", None)
        if full is not None:
            return [dict(item) for item in full]
        return None if ids is None else [{"modality_id": i} for i in dict.fromkeys(ids)]
