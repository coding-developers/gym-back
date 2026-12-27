from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from core.access import GymScopedSerializer, owner_id_of
from financial.application.stock import move_stock

from .models import Category, Product


class CategorySerializer(serializers.ModelSerializer):
    """Tipo de produto (insumo, bebida, comida, roupa...). Vale para todas as academias do admin."""

    class Meta:
        model = Category
        exclude = ("owner_id",)
        read_only_fields = ("created_at", "updated_at")

    def validate_name(self, value):
        owner = owner_id_of(self.context["request"].user)
        same = Category.objects.filter(owner_id=owner, name__iexact=value)
        if same.exclude(pk=getattr(self.instance, "pk", None)).exists():
            raise serializers.ValidationError("Já existe um tipo com este nome.")
        return value


class ProductSerializer(GymScopedSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True, default=None)
    low_stock = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at", "deleted_at")
        extra_kwargs = {
            "price": {"min_value": 0},
            "cost_price": {"min_value": 0},
            "stock": {"min_value": 0},
        }
        validators = []  # SKU conferido em validate, com mensagem própria

    def get_low_stock(self, obj):
        return obj.stock <= obj.min_stock

    def validate_category(self, value):
        if value and value.owner_id != owner_id_of(self.context["request"].user):
            raise serializers.ValidationError("Tipo de produto não encontrado.")
        return value

    def validate_sku(self, value):
        return value.strip() or None if value else None

    def validate(self, attrs):
        gym_id, sku = self.current(attrs, "gym_id"), self.current(attrs, "sku")
        if self.instance and gym_id != self.instance.gym_id:
            raise serializers.ValidationError(
                {"gym_id": ["Um produto não muda de academia. Cadastre-o na outra."]}
            )
        same = Product.objects.filter(gym_id=gym_id, sku=sku, deleted_at__isnull=True)
        if sku and same.exclude(pk=getattr(self.instance, "pk", None)).exists():
            raise serializers.ValidationError({"sku": ["Já existe um produto com este SKU."]})
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        stock = validated_data.pop("stock", 0)
        product = Product.objects.create(**validated_data)
        return self._adjust(product, stock, "Estoque inicial")

    @transaction.atomic
    def update(self, instance, validated_data):
        stock = validated_data.pop("stock", None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.updated_at = timezone.now()
        # Sem "stock" aqui: uma venda feita ao mesmo tempo não pode ser desfeita
        instance.save(update_fields=[*validated_data, "updated_at"])
        return self._adjust(instance, stock, "Ajuste pelo cadastro")

    def _adjust(self, product, stock, notes):
        """Mudar o estoque pelo cadastro também fica no histórico."""
        product = Product.objects.select_for_update().get(pk=product.pk)
        if stock is not None and stock != product.stock:
            move_stock(
                product_id=product.pk, gym_id=product.gym_id, reason="ajuste", notes=notes,
                type="entrada" if stock > product.stock else "saida",
                quantity=abs(stock - product.stock),
                created_by=self.context["request"].user.pk,
            )
            product.refresh_from_db()
        return product
