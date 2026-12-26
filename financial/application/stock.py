"""Única porta de entrada para alterar estoque: trava o produto, valida e registra o motivo."""
from django.db import transaction
from rest_framework.exceptions import ValidationError

from financial.models import ProductTransaction
from products.models import Product


@transaction.atomic
def move_stock(*, product_id, gym_id, type, quantity, reason, unit_price=None, **extra):
    if quantity <= 0:
        raise ValidationError({"quantity": ["A quantidade deve ser maior que zero."]})
    product = (
        Product.objects.select_for_update()
        .filter(pk=product_id, gym_id=gym_id, deleted_at__isnull=True)
        .first()
    )
    # O estorno precisa funcionar mesmo que o produto tenha sido excluído depois da venda.
    if product is None and reason == "estorno":
        product = Product.objects.select_for_update().filter(pk=product_id, gym_id=gym_id).first()
    if product is None:
        raise ValidationError({"product_id": ["Produto não encontrado nesta academia."]})
    if type == "saida" and quantity > product.stock:
        raise ValidationError(
            {"quantity": [f"Estoque insuficiente de {product.name}: há {product.stock}."]}
        )
    product.stock += quantity if type == "entrada" else -quantity
    product.save(update_fields=["stock"])
    if unit_price is None:
        unit_price = product.cost_price or 0
    elif reason == "compra":
        product.cost_price = unit_price
        product.save(update_fields=["cost_price"])
    return ProductTransaction.objects.create(
        product_id=product_id, gym_id=gym_id, type=type, quantity=quantity,
        reason=reason, unit_price=unit_price, **extra,
    )
