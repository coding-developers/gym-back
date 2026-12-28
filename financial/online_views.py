from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from core.access import AreaPermission, IsAdmin, IsStudent, allowed_gym_ids
from gym.models import User

from .application import online
from .mercadopago import GatewayError
from .models import Checkout, GatewayAccount, OnlinePayment, Payment


class GatewaySerializer(serializers.Serializer):
    access_token = serializers.RegexField(r"^[\w-]{20,300}$", error_messages={
        "invalid": "Cole o Access Token inteiro, sem espaços."})
    test_mode = serializers.BooleanField(default=False)


class GatewayView(APIView):
    """Conta do Mercado Pago da academia. Só o administrador; o token nunca é devolvido."""

    permission_classes = [IsAdmin]

    def check(self, gym_id):
        if gym_id not in allowed_gym_ids(self.request.user):
            raise NotFound("Academia não encontrada.")
        return GatewayAccount.objects.filter(gym_id=gym_id).first()

    def describe(self, gym_id, account):
        return Response({
            "notice_path": f"/avisos/mercadopago/{online.notice_key(gym_id)}",
            "connected": bool(account), "token_hint": account and account.token_hint,
            "test_mode": bool(account and account.test_mode), "connected_at": account and account.connected_at,
        })

    def get(self, request, gym_id):
        return self.describe(gym_id, self.check(gym_id))

    def post(self, request, gym_id):
        self.check(gym_id)
        data = GatewaySerializer(data=request.data)
        data.is_valid(raise_exception=True)
        return self.describe(gym_id, online.connect(
            gym_id, data.validated_data["access_token"], data.validated_data["test_mode"]
        ))

    def delete(self, request, gym_id):
        account = self.check(gym_id)
        if account:
            account.delete()
        return self.describe(gym_id, None)


class ReviewView(APIView):
    """Pagamentos online que entraram e não deram baixa sozinhos, ou que foram devolvidos."""

    area = "financeiro"

    def get_permissions(self):
        self.action_permissions = {None: "financeiro.editar" if self.request.method == "POST" else "financeiro.ver"}
        return [AreaPermission()]

    def rows(self):
        return OnlinePayment.objects.filter(gym_id__in=allowed_gym_ids(self.request.user), outcome="review")

    def get(self, request):
        rows = list(self.rows().select_related("checkout__payment"))
        people = User.objects.in_bulk({r.checkout.payment.user_id for r in rows})
        return Response([{
            "id": r.pk, "gym_id": r.gym_id, "provider_id": r.provider_id, "amount": r.amount, "reason": r.reason,
            "approved_at": r.approved_at, "description": r.checkout.payment.description,
            "student": getattr(people.get(r.checkout.payment.user_id), "full_name", None),
        } for r in rows])

    def post(self, request, pk):
        row = get_object_or_404(self.rows(), pk=pk)
        row.outcome = "reviewed"
        row.save(update_fields=["outcome"])
        return Response(None)


class PayThrottle(UserRateThrottle):
    scope = "online"


class MyPaymentView(APIView):
    permission_classes = [IsStudent]
    throttle_classes = [PayThrottle]

    def get_payment(self, pk):
        # Só as próprias cobranças
        user = self.request.user
        return get_object_or_404(Payment, pk=pk, user_id=user.pk, gym_id=user.gym_id)


class PayerSerializer(serializers.Serializer):
    # Só para quem não tem e-mail no cadastro; não fica guardado
    email = serializers.EmailField(required=False, allow_blank=True, default="")


class CheckoutView(MyPaymentView):
    """Abre a página de pagamento do Mercado Pago para uma cobrança do aluno."""

    def post(self, request, pk):
        origin = request.headers.get("X-Panel-Origin", "")
        data = PayerSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        checkout = online.open_checkout(self.get_payment(pk), request.user, origin, data.validated_data["email"])
        return Response({"url": checkout.url})


class SyncView(MyPaymentView):
    """Confere se o pagamento já caiu, sem depender do aviso do Mercado Pago."""

    def post(self, request, pk):
        payment = self.get_payment(pk)
        try:
            for checkout in payment.checkouts.order_by("-pk")[:5]:
                online.sync(checkout)
        except GatewayError:
            raise online.GatewayUnavailable()
        payment.refresh_from_db()
        return Response({"status": payment.status})


class WebhookView(APIView):
    """
    Aviso do Mercado Pago. Não exige sessão: o endereço tem a chave secreta da academia e o aviso só
    dispara a consulta da order no próprio Mercado Pago.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request, key):
        if online.gym_of_notice(key) is None:
            raise NotFound("Endereço de aviso desconhecido.")
        body = request.data if isinstance(request.data, dict) else {}
        inner = body.get("data") if isinstance(body.get("data"), dict) else {}
        order_id = str(inner.get("id") or request.query_params.get("data.id") or "")
        # Simulações e vendas que a academia fez por fora do sistema não têm página aqui
        # Academias que dividem a mesma conta recebem os avisos pelo endereço de uma delas
        checkout = order_id and Checkout.objects.filter(order_id=order_id).first()
        if checkout:
            try:
                online.sync(checkout)
            except GatewayError:
                raise online.GatewayUnavailable()  # o Mercado Pago tenta de novo
        return Response(None)
