from django.db.models import F, Q
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError

from core.access import AreaPermission, GymScopedViewSet, owner_id_of
from core.renderers import DestroyMixin

from .models import Category, Product
from .serializers import CategorySerializer, ProductSerializer


class CategoryViewSet(DestroyMixin, viewsets.ModelViewSet):
    """Tipos de produto criados pelo admin."""

    area = "produtos"
    permission_classes = [AreaPermission]
    queryset = Category.objects.all()
    serializer_class = CategorySerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Category.objects.none()
        return Category.objects.filter(owner_id=owner_id_of(self.request.user)).order_by("name")

    def perform_create(self, serializer):
        serializer.save(owner_id=owner_id_of(self.request.user))


class ProductViewSet(DestroyMixin, GymScopedViewSet):
    """Produtos. Filtros: gym_id, status, category, low_stock=true e search (nome ou SKU)."""

    area = "produtos"
    queryset = (
        Product.objects.filter(deleted_at__isnull=True)
        .select_related("category").order_by("name", "pk")
    )
    serializer_class = ProductSerializer

    def get_queryset(self):
        qs, params = super().get_queryset(), self.request.query_params if self.request else {}
        if params.get("category"):
            if not params["category"].isdigit():
                raise ValidationError({"category": ["Informe um número."]})
            qs = qs.filter(category_id=params["category"])
        if params.get("low_stock") == "true":
            qs = qs.filter(stock__lte=F("min_stock"))
        if params.get("search"):
            qs = qs.filter(Q(name__icontains=params["search"]) | Q(sku__icontains=params["search"]))
        return qs
