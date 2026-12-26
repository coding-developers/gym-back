"""
Relatórios financeiros. Regime de caixa: entra na conta o que foi pago, na data do pagamento.
"""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, F, Max, Min, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from financial.models import Entry, Payment, ProductTransaction, Sale, SaleItem
from gym.models import User, UserModality
from modalities.models import Modality
from products.models import Product

ZERO = Decimal("0")


def _between(qs, field, start, end):
    if start:
        qs = qs.filter(**{f"{field}__date__gte": start})
    if end:
        qs = qs.filter(**{f"{field}__date__lte": end})
    return qs


def _sources(gyms, start, end):
    """O que forma o caixa: (nome, tipo, consulta, campo de valor, campo de data)."""
    payments = _between(Payment.objects.filter(gym_id__in=gyms, status="paid"), "paid_at", start, end)
    sales = _between(Sale.objects.filter(gym_id__in=gyms, status="paid"), "paid_at", start, end)
    purchases = _between(
        ProductTransaction.objects.filter(gym_id__in=gyms, reason="compra"), "created_at", start, end
    )
    entries = _between(Entry.objects.filter(gym_id__in=gyms, status="paid"), "paid_at", start, end)
    return [
        ("memberships", "income", payments, "amount", "paid_at"),
        ("product_sales", "income", sales, "total", "paid_at"),
        ("other", "income", entries.filter(type="receita"), "amount", "paid_at"),
        ("stock_purchases", "expenses", purchases, "total", "created_at"),
        ("other", "expenses", entries.filter(type="despesa"), "amount", "paid_at"),
    ]


def _sum(qs, field):
    return qs.order_by().aggregate(t=Sum(field))["t"] or ZERO


def summary(gyms, start=None, end=None):
    result = {"income": {}, "expenses": {}}
    for name, kind, qs, amount, _ in _sources(gyms, start, end):
        result[kind][name] = _sum(qs, amount)
    for kind in ("income", "expenses"):
        result[kind]["total"] = sum(result[kind].values(), ZERO)
    result["balance"] = result["income"]["total"] - result["expenses"]["total"]
    return result


def cash_flow(gyms, start, end):
    """Resumo do período, evolução mensal, despesas por categoria e formas de pagamento."""
    months = defaultdict(lambda: {"income": ZERO, "expenses": ZERO})
    methods = defaultdict(lambda: ZERO)
    for _, kind, qs, amount, date in _sources(gyms, start, end):
        for row in qs.order_by().annotate(m=TruncMonth(date)).values("m").annotate(t=Sum(amount)):
            months[f"{row['m']:%Y-%m}"][kind] += row["t"]
        if kind == "income":
            for row in qs.order_by().values("payment_method").annotate(t=Sum(amount)):
                methods[row["payment_method"] or "nao_informado"] += row["t"]
    expenses = _between(
        Entry.objects.filter(gym_id__in=gyms, status="paid", type="despesa"), "paid_at", start, end
    )
    today = timezone.localdate()
    open_payments = Payment.objects.filter(gym_id__in=gyms, status__in=Payment.OPEN)
    open_entries = Entry.objects.filter(gym_id__in=gyms, status="pending")
    return {
        **summary(gyms, start, end),
        "by_month": [
            {"month": m, **v, "balance": v["income"] - v["expenses"]}
            for m, v in sorted(months.items())
        ],
        "expenses_by_category": list(
            expenses.order_by().values("category").annotate(total=Sum("amount")).order_by("-total")
        ),
        "income_by_method": [
            {"payment_method": k, "total": v} for k, v in sorted(methods.items(), key=lambda i: -i[1])
        ],
        # Posição de hoje, independente do período
        "receivable": {
            "memberships": _sum(open_payments, "amount"),
            "memberships_overdue": _sum(open_payments.filter(due_date__lt=today), "amount"),
            "open_sales": _sum(Sale.objects.filter(gym_id__in=gyms, status="open"), "total"),
            "other": _sum(open_entries.filter(type="receita"), "amount"),
        },
        "payable": {
            "total": _sum(open_entries.filter(type="despesa"), "amount"),
            "overdue": _sum(open_entries.filter(type="despesa", due_date__lt=today), "amount"),
        },
    }


def overdue(gyms):
    """Inadimplência: quem deve, quanto e há quantos dias."""
    today = timezone.localdate()
    rows = list(
        Payment.objects.filter(gym_id__in=gyms, status__in=Payment.OPEN, due_date__lt=today)
        .order_by().values("user_id", "gym_id")
        .annotate(total=Sum("amount"), charges=Count("pk"), oldest_due_date=Min("due_date"))
        .order_by("oldest_due_date")
    )
    people = User.objects.in_bulk([r["user_id"] for r in rows])
    for row in rows:
        person = people.get(row["user_id"])
        row["full_name"] = getattr(person, "full_name", None)
        row["phone_number"] = getattr(person, "phone_number", None)
        row["days_late"] = (today - row["oldest_due_date"]).days
    return {"total": sum((r["total"] for r in rows), ZERO), "students": len(rows), "rows": rows}


def sales_report(gyms, start, end):
    """Vendas do período (pagas e em aberto): por produto, por tipo e por consumidor."""
    sales = _between(
        Sale.objects.filter(gym_id__in=gyms).exclude(status="cancelled"), "created_at", start, end
    )
    items = SaleItem.objects.filter(sale__in=sales.order_by().values("pk"))
    products = list(
        items.values("product_id").annotate(
            # Antes de "quantity", que depois passa a ser o total somado
            cost=Sum(F("unit_cost") * F("quantity")),
            without_cost=Count("pk", filter=Q(unit_cost__isnull=True)),
            product_name=Max("product_name"), quantity=Sum("quantity"), revenue=Sum("total"),
        ).order_by("-revenue")
    )
    for row in products:
        # Se alguma venda não tinha custo cadastrado, o lucro sairia maior que o real
        if row.pop("without_cost"):
            row["cost"] = None
        row["profit"] = None if row["cost"] is None else row["revenue"] - row["cost"]
    customers = list(
        sales.filter(customer_id__isnull=False).order_by().values("customer_id")
        .annotate(purchases=Count("pk"), total=Sum("total")).order_by("-total")
    )
    names = dict(
        User.objects.filter(pk__in=[c["customer_id"] for c in customers]).values_list("pk", "full_name")
    )
    for row in customers:
        row["full_name"] = names.get(row["customer_id"])
    return {
        "sales": sales.count(),
        "total": _sum(sales, "total"),
        "discounts": _sum(sales, "discount"),
        "by_product": products,
        "by_category": list(
            items.values("category_name").annotate(quantity=Sum("quantity"), revenue=Sum("total"))
            .order_by("-revenue")
        ),
        "by_customer": customers,
    }


def stock_report(gyms, start, end):
    """Posição do estoque e saídas do período por motivo."""
    products = Product.objects.filter(gym_id__in=gyms, deleted_at__isnull=True)
    moves = _between(
        ProductTransaction.objects.filter(gym_id__in=gyms, type="saida"), "created_at", start, end
    )
    return {
        "value_at_cost": products.aggregate(t=Sum(F("stock") * F("cost_price")))["t"] or ZERO,
        "value_at_price": products.aggregate(t=Sum(F("stock") * F("price")))["t"] or ZERO,
        "low_stock": list(
            products.filter(stock__lte=F("min_stock")).order_by("stock")
            .values("id", "gym_id", "name", "stock", "min_stock")
        ),
        "outputs_by_reason": list(
            moves.order_by().values("reason").annotate(quantity=Sum("quantity"), total=Sum("total"))
            .order_by("-quantity")
        ),
    }


def students_report(gyms, start, end):
    """Alunos por modalidade, entradas e saídas do período e receita mensal prevista."""
    from financial.application.billing import discount_amount

    students = User.objects.filter(gym_id__in=gyms, level="client")
    active = students.filter(deleted_at__isnull=True, status="active")
    enrollments = UserModality.objects.filter(user__in=active.values("pk"), status="active")
    modalities = Modality.objects.filter(gym_id__in=gyms, deleted_at__isnull=True).order_by("name")
    grouped = defaultdict(list)
    for enrollment in enrollments:
        grouped[enrollment.modality_id].append(enrollment)
    rows, expected, discounts = [], ZERO, ZERO
    for modality in modalities:
        price = modality.price or ZERO
        off = sum((discount_amount(price, e.discount_type, e.discount_value) for e in grouped[modality.pk]), ZERO)
        revenue = price * len(grouped[modality.pk]) - off
        expected, discounts = expected + revenue, discounts + off
        rows.append({
            "modality_id": modality.pk, "gym_id": modality.gym_id, "name": modality.name,
            "students": len(grouped[modality.pk]), "max_capacity": modality.max_capacity,
            "expected_revenue": revenue, "discounts": off,
        })
    ended = UserModality.objects.filter(user__gym_id__in=gyms, status="cancelled")
    if start:
        ended = ended.filter(end_date__gte=start)
    if end:
        ended = ended.filter(end_date__lte=end)
    return {
        "active_students": active.count(),
        "new_students": _between(students, "created_at", start, end).count(),
        "cancelled_enrollments": ended.count(),
        "expected_monthly_revenue": expected,
        "monthly_discounts": discounts,
        "by_modality": rows,
    }


def default_period(start, end):
    """Sem datas, usa o mês atual."""
    today = timezone.localdate()
    if not start and not end:
        start = today.replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return start, end
