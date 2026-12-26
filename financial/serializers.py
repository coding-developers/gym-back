from decimal import Decimal

from django.utils import timezone
from rest_framework import serializers

from core.access import GymScopedSerializer
from gym.models import User
from modalities.models import Modality

from .application import billing, sales, stock
from .models import METHOD_CHOICES, Entry, Payment, ProductTransaction, Sale, SaleItem


def check_person(user_id, gym_id, levels, field):
    if not User.objects.filter(
        pk=user_id, gym_id=gym_id, level__in=levels, deleted_at__isnull=True
    ).exists():
        raise serializers.ValidationError({field: ["Pessoa não encontrada nesta academia."]})


class PeopleMixin:
    """Nomes das pessoas da página, carregados de uma vez pelo viewset em context["people"]."""

    def person(self, user_id):
        if user_id is None:
            return None
        people = self.context.get("people")
        if people is None:
            return User.objects.filter(pk=user_id).first()
        return people.get(user_id)


class PaymentSerializer(PeopleMixin, GymScopedSerializer):
    user = serializers.SerializerMethodField()

    class Meta:
        model = Payment
        fields = "__all__"
        read_only_fields = (
            "created_at", "updated_at", "paid_at", "enrollment_id", "reference_month", "discount"
        )
        extra_kwargs = {"amount": {"min_value": Decimal("0.01")}}
        validators = []

    def get_user(self, obj):
        person = self.person(obj.user_id)
        fields = ("id", "gym_id", "full_name", "email", "phone_number", "avatar_url")
        return {f: getattr(person, f) for f in fields} if person else None

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.status in Payment.OPEN:
            late = instance.due_date and instance.due_date < timezone.localdate()
            data["status"] = "overdue" if late else "pending"
        return data

    def validate(self, attrs):
        if self.instance:
            # A cobrança não troca de aluno nem de academia: cancele e crie outra
            for field in ("gym_id", "user_id"):
                attrs.pop(field, None)
            if self.instance.status == "paid" and "amount" in attrs and attrs["amount"] != self.instance.amount:
                raise serializers.ValidationError(
                    {"amount": ["Reabra o pagamento antes de mudar o valor."]}
                )
        else:
            check_person(attrs["user_id"], attrs["gym_id"], ["client"], "user_id")
        modality_id = attrs.get("modality_id")
        gym_id = self.current(attrs, "gym_id")
        if modality_id and not Modality.objects.filter(pk=modality_id, gym_id=gym_id).exists():
            raise serializers.ValidationError({"modality_id": ["Modalidade não encontrada."]})
        if attrs.get("status") == "overdue":
            attrs["status"] = "pending"
        return attrs

    def create(self, validated_data):
        status = validated_data.pop("status", "pending")
        payment = Payment.objects.create(**validated_data)
        if status == "paid":
            return billing.pay(payment.pk)
        if status == "cancelled":
            return billing.change_status(payment.pk, status)
        billing.refresh_student_dates(payment.user_id)
        return payment

    def update(self, instance, validated_data):
        status = validated_data.pop("status", None)
        validated_data["updated_at"] = timezone.now()
        payment = super().update(instance, validated_data)
        current = "pending" if payment.status in Payment.OPEN else payment.status
        if status and status != current:
            if status == "paid":
                if current == "cancelled":
                    billing.change_status(payment.pk, "pending")
                return billing.pay(payment.pk)
            return billing.change_status(payment.pk, status)
        billing.refresh_student_dates(payment.user_id)
        return payment


class PaySerializer(serializers.Serializer):
    payment_method = serializers.ChoiceField(METHOD_CHOICES)
    paid_at = serializers.DateTimeField(required=False)

    def validate_paid_at(self, value):
        if value > timezone.now():
            raise serializers.ValidationError("A data do pagamento está no futuro.")
        return value


class GenerateSerializer(serializers.Serializer):
    gym_id = serializers.IntegerField(required=False)
    month = serializers.RegexField(r"^\d{4}-(0[1-9]|1[0-2])$", required=False, help_text="AAAA-MM")


class SaleItemSerializer(serializers.ModelSerializer):
    unit_price = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=0, required=False,
        help_text="Vazio usa o preço do cadastro",
    )
    quantity = serializers.IntegerField(min_value=1, max_value=100000)

    class Meta:
        model = SaleItem
        fields = ("product_id", "product_name", "category_name", "quantity", "unit_price", "total")
        read_only_fields = ("product_name", "category_name", "total")


class SaleSerializer(PeopleMixin, GymScopedSerializer):
    items = SaleItemSerializer(many=True, allow_empty=False)
    customer = serializers.SerializerMethodField(help_text="Nome de quem consumiu")
    seller = serializers.SerializerMethodField()

    class Meta:
        model = Sale
        fields = "__all__"
        read_only_fields = ("seller_id", "total", "paid_at", "created_at")
        extra_kwargs = {"discount": {"min_value": 0}}

    def get_customer(self, obj):
        person = self.person(obj.customer_id)
        return person.full_name if person else obj.customer_name

    def get_seller(self, obj):
        person = self.person(obj.seller_id)
        return person.full_name if person else None

    def validate(self, attrs):
        if attrs.get("customer_id"):
            check_person(attrs["customer_id"], attrs["gym_id"], ["client", "personal"], "customer_id")
        status = attrs.get("status", "paid")
        if status == "cancelled":
            raise serializers.ValidationError({"status": ["Use paid ou open."]})
        if status == "open" and not (attrs.get("customer_id") or attrs.get("customer_name")):
            raise serializers.ValidationError(
                {"customer_id": ["Venda em aberto precisa dizer quem consumiu."]}
            )
        if status == "paid" and not attrs.get("payment_method"):
            raise serializers.ValidationError({"payment_method": ["Informe a forma de pagamento."]})
        return attrs

    def create(self, validated_data):
        return sales.create_sale(seller_id=self.context["request"].user.pk, **validated_data)


class ProductTransactionSerializer(PeopleMixin, GymScopedSerializer):
    """Entradas e saídas que não são venda. Vendas são feitas em /sales/."""

    REASONS = {"entrada": ("compra", "ajuste", "outros"), "saida": ("consumo", "perda", "ajuste", "outros")}

    product_name = serializers.SerializerMethodField()
    user_name = serializers.SerializerMethodField(help_text="Quem consumiu ou retirou")

    class Meta:
        model = ProductTransaction
        fields = "__all__"
        read_only_fields = ("total", "created_at", "sale", "created_by")
        extra_kwargs = {
            "unit_price": {"min_value": 0, "required": False},
            "quantity": {"min_value": 1, "max_value": 100000},
            "reason": {"required": False},
        }

    def get_product_name(self, obj):
        names = self.context.get("products")
        if names is None:
            from products.models import Product

            names = dict(Product.objects.filter(pk=obj.product_id).values_list("pk", "name"))
        return names.get(obj.product_id)

    def get_user_name(self, obj):
        person = self.person(obj.user_id)
        return person.full_name if person else None

    def validate(self, attrs):
        reason = attrs.setdefault("reason", "compra" if attrs["type"] == "entrada" else "outros")
        if reason not in self.REASONS[attrs["type"]]:
            raise serializers.ValidationError(
                {"reason": [f"Para {attrs['type']}, use: {', '.join(self.REASONS[attrs['type']])}."]}
            )
        if reason == "compra" and attrs.get("unit_price") is None:
            raise serializers.ValidationError({"unit_price": ["Informe o custo unitário da compra."]})
        if attrs.get("user_id"):
            check_person(attrs["user_id"], attrs["gym_id"], ["client", "personal"], "user_id")
        return attrs

    def create(self, validated_data):
        return stock.move_stock(created_by=self.context["request"].user.pk, **validated_data)


class EntrySerializer(GymScopedSerializer):
    class Meta:
        model = Entry
        fields = "__all__"
        read_only_fields = ("paid_at", "created_at")
        extra_kwargs = {"amount": {"min_value": Decimal("0.01")}}

    def validate(self, attrs):
        if attrs.get("user_id"):
            check_person(attrs["user_id"], self.current(attrs, "gym_id"), ["personal"], "user_id")
        status = attrs.get("status")
        if status == "paid" and getattr(self.instance, "status", None) != "paid":
            attrs["paid_at"] = timezone.now()
        elif status and status != "paid":
            attrs["paid_at"] = None
        return attrs
