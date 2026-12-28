import re

from rest_framework import serializers

from core.validators import validate_cnpj

from .models import Company


class CompanySerializer(serializers.ModelSerializer):
    document = serializers.CharField(help_text="CNPJ, com ou sem pontuação")

    class Meta:
        model = Company
        exclude = ("tenant_id",)
        read_only_fields = ("created_at", "updated_at", "deleted_at")

    def validate_document(self, value):
        value = validate_cnpj(value)
        same = Company.objects.filter(
            document=value, tenant_id=self.context["request"].user.tenant_id, deleted_at__isnull=True
        )
        if same.exclude(pk=getattr(self.instance, "pk", None)).exists():
            raise serializers.ValidationError("Você já cadastrou uma academia com este CNPJ.")
        return value

    def validate_zip_code(self, value):
        if not value:
            return value
        digits = re.sub(r"\D", "", value)
        if len(digits) != 8:
            raise serializers.ValidationError("CEP inválido.")
        return digits

    def validate_state(self, value):
        value = value.upper() if value else value
        states = "AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI RJ RN RS RO RR SC SP SE TO"
        if value and value not in states.split():
            raise serializers.ValidationError("UF inválida.")
        return value

    def create(self, validated_data):
        validated_data.setdefault("status", "active")
        return super().create(validated_data)
