from django.http import HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from company.models import Company
from core.access import AreaPermission, GymScopedViewSet, allowed_gym_ids, requested_gym_ids
from core.renderers import DestroyMixin
from gym.models import User
from products.models import Product
from tenants.models import Tenant

from .application import billing, exports, reports, sales
from .models import Entry, Payment, ProductTransaction, Sale
from .serializers import (
    EntrySerializer,
    GenerateSerializer,
    PaymentSerializer,
    PaySerializer,
    ProductTransactionSerializer,
    SaleSerializer,
)


def period(request):
    """Lê start_date e end_date (AAAA-MM-DD) e recusa datas inválidas."""
    dates = []
    for name in ("start_date", "end_date"):
        raw, value = request.query_params.get(name), None
        if raw:
            try:
                value = parse_date(raw)
            except ValueError:
                value = None
            if value is None:
                raise ValidationError({name: ["Use o formato AAAA-MM-DD."]})
        dates.append(value)
    if all(dates) and dates[0] > dates[1]:
        raise ValidationError({"end_date": ["O fim do período é anterior ao início."]})
    return dates


class LedgerMixin:
    """Filtros por período e número, e nomes das pessoas sem uma consulta por linha."""

    date_field = "created_at"
    number_filters = ()
    text_filters = ()
    people_fields = ("user_id",)

    def get_queryset(self):
        qs = super().get_queryset()
        if getattr(self, "swagger_fake_view", False) or self.action != "list":
            return qs
        params = self.request.query_params
        for name in self.number_filters:
            if params.get(name):
                if not params[name].isdigit():
                    raise ValidationError({name: ["Informe um número."]})
                qs = qs.filter(**{name: params[name]})
        for name in self.text_filters:
            if params.get(name):
                qs = qs.filter(**{name: params[name]})
        start, end = period(self.request)
        if self.date_field == "due_date":
            qs = qs.filter(due_date__gte=start) if start else qs
            return qs.filter(due_date__lte=end) if end else qs
        return reports._between(qs, self.date_field, start, end)

    def get_serializer(self, *args, **kwargs):
        if kwargs.get("many"):
            rows = list(args[0])
            args = (rows, *args[1:])
            kwargs["context"] = {**self.get_serializer_context(), **self.names(rows)}
        return super().get_serializer(*args, **kwargs)

    def names(self, rows):
        ids = {getattr(r, f) for r in rows for f in self.people_fields} - {None}
        return {"people": User.objects.in_bulk(list(ids))}


class PaymentViewSet(DestroyMixin, LedgerMixin, GymScopedViewSet):
    """
    Mensalidades e cobranças. Filtros: gym_id, user_id, modality_id, status (inclui overdue),
    start_date e end_date (vencimento). Excluir cancela a cobrança e mantém o histórico.
    """

    area = "financeiro"
    queryset = Payment.objects.all()
    serializer_class = PaymentSerializer
    date_field = "due_date"
    number_filters = ("user_id", "modality_id")
    action_permissions = {
        "pay": "financeiro.editar", "reopen": "financeiro.editar", "generate": "financeiro.criar",
    }

    def filter_status(self, qs, value):
        today = timezone.localdate()
        if value == "overdue":
            return qs.filter(status__in=Payment.OPEN, due_date__lt=today)
        if value == "pending":
            return qs.filter(status__in=Payment.OPEN).exclude(due_date__lt=today)
        return qs.filter(status=value)

    def perform_destroy(self, instance):
        billing.change_status(instance.pk, "cancelled")

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        """Dá baixa no pagamento."""
        data = PaySerializer(data=request.data)
        data.is_valid(raise_exception=True)
        payment = billing.pay(self.get_object().pk, **data.validated_data)
        return Response(self.get_serializer(payment).data)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        """Desfaz a baixa ou o cancelamento."""
        payment = billing.change_status(self.get_object().pk, "pending")
        return Response(self.get_serializer(payment).data)

    @action(detail=False, methods=["post"])
    def generate(self, request):
        """Gera as mensalidades do mês (atual por padrão). Repetir não duplica."""
        data = GenerateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        gyms = allowed_gym_ids(request.user)
        gym_id = data.validated_data.get("gym_id")
        if gym_id is not None:
            if gym_id not in gyms:
                raise ValidationError({"gym_id": ["Academia não encontrada."]})
            gyms = [gym_id]
        month = data.validated_data.get("month")
        month = parse_date(f"{month}-01") if month else timezone.localdate()
        return Response({"created": billing.generate_charges(gyms, month)}, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["get"])
    def summary(self, request):
        """Receitas, despesas e saldo. Sem datas, considera todo o histórico."""
        data = reports.summary(requested_gym_ids(request), *period(request))
        return Response({
            "income": {k: float(v) for k, v in data["income"].items()},
            "expenses": {k: float(v) for k, v in data["expenses"].items()},
            "balance": float(data["balance"]),
        })

    @action(detail=False, methods=["get"])
    def transactions(self, request):
        """Extrato: cobranças, vendas, movimentos de estoque e lançamentos do período."""
        gyms, (start, end) = requested_gym_ids(request), period(request)
        context = self.get_serializer_context()

        def rows(model, serializer, people):
            items = list(reports._between(model.objects.filter(gym_id__in=gyms), "created_at", start, end))
            ids = {getattr(i, f) for i in items for f in people} - {None}
            products = {i.product_id for i in items} if model is ProductTransaction else ()
            extra = {
                "people": User.objects.in_bulk(list(ids)),
                "products": dict(Product.objects.filter(pk__in=products).values_list("pk", "name")),
            }
            return serializer(items, many=True, context={**context, **extra}).data

        return Response({
            "payments": rows(Payment, PaymentSerializer, ("user_id",)),
            "sales": rows(Sale, SaleSerializer, ("customer_id", "seller_id")),
            "product_transactions": rows(ProductTransaction, ProductTransactionSerializer, ("user_id",)),
            "entries": rows(Entry, EntrySerializer, ("user_id",)),
        })


class SaleViewSet(DestroyMixin, LedgerMixin, GymScopedViewSet):
    """
    Vendas com um ou mais produtos. status "open" deixa na conta do aluno. Excluir cancela e
    devolve o estoque. Filtros: gym_id, customer_id, status, start_date, end_date.
    """

    area = "vendas"
    http_method_names = ["get", "post", "delete", "head", "options"]
    queryset = Sale.objects.prefetch_related("items")
    serializer_class = SaleSerializer
    number_filters = ("customer_id",)
    people_fields = ("customer_id", "seller_id")
    action_permissions = {"pay": "vendas.editar"}

    def perform_destroy(self, instance):
        sales.cancel_sale(instance.pk, self.request.user.pk)

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        """Recebe uma venda que estava em aberto."""
        data = PaySerializer(data=request.data)
        data.is_valid(raise_exception=True)
        sale = sales.pay_sale(self.get_object().pk, data.validated_data["payment_method"])
        return Response(self.get_serializer(sale).data)


class ProductTransactionViewSet(LedgerMixin, GymScopedViewSet):
    """
    Entradas e saídas de estoque (compra, consumo interno, perda, ajuste). Histórico: não edita
    nem exclui. Filtros: gym_id, product_id, user_id, type, reason, start_date, end_date.
    """

    area = "estoque"
    http_method_names = ["get", "post", "head", "options"]
    queryset = ProductTransaction.objects.all()
    serializer_class = ProductTransactionSerializer
    number_filters = ("product_id", "user_id")
    text_filters = ("type", "reason")

    def filter_status(self, qs, value):
        return qs

    def names(self, rows):
        products = Product.objects.filter(pk__in={r.product_id for r in rows})
        return {**super().names(rows), "products": dict(products.values_list("pk", "name"))}


class EntryViewSet(DestroyMixin, LedgerMixin, GymScopedViewSet):
    """
    Contas a pagar e a receber (aluguel, salários, luz...). Excluir cancela.
    Filtros: gym_id, type, category, status, start_date e end_date (vencimento).
    """

    area = "financeiro"
    queryset = Entry.objects.all()
    serializer_class = EntrySerializer
    date_field = "due_date"
    text_filters = ("type", "category")

    def perform_destroy(self, instance):
        instance.status, instance.paid_at = "cancelled", None
        instance.save(update_fields=["status", "paid_at"])


class ReportView(APIView):
    """
    Relatórios: financeiro, inadimplencia, vendas, estoque e alunos.
    Filtros: gym_id, start_date, end_date (padrão: mês atual). Com ?export=csv ou ?export=pdf, baixa o
    relatório completo em planilha ou em PDF com a marca do cliente.
    """

    area = "relatorios"
    permission_classes = [AreaPermission]
    REPORTS = {
        "financeiro": reports.cash_flow,
        "inadimplencia": reports.overdue,
        "vendas": reports.sales_report,
        "estoque": reports.stock_report,
        "alunos": reports.students_report,
    }

    def get(self, request, name):
        if name not in self.REPORTS:
            raise NotFound("Relatório não encontrado.")
        kind = request.query_params.get("export")
        if kind not in (None, "", "csv", "pdf"):
            raise ValidationError({"export": ["Use csv ou pdf."]})
        gyms = requested_gym_ids(request)
        start, end = reports.default_period(*period(request))
        data = self.REPORTS[name](*((gyms,) if name == "inadimplencia" else (gyms, start, end)))
        if kind:
            return self.to_file(request, kind, name, gyms, start, end, data)
        return Response({"start_date": start, "end_date": end, **data})

    @staticmethod
    def to_file(request, kind, name, gyms, start, end, data):
        names = dict(Company.objects.filter(pk__in=gyms).order_by("name").values_list("pk", "name"))
        parts = (name, exports.period_label(name, start, end), names, *exports.describe(name, data, names))
        if kind == "csv":
            content, content_type = exports.to_csv(*parts), "text/csv; charset=utf-8"
        else:
            tenant = Tenant.objects.filter(pk=request.user.tenant_id).values("name", "logo", "accent").first()
            content = exports.to_pdf(*parts, tenant or {"name": "", "logo": "", "accent": ""})
            content_type = "application/pdf"
        response = HttpResponse(content, content_type=content_type)
        response["Content-Disposition"] = f'attachment; filename="relatorio-{name}.{kind}"'
        return response
