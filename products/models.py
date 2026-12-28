from django.db import models
from django.utils import timezone


class Category(models.Model):
    """
    Represents a product category in the Produtos bounded context.
    """

    # Cliente dono do tipo: vale para todas as academias dele
    tenant_id = models.IntegerField(null=True, blank=True, db_index=True)
    name = models.CharField(max_length=100)
    description = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        app_label = "products"
        verbose_name = "Category"
        verbose_name_plural = "Categories"
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "name"], name="unique_category_per_tenant"),
        ]

    def __str__(self):
        return self.name


class Product(models.Model):
    """
    Aggregate Root for the Produtos bounded context.
    Represents a product sold or offered by a gym.
    """

    STATUS_CHOICES = [
        ("active", "Active"),
        ("inactive", "Inactive"),
        ("out_of_stock", "Out of Stock"),
    ]

    gym_id = models.IntegerField(db_index=True)
    category = models.ForeignKey(
        Category,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="products",
    )
    name = models.CharField(max_length=255)
    description = models.TextField(null=True, blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    cost_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    # Só muda por financial.application.stock.move_stock, que registra o motivo
    stock = models.IntegerField(default=0)
    min_stock = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    sku = models.CharField(max_length=100, null=True, blank=True)
    image_url = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = "products"
        verbose_name = "Product"
        verbose_name_plural = "Products"
        constraints = [
            models.UniqueConstraint(
                fields=["gym_id", "sku"],
                condition=models.Q(deleted_at__isnull=True),
                name="unique_sku_per_gym",
            )
        ]

    def __str__(self):
        return self.name
