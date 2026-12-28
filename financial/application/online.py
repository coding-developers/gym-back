"""
Pagamento online de cobranças.

A baixa nunca confia no que chega de fora: o aviso só diz "confira", e o pagamento é sempre
consultado no Mercado Pago com o token da academia. Repetir a conferência não muda nada.
"""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import APIException, ValidationError

from financial import mercadopago as mp
from financial.models import Checkout, GatewayAccount, OnlinePayment, Payment
from financial.secrets import decrypt, encrypt

from . import billing

VALID_FOR = timedelta(hours=24)
METHODS = {"bank_transfer": "pix", "credit_card": "card", "debit_card": "card", "prepaid_card": "card"}


class GatewayUnavailable(APIException):
    status_code = 503
    default_detail = "O pagamento online está indisponível agora. Tente de novo em alguns minutos."


def connect(gym_id, token, test_mode):
    try:
        mp.search_payments(token, "teste-de-conexao")
    except mp.GatewayError as error:
        if error.unauthorized:
            raise ValidationError({"access_token": ["O Mercado Pago recusou este Access Token."]})
        raise GatewayUnavailable()
    return GatewayAccount.objects.update_or_create(gym_id=gym_id, defaults={
        "access_token": encrypt(token), "token_hint": token[-4:], "test_mode": test_mode,
        "connected_at": timezone.now(),
    })[0]


def token_of(gym_id):
    account = GatewayAccount.objects.filter(gym_id=gym_id).first()
    return account and decrypt(account.access_token)


def open_checkout(payment, person, origin):
    """Endereço da página do Mercado Pago. Reaproveita a que ainda vale, para não cobrar em dobro."""
    if payment.status not in Payment.OPEN:
        raise ValidationError({"status": ["Esta cobrança não está em aberto."]})
    token = token_of(payment.gym_id)
    if not token:
        raise ValidationError({"status": ["A academia ainda não recebe pagamentos online."]})
    now = timezone.now()
    current = payment.checkouts.filter(
        amount=payment.amount, expires_at__gt=now + timedelta(minutes=10)
    ).order_by("-pk").first()
    if current:
        return current
    reference, expires_at = uuid.uuid4().hex, now + VALID_FOR
    title = payment.description or "Mensalidade"
    body = {
        "items": [{
            "id": str(payment.pk), "title": title[:250], "quantity": 1,
            "unit_price": float(payment.amount), "currency_id": "BRL",
        }],
        "external_reference": reference,
        "expires": True,
        "expiration_date_to": timezone.localtime(expires_at).isoformat(timespec="milliseconds"),
    }
    if person.email:
        body["payer"] = {"name": person.full_name, "email": person.email}
    if origin.startswith("https://"):  # exigência do Mercado Pago; sem HTTPS, a pessoa volta sozinha
        back = f"{origin}/aluno/pagamentos?cobranca={payment.pk}"
        body.update(
            notification_url=f"{origin}/avisos/mercadopago/{reference}",
            back_urls={"success": back, "pending": back, "failure": back}, auto_return="approved",
        )
    try:
        url = mp.create_preference(token, body)["init_point"]
    except (mp.GatewayError, KeyError):
        raise GatewayUnavailable()
    return Checkout.objects.create(
        gym_id=payment.gym_id, payment=payment, reference=reference, amount=payment.amount,
        url=url, expires_at=expires_at,
    )


def sync(checkout, provider_id=None):
    """Confere no Mercado Pago os pagamentos de uma página e aplica o resultado."""
    token = token_of(checkout.gym_id)
    if not token:
        return
    found = [mp.get_payment(token, provider_id)] if provider_id else mp.search_payments(token, checkout.reference)
    for data in found:
        if data.get("external_reference") == checkout.reference:
            settle(checkout, data)


@transaction.atomic
def settle(checkout, data):
    # A trava na cobrança põe em fila avisos repetidos e a baixa manual
    payment = Payment.objects.select_for_update().get(pk=checkout.payment_id)
    record, _ = OnlinePayment.objects.get_or_create(
        gym_id=checkout.gym_id, provider_id=str(data["id"]),
        defaults={"checkout": checkout, "status": data["status"], "amount": money(data["transaction_amount"])},
    )
    refunded_before = record.refunded
    record.status = data["status"]
    record.refunded = money(data.get("transaction_amount_refunded"))
    if record.status == "approved" and not record.outcome:
        record.approved_at = min(parse_datetime(data.get("date_approved") or "") or timezone.now(), timezone.now())
        record.reason = problem(checkout, payment, record, data)
        if record.reason:
            record.outcome = "review"
        else:
            record.outcome = "settled"
            billing.pay(payment.pk, METHODS.get(data.get("payment_type_id"), "transfer"), record.approved_at)
    elif record.outcome in ("settled", "reviewed") and record.approved_at:
        returned = record.status in ("refunded", "charged_back")
        if returned and payment.status == "paid" and payment.paid_at == record.approved_at:
            billing.change_status(payment.pk, "pending")
            record.outcome, record.reason = "review", "O valor foi devolvido ao aluno: a cobrança voltou a ficar em aberto."
        elif record.refunded > refunded_before:
            record.outcome, record.reason = "review", "Parte do valor foi devolvida ao aluno."
    record.save()


def problem(checkout, payment, record, data):
    """Por que o dinheiro que entrou não pode dar baixa sozinho. Vazio = pode."""
    if data.get("live_mode") is False and not GatewayAccount.objects.filter(
        gym_id=checkout.gym_id, test_mode=True
    ).exists():
        return "Pagamento de teste em uma conta que não está em modo de teste."
    if data.get("currency_id") != "BRL" or record.amount != checkout.amount or payment.amount != checkout.amount:
        return "O valor pago é diferente do valor da cobrança."
    if payment.status == "paid":
        return "A cobrança já estava paga: o aluno pagou duas vezes."
    if payment.status not in Payment.OPEN:
        return "A cobrança já estava cancelada."
    return ""


def money(value):
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))
