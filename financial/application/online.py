"""
Pagamento online de cobranças.

A baixa nunca confia no que chega de fora: o aviso só diz "confira", e a order é sempre
consultada no Mercado Pago com o token da academia. Repetir a conferência não muda nada.
"""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import APIException, ValidationError

from financial import mercadopago as mp
from financial.models import Checkout, GatewayAccount, OnlinePayment, Payment
from financial.secrets import decrypt, encrypt

from . import billing

VALID_FOR = timedelta(hours=24)
METHODS = {"bank_transfer": "pix", "credit_card": "card", "debit_card": "card", "prepaid_card": "card"}
MONEY_MOVED = ("processed", "refunded", "charged_back")
TEST_DOMAIN = "@testuser.com"


class GatewayUnavailable(APIException):
    status_code = 503
    default_detail = "O pagamento online está indisponível agora. Tente de novo em alguns minutos."


def connect(gym_id, token, test_mode):
    try:
        mp.check_token(token)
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


def notice_key(gym_id):
    """
    Parte secreta do endereço de aviso da academia, que o admin cadastra uma vez no Mercado Pago.
    Sai da SECRET_KEY: continua igual se a conta for trocada ou reconectada.
    """
    return salted_hmac("mercadopago-aviso", str(gym_id), algorithm="sha256").hexdigest()[:32]


def gym_of_notice(key):
    connected = GatewayAccount.objects.values_list("gym_id", flat=True)
    return next((gym_id for gym_id in connected if constant_time_compare(notice_key(gym_id), key)), None)


def open_checkout(payment, person, origin, email=""):
    """Endereço da página do Mercado Pago. Reaproveita a que ainda vale, para não cobrar em dobro."""
    if payment.status not in Payment.OPEN:
        raise ValidationError({"status": ["Esta cobrança não está em aberto."]})
    account = GatewayAccount.objects.filter(gym_id=payment.gym_id).first()
    if not account:
        raise ValidationError({"status": ["A academia ainda não recebe pagamentos online."]})
    now = timezone.now()
    current = payment.checkouts.filter(
        amount=payment.amount, expires_at__gt=now + timedelta(minutes=10)
    ).exclude(order_id="").order_by("-pk").first()  # sem order: página da API antiga, que não dá baixa
    if current:
        return current
    email = email or person.email
    if not email:
        raise ValidationError({"email": ["Informe o e-mail de quem vai pagar."]})
    if account.test_mode and not email.endswith(TEST_DOMAIN):
        email = f"comprador{TEST_DOMAIN}"  # o ambiente de teste só aceita este domínio
    reference, amount = uuid.uuid4().hex, str(payment.amount)
    first_name, _, last_name = person.full_name.strip().partition(" ")
    body = {
        "type": "online", "processing_mode": "manual", "capture_mode": "automatic_async",
        "external_reference": reference, "total_amount": amount, "expiration_time": "P1D",
        "payer": {"email": email, "first_name": first_name, **({"last_name": last_name.strip()} if last_name else {})},
        "items": [{"title": (payment.description or "Mensalidade")[:150], "quantity": 1, "unit_price": amount}],
    }
    if origin.startswith("https://"):  # sem HTTPS, a pessoa volta sozinha
        back = f"{origin}/aluno/pagamentos?cobranca={payment.pk}"
        body["config"] = {"online": {
            "success_url": back, "pending_url": back, "failure_url": back, "auto_return": "approved",
        }}
    try:
        order = mp.create_order(decrypt(account.access_token), body)
        order_id, url = order["id"], order["checkout_url"]
    except mp.GatewayError as error:
        if error.status == 400 and "email" in error.detail.lower():
            raise ValidationError({"email": ["O Mercado Pago não aceitou este e-mail. Use outro."]})
        raise GatewayUnavailable()
    except KeyError:
        raise GatewayUnavailable()
    return Checkout.objects.create(
        gym_id=payment.gym_id, payment=payment, reference=reference, order_id=order_id, amount=payment.amount,
        url=url, expires_at=now + VALID_FOR,
    )


def sync(checkout):
    """Confere no Mercado Pago a order de uma página e aplica o resultado."""
    token = token_of(checkout.gym_id)
    if not token or not checkout.order_id:
        return
    data = mp.get_order(token, checkout.order_id)
    # Sem pagamento, não há o que registrar
    if data.get("external_reference") == checkout.reference and data.get("status") in MONEY_MOVED:
        settle(checkout, data)


@transaction.atomic
def settle(checkout, data):
    # A trava na cobrança põe em fila avisos repetidos e a baixa manual
    payment = Payment.objects.select_for_update().get(pk=checkout.payment_id)
    record, _ = OnlinePayment.objects.get_or_create(
        gym_id=checkout.gym_id, provider_id=checkout.order_id,
        defaults={"checkout": checkout, "status": data["status"], "amount": money(data.get("total_paid_amount"))},
    )
    refunded_before = record.refunded
    record.status = data["status"]
    record.refunded = refunded(data)
    if record.status == "processed" and not record.outcome:
        # A order não traz a data da aprovação: a da última mudança é a mais próxima
        record.approved_at = min(parse_datetime(data.get("last_updated_date") or "") or timezone.now(), timezone.now())
        record.amount = money(data.get("total_paid_amount"))
        record.reason = problem(checkout, payment, record, data)
        if record.reason:
            record.outcome = "review"
        else:
            record.outcome = "settled"
            billing.pay(payment.pk, method(data), record.approved_at)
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
    if checkout.order_id.startswith("ORDTST") and not GatewayAccount.objects.filter(
        gym_id=checkout.gym_id, test_mode=True
    ).exists():
        return "Pagamento de teste em uma conta que não está em modo de teste."
    # O pago pode passar do total (juros do parcelamento), mas nunca ficar abaixo
    if (data.get("currency") or "BRL") != "BRL" or money(data.get("total_amount")) != checkout.amount \
            or payment.amount != checkout.amount or record.amount < checkout.amount:
        return "O valor pago é diferente do valor da cobrança."
    if record.refunded:
        return "Parte do valor foi devolvida ao aluno."
    if payment.status == "paid":
        return "A cobrança já estava paga: o aluno pagou duas vezes."
    if payment.status not in Payment.OPEN:
        return "A cobrança já estava cancelada."
    return ""


def transactions(data, kind):
    return (data.get("transactions") or {}).get(kind) or []


def refunded(data):
    return sum((money(r.get("amount")) for r in transactions(data, "refunds") if r.get("status") == "processed"), Decimal(0))


def method(data):
    paid = [p.get("payment_method") or {} for p in transactions(data, "payments") if p.get("status") == "processed"]
    used = paid[-1] if paid else {}
    return "pix" if used.get("id") == "pix" else METHODS.get(used.get("type"), "transfer")


def money(value):
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))
