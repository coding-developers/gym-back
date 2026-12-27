"""Regras de matrícula: academia, situação, turma e vagas."""
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from gym.models import UserModality
from modalities.models import ClassGroup, Modality


@transaction.atomic
def enroll(user, modality_id, **data):
    """Cria, altera ou reativa a matrícula do aluno na modalidade."""
    modality = (
        Modality.objects.select_for_update()  # segura a contagem de vagas
        .filter(pk=modality_id, gym_id=user.gym_id, deleted_at__isnull=True).first()
    )
    if modality is None:
        raise ValidationError({"modality_id": ["Modalidade não encontrada na academia do aluno."]})
    enrollment = UserModality.objects.filter(user=user, modality_id=modality_id).first()
    was_active = bool(enrollment and enrollment.status == "active")
    old_group = enrollment.class_group_id if enrollment else None
    if enrollment is None:
        enrollment = UserModality(user=user, modality_id=modality_id)
    elif enrollment.status == "cancelled" and data.get("status", "active") == "active":
        data.setdefault("start_date", timezone.localdate())
        enrollment.end_date = None
    data.setdefault("status", "active" if enrollment.status == "cancelled" else enrollment.status)
    for field, value in data.items():
        setattr(enrollment, field, value)
    if enrollment.status == "cancelled" and enrollment.end_date is None:
        enrollment.end_date = timezone.localdate()

    group = None
    if enrollment.class_group_id:
        group = ClassGroup.objects.filter(
            pk=enrollment.class_group_id, modality=modality, deleted_at__isnull=True
        ).first()
        if group is None and enrollment.status != "cancelled":
            raise ValidationError({"class_group_id": ["Turma não encontrada nesta modalidade."]})
    if enrollment.status == "active":
        others = UserModality.objects.filter(modality_id=modality_id, status="active").exclude(
            pk=enrollment.pk
        )
        if not was_active:
            if modality.status != "active":
                raise ValidationError({"modality_id": [f"{modality.name} está inativa."]})
            if modality.max_capacity is not None and others.count() >= modality.max_capacity:
                raise ValidationError({"modality_id": [f"{modality.name} não tem vagas."]})
        if group and (not was_active or old_group != group.pk):
            if group.status != "active":
                raise ValidationError({"class_group_id": [f"A turma {group.name} está inativa."]})
            if (
                group.max_capacity is not None
                and others.filter(class_group_id=group.pk).count() >= group.max_capacity
            ):
                raise ValidationError({"class_group_id": [f"A turma {group.name} não tem vagas."]})
    enrollment.save()
    return enrollment


@transaction.atomic
def sync_enrollments(user, items):
    """Deixa o aluno matriculado exatamente nas modalidades informadas."""
    ids = [item.get("modality_id") for item in items]
    if None in ids:
        raise ValidationError({"enrollments": ["Informe a modalidade de cada matrícula."]})
    if len(ids) != len(set(ids)):
        raise ValidationError({"enrollments": ["A mesma modalidade foi informada duas vezes."]})
    user.user_modalities.exclude(modality_id__in=ids).exclude(status="cancelled").update(
        status="cancelled", end_date=timezone.localdate()
    )
    for item in items:
        enroll(user, **item)
