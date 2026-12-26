"""Geração e baixa de mensalidades."""
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from financial.models import Payment
from gym.dates import due_date_in, next_due_date
from gym.models import User, UserModality
from modalities.models import Modality

DEFAULT_DUE_DAY = 10


def discount_amount(price, discount_type, discount_value):
    if discount_type == "percent":
        value = price * discount_value / 100
    elif discount_type == "fixed":
        value = discount_value
    else:
        value = Decimal("0")
    return min(price, value.quantize(Decimal("0.01"), ROUND_HALF_UP))


@transaction.atomic
def generate_charges(gym_ids, month):
    """
    Cria a mensalidade do mês para cada matrícula ativa, com desconto aplicado.
    Pode rodar quantas vezes quiser: não duplica. Devolve quantas foram criadas.
    """
    month = month.replace(day=1)
    enrollments = UserModality.objects.select_related("user").filter(
        status="active", user__gym_id__in=gym_ids, user__level="client",
        user__status="active", user__deleted_at__isnull=True,
    )
    modalities = Modality.objects.filter(
        gym_id__in=gym_ids, status="active", deleted_at__isnull=True
    ).in_bulk()
    already = set(
        Payment.objects.filter(reference_month=month, gym_id__in=gym_ids)
        .exclude(enrollment_id=None).values_list("enrollment_id", flat=True)
    )
    charges = []
    for enrollment in enrollments:
        modality, user = modalities.get(enrollment.modality_id), enrollment.user
        started_later = enrollment.start_date.replace(day=1) > month
        if enrollment.pk in already or started_later or not modality or not modality.price:
            continue
        discount = discount_amount(
            modality.price, enrollment.discount_type, enrollment.discount_value
        )
        if discount >= modality.price:
            continue  # bolsista integral
        due = due_date_in(month.year, month.month, user.day_of_payment or DEFAULT_DUE_DAY)
        charges.append(Payment(
            gym_id=user.gym_id, user_id=user.pk, modality_id=modality.pk,
            enrollment_id=enrollment.pk, reference_month=month,
            amount=modality.price - discount, discount=discount,
            due_date=max(due, enrollment.start_date),
            description=f"Mensalidade {modality.name} {month:%m/%Y}",
        ))
    # ignore_conflicts: duas gerações simultâneas também não duplicam
    Payment.objects.bulk_create(charges, ignore_conflicts=True)
    for user_id in {c.user_id for c in charges}:
        refresh_student_dates(user_id)
    return len(charges)


@transaction.atomic
def pay(payment_id, payment_method=None, paid_at=None):
    payment = Payment.objects.select_for_update().get(pk=payment_id)
    if payment.status not in Payment.OPEN:
        raise ValidationError({"status": ["Só pagamentos em aberto podem receber baixa."]})
    payment.status = "paid"
    payment.paid_at = paid_at or timezone.now()
    payment.payment_method = payment_method or payment.payment_method
    payment.updated_at = timezone.now()
    payment.save()
    refresh_student_dates(payment.user_id)
    return payment


@transaction.atomic
def change_status(payment_id, status):
    """Cancela ou reabre (estorna a baixa de) um pagamento."""
    payment = Payment.objects.select_for_update().get(pk=payment_id)
    payment.status, payment.paid_at, payment.updated_at = status, None, timezone.now()
    payment.save()
    refresh_student_dates(payment.user_id)
    return payment


def refresh_student_dates(user_id):
    """Próximo vencimento = cobrança em aberto mais antiga; sem nenhuma, o próximo dia de pagamento."""
    user = User.objects.filter(pk=user_id).first()
    if user is None:
        return
    payments = Payment.objects.filter(user_id=user_id)
    open_due = (
        payments.filter(status__in=Payment.OPEN, due_date__isnull=False)
        .order_by("due_date").values_list("due_date", flat=True).first()
    )
    paid = payments.filter(status="paid", paid_at__isnull=False).order_by("-paid_at").first()
    next_date = open_due
    if next_date is None and user.day_of_payment:
        next_date = next_due_date(user.day_of_payment, timezone.localdate())
        last_charge = (
            payments.filter(status="paid", reference_month__isnull=False)
            .order_by("-reference_month").first()
        )
        if last_charge and last_charge.reference_month >= next_date.replace(day=1):
            ref = last_charge.reference_month
            year, month = (ref.year + 1, 1) if ref.month == 12 else (ref.year, ref.month + 1)
            next_date = due_date_in(year, month, user.day_of_payment)
    User.objects.filter(pk=user_id).update(
        next_date_payment=next_date,
        last_date_payment=timezone.localtime(paid.paid_at).date() if paid else None,
    )
