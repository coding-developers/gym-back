from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from core.access import GymScopedSerializer
from gym.models import User, UserModality

from .models import WEEKDAYS, ClassGroup, Modality


class ClassGroupSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(required=False)
    weekdays = serializers.ListField(
        child=serializers.ChoiceField(WEEKDAYS), allow_empty=False
    )
    enrolled = serializers.SerializerMethodField()
    teacher_name = serializers.SerializerMethodField()

    class Meta:
        model = ClassGroup
        fields = (
            "id", "name", "weekdays", "start_time", "end_time", "teacher_id", "teacher_name",
            "max_capacity", "enrolled", "status",
        )

    def get_enrolled(self, obj):
        return self.context.get("enrolled", {}).get(obj.pk, 0)

    def get_teacher_name(self, obj):
        return self.context.get("teachers", {}).get(obj.teacher_id)

    def validate_weekdays(self, value):
        return [day for day in WEEKDAYS if day in value]


class ModalitySerializer(GymScopedSerializer):
    """
    Modalidade com as turmas dentro ("class_groups"). Ao editar enviando class_groups:
    turma com id é alterada, sem id é criada e a que não vier é removida.
    """

    class_groups = ClassGroupSerializer(many=True, required=False)
    weekdays = serializers.SerializerMethodField(help_text="Dias em que há alguma turma")

    class Meta:
        model = Modality
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at", "deleted_at")
        extra_kwargs = {"price": {"min_value": 0}, "max_capacity": {"min_value": 1}}

    def get_weekdays(self, obj):
        used = {
            day for g in obj.class_groups.all()
            if g.deleted_at is None and g.status == "active" for day in g.weekdays
        }
        return [day for day in WEEKDAYS if day in used]

    def to_representation(self, instance):
        groups = [g for g in instance.class_groups.all() if g.deleted_at is None]
        if "teachers" not in self.context:  # fora da listagem
            self.context.update(group_context([instance]))
        data = super().to_representation(instance)
        data["class_groups"] = ClassGroupSerializer(groups, many=True, context=self.context).data
        return data

    def validate(self, attrs):
        if self.instance and attrs.get("gym_id", self.instance.gym_id) != self.instance.gym_id:
            raise serializers.ValidationError(
                {"gym_id": ["Uma modalidade não muda de academia. Cadastre-a na outra."]}
            )
        gym_id = self.current(attrs, "gym_id")
        current = {}
        if self.instance:
            current = {g.pk: g for g in self.instance.class_groups.filter(deleted_at__isnull=True)}
        for group in attrs.get("class_groups", []):
            existing = current.get(group.get("id"))
            if group.get("id") and existing is None:
                self._fail("Turma não encontrada nesta modalidade.")
            # Em PATCH o DRF não exige os campos das turmas: cobra aqui para as novas
            for field in ("name", "weekdays", "start_time", "end_time"):
                if existing is None and field not in group:
                    self._fail(f"Toda turma nova precisa de {field}.")
            name = group.get("name", getattr(existing, "name", None))
            start = group.get("start_time", getattr(existing, "start_time", None))
            end = group.get("end_time", getattr(existing, "end_time", None))
            if end <= start:
                self._fail(f"Em {name}, o fim deve ser depois do início.")
            teacher = group.get("teacher_id")
            if teacher and not User.objects.filter(
                pk=teacher, gym_id=gym_id, level="personal", deleted_at__isnull=True
            ).exists():
                self._fail(f"Professor de {name} não encontrado nesta academia.")
        return attrs

    @staticmethod
    def _fail(message):
        raise serializers.ValidationError({"class_groups": [message]})

    @transaction.atomic
    def create(self, validated_data):
        groups = validated_data.pop("class_groups", [])
        modality = Modality.objects.create(**validated_data)
        self._save_groups(modality, groups)
        return modality

    @transaction.atomic
    def update(self, instance, validated_data):
        groups = validated_data.pop("class_groups", None)
        validated_data["updated_at"] = timezone.now()
        modality = super().update(instance, validated_data)
        if groups is not None:
            keep = {g["id"] for g in groups if g.get("id")}
            removed = modality.class_groups.filter(deleted_at__isnull=True).exclude(pk__in=keep)
            busy = UserModality.objects.filter(
                class_group_id__in=removed.values("pk"), status__in=("active", "paused")
            )
            if busy.exists():
                self._fail("Há alunos na turma removida. Mude-os de turma antes.")
            removed.update(deleted_at=timezone.now())
            self._save_groups(modality, groups)
        modality._prefetched_objects_cache = {}
        return modality

    @staticmethod
    def _save_groups(modality, groups):
        for group in groups:
            data = dict(group)
            ClassGroup.objects.update_or_create(
                pk=data.pop("id", None), modality=modality, defaults=data
            )


def group_context(modalities):
    """Nomes dos professores e alunos por turma, sem uma consulta para cada turma."""
    from django.db.models import Count

    groups = [g for m in modalities for g in m.class_groups.all()]
    enrolled = (
        UserModality.objects.filter(class_group_id__in=[g.pk for g in groups], status="active")
        .values_list("class_group_id").annotate(Count("pk"))
    )
    teachers = User.objects.filter(pk__in={g.teacher_id for g in groups} - {None})
    return {
        "enrolled": dict(enrolled),
        "teachers": dict(teachers.values_list("pk", "full_name")),
    }
