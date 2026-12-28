"""Regras de matrícula: academia, situação, turma e vagas."""
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from gym.models import Graduation, UserModality
from modalities.models import ClassGroup, Modality


@transaction.atomic
def enroll(user, modality_id, by=None, promotion=None, **data):
    """
    Cria, altera ou reativa a matrícula do aluno na modalidade. Mudança de faixa entra no
    histórico em nome de "by"; promotion traz a data e a observação dela.
    """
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
    old_graduation = enrollment.graduation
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
    is_new = enrollment.pk is None
    enrollment.save()
    if enrollment.graduation and enrollment.graduation != old_graduation:
        Graduation.objects.create(
            enrollment=enrollment, name=enrollment.graduation, by_name=by.full_name if by else "",
            # A faixa com que o aluno chegou vale desde a matrícula
            **(promotion or {"date": enrollment.start_date if is_new else timezone.localdate()}),
        )
    return enrollment


@transaction.atomic
def sync_enrollments(user, items, by=None):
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
        enroll(user, by=by, **item)
