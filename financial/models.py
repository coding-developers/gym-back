from django.db import models
from django.utils import timezone

METHOD_CHOICES = [
    ("cash", "Dinheiro"),
    ("card", "Cartão"),
    ("pix", "Pix"),
    ("transfer", "Transferência"),
]


class Payment(models.Model):
    """
    Mensalidade ou cobrança avulsa de um aluno.

    "overdue" não é gravado: vencido é todo pagamento em aberto com due_date no passado.
    """

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("paid", "Paid"),
        ("overdue", "Overdue"),
        ("cancelled", "Cancelled"),
    ]
    OPEN = ("pending", "overdue")

    gym_id = models.IntegerField(db_index=True)
    user_id = models.IntegerField(db_index=True)
    modality_id = models.IntegerField(null=True, blank=True, db_index=True)
    # Matrícula e mês que geraram a cobrança (vazios em cobranças avulsas)
    enrollment_id = models.IntegerField(null=True, blank=True)
    reference_month = models.DateField(null=True, blank=True)
    discount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    amount = models.DecimalField("valor a pagar, já com desconto", max_digits=10, decimal_places=2)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    payment_method = models.CharField(max_length=20, choices=METHOD_CHOICES, null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    description = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        app_label = "financial"
        verbose_name = "Payment"
        verbose_name_plural = "Payments"
        ordering = ("-due_date", "-pk")
        constraints = [
            # Impede cobrar a mesma matrícula duas vezes no mês
            models.UniqueConstraint(
                fields=["enrollment_id", "reference_month"], name="unique_charge_per_month"
            )
        ]

    def __str__(self):
        return f"Payment #{self.pk} - {self.amount} ({self.status})"


class GatewayAccount(models.Model):
    """Conta do Mercado Pago da academia: o dinheiro cai direto nela."""

    gym_id = models.IntegerField(unique=True)
    # Cifrado por financial.secrets; nunca sai pela API
    access_token = models.TextField()
    token_hint = models.CharField(max_length=8)
    # Conta de teste: só ela pode dar baixa com pagamento fictício
    test_mode = models.BooleanField(default=False)
    connected_at = models.DateTimeField(default=timezone.now)


class Checkout(models.Model):
    """Página de pagamento aberta para uma cobrança."""

    gym_id = models.IntegerField(db_index=True)
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="checkouts")
    reference = models.CharField(max_length=32, unique=True)
    # Número da order no Mercado Pago
    order_id = models.CharField(max_length=40, db_index=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    url = models.URLField(max_length=500)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(default=timezone.now)


class OnlinePayment(models.Model):
    """Pagamento feito no Mercado Pago e o que o sistema fez com ele."""

    OUTCOME_CHOICES = [
        ("", "Sem efeito"), ("settled", "Deu baixa"), ("review", "Para conferir"), ("reviewed", "Conferido"),
    ]

    gym_id = models.IntegerField(db_index=True)
    checkout = models.ForeignKey(Checkout, on_delete=models.CASCADE, related_name="online_payments")
    provider_id = models.CharField(max_length=40)
    status = models.CharField(max_length=30)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    refunded = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    approved_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=10, choices=OUTCOME_CHOICES, blank=True, default="")
    reason = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ("-pk",)
        constraints = [
            models.UniqueConstraint(fields=["gym_id", "provider_id"], name="unique_online_payment"),
        ]


class Sale(models.Model):
    """Venda de produtos. Em aberto (open) = fiado/conta do aluno."""

    STATUS_CHOICES = [("open", "Em aberto"), ("paid", "Paga"), ("cancelled", "Cancelada")]

    gym_id = models.IntegerField(db_index=True)
    # Quem consumiu: aluno ou funcionário (gym.User). Vazio = venda de balcão.
    customer_id = models.IntegerField(null=True, blank=True, db_index=True)
    customer_name = models.CharField(max_length=255, null=True, blank=True)
    seller_id = models.IntegerField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="paid")
    payment_method = models.CharField(max_length=20, choices=METHOD_CHOICES, null=True, blank=True)
    discount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    paid_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ("-created_at", "-pk")


class SaleItem(models.Model):
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name="items")
    product_id = models.IntegerField(db_index=True)
    # Cópias do momento da venda: não mudam se o produto for editado
    product_name = models.CharField(max_length=255)
    category_name = models.CharField(max_length=100, null=True, blank=True)
    quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    unit_cost = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    total = models.DecimalField(max_digits=10, decimal_places=2)


class ProductTransaction(models.Model):
    """
    Movimento de estoque. É um histórico: não se edita nem apaga, corrige-se com outro
    movimento. Criado por financial.application.stock.move_stock.
    """

    TYPE_CHOICES = [
        ("entrada", "Entrada"),
        ("saida", "Saída"),
    ]
    REASON_CHOICES = [
        ("compra", "Compra"),
        ("venda", "Venda"),
        ("estorno", "Estorno de venda"),
        ("consumo", "Consumo interno"),
        ("perda", "Perda ou vencimento"),
        ("ajuste", "Ajuste de inventário"),
        ("outros", "Outros"),
    ]

    gym_id = models.IntegerField(db_index=True)
    product_id = models.IntegerField(db_index=True)
    # Quem consumiu ou retirou, quando informado
    user_id = models.IntegerField(null=True, blank=True, db_index=True)
    sale = models.ForeignKey(
        Sale, null=True, blank=True, on_delete=models.SET_NULL, related_name="movements"
    )
    created_by = models.IntegerField(null=True, blank=True)
    type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    reason = models.CharField(max_length=20, choices=REASON_CHOICES, default="outros")
    quantity = models.IntegerField()
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    total = models.DecimalField(max_digits=10, decimal_places=2, editable=False)
    payment_method = models.CharField(max_length=20, choices=METHOD_CHOICES, null=True, blank=True)
    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        app_label = "financial"
        verbose_name = "Product Transaction"
        verbose_name_plural = "Product Transactions"
        ordering = ("-created_at", "-pk")

    def save(self, *args, **kwargs):
        self.total = self.quantity * self.unit_price
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.type.capitalize()} #{self.pk} - Produto {self.product_id} ({self.quantity}x)"


class Entry(models.Model):
    """Lançamento avulso: contas a pagar (despesa) e a receber (receita)."""

    TYPE_CHOICES = [("receita", "Receita"), ("despesa", "Despesa")]
    STATUS_CHOICES = [("pending", "Em aberto"), ("paid", "Pago"), ("cancelled", "Cancelado")]
    CATEGORY_CHOICES = [
        ("aluguel", "Aluguel"),
        ("salarios", "Salários"),
        ("contas", "Água, luz e internet"),
        ("equipamentos", "Equipamentos"),
        ("manutencao", "Manutenção"),
        ("impostos", "Impostos e taxas"),
        ("marketing", "Marketing"),
        ("eventos", "Eventos e campeonatos"),
        ("outros", "Outros"),
    ]

    gym_id = models.IntegerField(db_index=True)
    type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default="outros")
    description = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    # Funcionário, quando for salário
    user_id = models.IntegerField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    payment_method = models.CharField(max_length=20, choices=METHOD_CHOICES, null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ("-due_date", "-pk")
