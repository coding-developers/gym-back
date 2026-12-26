from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from financial.application.stock import move_stock
from financial.models import Sale, SaleItem
from products.models import Product


@transaction.atomic
def create_sale(*, gym_id, items, seller_id, discount=Decimal("0"), status="paid", **data):
    # Ordem fixa para duas vendas simultâneas não travarem uma à outra
    items = sorted(items, key=lambda i: i["product_id"])
    products = {
        p.pk: p
        for p in Product.objects.select_related("category").filter(
            pk__in=[i["product_id"] for i in items], gym_id=gym_id, deleted_at__isnull=True
        )
    }
    sale = Sale.objects.create(
        gym_id=gym_id, seller_id=seller_id, discount=discount, status=status,
        paid_at=timezone.now() if status == "paid" else None, **data,
    )
    subtotal = Decimal("0")
    for item in items:
        product = products.get(item["product_id"])
        if product is None:
            raise ValidationError({"items": ["Produto não encontrado nesta academia."]})
        if product.status != "active":
            raise ValidationError({"items": [f"{product.name} não está ativo para venda."]})
        price = item.get("unit_price")
        price = product.price if price is None else price
        line = SaleItem.objects.create(
            sale=sale, product_id=product.pk, product_name=product.name,
            category_name=product.category.name if product.category else None,
            quantity=item["quantity"], unit_price=price, unit_cost=product.cost_price,
            total=price * item["quantity"],
        )
        subtotal += line.total
        move_stock(
            product_id=product.pk, gym_id=gym_id, type="saida", reason="venda",
            quantity=item["quantity"], unit_price=price, user_id=sale.customer_id,
            created_by=seller_id, sale=sale, payment_method=sale.payment_method,
        )
    if discount > subtotal:
        raise ValidationError({"discount": ["O desconto é maior que o total da venda."]})
    sale.total = subtotal - discount
    sale.save(update_fields=["total"])
    return sale


def _locked(sale_id):
    return Sale.objects.select_for_update().get(pk=sale_id)


@transaction.atomic
def pay_sale(sale_id, payment_method):
    sale = _locked(sale_id)
    if sale.status != "open":
        raise ValidationError({"status": ["Só vendas em aberto podem ser pagas."]})
    sale.status, sale.paid_at, sale.payment_method = "paid", timezone.now(), payment_method
    sale.save(update_fields=["status", "paid_at", "payment_method"])
    return sale


@transaction.atomic
def cancel_sale(sale_id, user_id):
    """Cancela e devolve os itens ao estoque."""
    sale = _locked(sale_id)
    if sale.status == "cancelled":
        raise ValidationError({"status": ["Esta venda já foi cancelada."]})
    for item in sale.items.order_by("product_id"):
        move_stock(
            product_id=item.product_id, gym_id=sale.gym_id, type="entrada", reason="estorno",
            quantity=item.quantity, unit_price=item.unit_price, user_id=sale.customer_id,
            created_by=user_id, sale=sale,
        )
    sale.status = "cancelled"
    sale.save(update_fields=["status"])
    return sale
